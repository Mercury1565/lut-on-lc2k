"""Lock the CPU control blocks: choose gates, replace them with LUTs, emit netlists + key.

Usage (normally via `make lock`):
  python -m lutlock.lock --out build/lock --strategy lutlock --seed 1 \\
      --traces output_trace --block ctrl_id=8 --block ctrl_com=4

For each block it reads synth/<block>.json, gets p1 from the workload traces, places
the LUTs (place.py), builds the locked netlist (emit.py), then VERIFIES before writing:
  - Python simulation: locked(correct key) == original on 2^14 random + all traced vectors
  - SAT miter (PySAT/CaDiCaL): locked(correct key) == original for ALL inputs (UNSAT)
  - the all-zero key (unprogrammed chip) is NOT equivalent
  - .bench round trip: parsing the written .bench gives the same function as the model
Then writes the per-block files (see emit.py) plus:
  key.hex          full key {ctrl_id key, ctrl_com key}, hex, MSB first (for +KEY=)
  key_layout.svh   `define KEY_ID_BITS / KEY_COM_BITS
  lock.json        manifest: parameters, chosen gates, LUT key ranges, metrics, checks
"""
from __future__ import annotations

import argparse
import json
import os
import random
import sys

import numpy as np

from .cnf import equivalent
from .emit import (correct_key_verilog, lock_netlist, locked_verilog, read_bench, to_bench,
                   wrapper_verilog)
from .netlist import Netlist, random_pi_words
from .place import capacity, place
from .trace import load_vectors, trace_files, workload_p1

KEY_DEFINE = {"ctrl_id": "KEY_ID_BITS", "ctrl_com": "KEY_COM_BITS"}
KEY_ORDER = ["ctrl_id", "ctrl_com"]   # key.hex = {ctrl_id key, ctrl_com key}


def check_equal_sim(orig: Netlist, lk, words: np.ndarray, key: int) -> int:
    """#words with any PO mismatch: original vs locked with `key`, same data inputs."""
    nw = words.shape[1]
    oidx = orig.pi_index()
    lidx = lk.netlist.pi_index()
    lw = np.zeros((lk.netlist.n_pi, nw), np.uint64)
    for (name, i), k in lidx.items():
        if name == "key":
            lw[k] = np.uint64(2**64 - 1) if (key >> i) & 1 else np.uint64(0)
        else:
            lw[k] = words[oidx[(name, i)]]
    a = orig.simulate(words)
    b = lk.netlist.simulate(lw)
    oa = dict(zip(orig.po_names(), a))
    diff = np.zeros(nw, np.uint64)
    for name, row in zip(lk.netlist.po_names(), b):
        diff |= oa[name] ^ row
    return int(np.count_nonzero(diff))


def bench_roundtrip_ok(lk, n=2048, seed=3) -> bool:
    bn = read_bench(to_bench(lk), top=lk.netlist.top)
    rng = random.Random(seed)
    # map bench PIs (port_bit / key bits) to locked netlist PIs
    lidx = lk.netlist.pi_index()
    bport = {p.name: p for p in bn.ports}
    vecs_l, vecs_b = [], []
    bidx = bn.pi_index()
    for _ in range(n):
        v = rng.getrandbits(lk.netlist.n_pi)
        vecs_l.append(v)
        vb = 0
        for (name, i), k in lidx.items():
            if (v >> k) & 1:
                bname = ("key", i) if name == "key" else (f"{name}_{i}", 0)
                vb |= 1 << bidx[bname]
        vecs_b.append(vb)
    ol = lk.netlist.eval_ints(vecs_l)
    ob = bn.eval_ints(vecs_b)
    lnames = lk.netlist.po_names()
    bpos = {name: k for k, (name, _) in enumerate(bn.po_names())}
    for x, y in zip(ol, ob):
        for k, (name, i) in enumerate(lnames):
            if ((x >> k) & 1) != ((y >> bpos[f"{name}_{i}_o"]) & 1):
                return False
    return True


def lock_block(block: str, json_path: str, n: int, strategy: str, seed: int, trace_dir: str | None,
               depth_budget: int | None):
    nl = Netlist.from_yosys_json(json_path)
    if trace_dir:
        p1, ncyc = workload_p1(nl, trace_dir, block)
        p1_src = f"workload traces ({ncyc} cycles)"
    else:
        from .metrics import signal_prob
        p1, p1_src = signal_prob(nl), "uniform random vectors (2^16)"
    pl = place(nl, n, strategy, seed=seed, p1=p1, depth_budget=depth_budget)
    if not pl.chosen:
        raise SystemExit(f"{block}: no LUT could be placed")
    lk = lock_netlist(nl, pl.chosen)

    # ---- verification (before anything is written) ----
    words = random_pi_words(nl.n_pi, 1 << 14, seed=seed + 100)
    bad_rand = check_equal_sim(nl, lk, words, lk.key)
    bad_trace = None
    if trace_dir:
        tw, tn, _ = load_vectors(nl, trace_files(trace_dir, block))
        bad_trace = check_equal_sim(nl, lk, tw, lk.key)
    eq, cex = equivalent(nl, lk.netlist, lk.key_assignment())
    zero_eq, _ = equivalent(nl, lk.netlist, lk.key_assignment(0))
    bench_ok = bench_roundtrip_ok(lk)
    ok = bad_rand == 0 and not bad_trace and eq and not zero_eq and bench_ok
    p1_chosen = {g: round(p1.get(g, 0.5), 4) for g in pl.chosen}
    info = {
        "block": block, "strategy": strategy, "seed": seed, "requested": n,
        "placed": len(pl.chosen), "capacity_lutlock": capacity(nl, p1, depth_budget),
        "candidates": sum(1 for g in nl.gates if g.type not in ("$_NOT_", "$_BUF_")),
        "cells": len(nl.gates), "key_bits": lk.key_bits, "key_hex": f"{lk.key:x}",
        "depth_before": pl.depth_before, "depth_after": pl.depth_after, "depth_budget": pl.budget,
        "rule3_violations": pl.rule3_violations, "p1_source": p1_src,
        "luts": [{"gate": l.gate, "was": l.orig_type.strip("$_"), "lut": f"LUT{l.n}",
                  "key_lo": l.lo, "key_hi": l.lo + (1 << l.n) - 1, "cfg": f"{l.cfg:0{(1 << l.n) // 4}x}",
                  "p1": p1_chosen[l.gate]} for l in lk.luts],
        "checks": {"sim_random_mismatch_words": bad_rand, "sim_trace_mismatch_words": bad_trace,
                   "sat_equivalent_correct_key": eq, "sat_equivalent_zero_key": zero_eq,
                   "bench_roundtrip": bench_ok, "all_ok": ok},
    }
    if not ok:
        raise SystemExit(f"{block}: verification FAILED: {json.dumps(info['checks'])} cex={cex}")
    return lk, info


def report_md(m: dict) -> str:
    """Overhead + placement table (walkthrough §6.6). Area unit: a plain gate = 1;
    a LUT2 ~ 3 and a LUT3 ~ 7 (MUX2 equivalents, the walkthrough's estimate)."""
    L = [f"# LUT-Lock placement and overhead ({m['strategy']}, seed {m['seed']}, {m['key_bits']} key bits)", "",
         "Generated by `make lock` (tools/lutlock/lock.py). Area: plain gate = 1, LUT2 = 3, LUT3 = 7 "
         "(MUX2-equivalent estimate); the key register adds 1 flop per key bit.", "",
         "| block | strategy | LUTs (cap) | candidates | key bits | cells | area before -> after | "
         "depth before -> after | adjacent LUT pairs | p1 source | checks |",
         "|---|---|---|---|---|---|---|---|---|---|---|"]
    for b, i in m["blocks"].items():
        n2 = sum(1 for l in i["luts"] if l["lut"] == "LUT2")
        n3 = sum(1 for l in i["luts"] if l["lut"] == "LUT3")
        after = i["cells"] - n2 - n3 + 3 * n2 + 7 * n3
        c = i["checks"]
        ok = "sim + SAT equivalent; zero key differs; bench ok" if c["all_ok"] else "FAILED"
        L.append(f"| {b} | {i['strategy']} | {i['placed']} ({i['capacity_lutlock']}) | {i['candidates']} | "
                 f"{i['key_bits']} | {i['cells']} | {i['cells']} -> {after} (+{100 * (after - i['cells']) / i['cells']:.0f} %) | "
                 f"{i['depth_before']} -> {i['depth_after']} | {i['rule3_violations']} | {i['p1_source']} | {ok} |")
    L += ["", "## Chosen gates", "", "| block | gate | was | LUT | key bits | correct cfg | p1 (workload) |",
          "|---|---|---|---|---|---|---|"]
    for b, i in m["blocks"].items():
        for l in i["luts"]:
            L.append(f"| {b} | `{l['gate']}` | {l['was']} | {l['lut']} | [{l['key_hi']}:{l['key_lo']}] | "
                     f"{l['cfg']} | {l['p1']} |")
    return "\n".join(L) + "\n"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", required=True)
    ap.add_argument("--block", action="append", required=True, help="NAME=N (reads --synth/NAME.json)")
    ap.add_argument("--synth", default="synth")
    ap.add_argument("--strategy", default="lutlock", choices=["lutlock", "lutlock_fill", "lutlock_wide", "random"])
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--traces", help="trace directory (output_trace); omit for uniform-random p1")
    ap.add_argument("--depth-budget", type=int, help="max unit-delay depth (default: unchanged)")
    ap.add_argument("--report", help="also write a markdown overhead/placement report here")
    a = ap.parse_args(argv)
    os.makedirs(a.out, exist_ok=True)

    results = {}
    for spec in a.block:
        block, _, n = spec.partition("=")
        lk, info = lock_block(block, os.path.join(a.synth, f"{block}.json"), int(n), a.strategy, a.seed,
                              a.traces, a.depth_budget)
        results[block] = (lk, info)
        w = lambda fn, txt: open(os.path.join(a.out, fn), "w").write(txt)
        w(f"{block}_locked.v", locked_verilog(lk, f"{block}_locked"))
        w(f"{block}.v", wrapper_verilog(lk, block, f"{block}_locked", KEY_DEFINE.get(block, "KEY_BITS")))
        w(f"{block}_ck.v", correct_key_verilog(lk, block, f"{block}_locked"))
        w(f"{block}.bench", to_bench(lk))
        w(f"{block}.key", f"{lk.key:0{(lk.key_bits + 3) // 4}x}\n")

    # full key for the CPU: {ctrl_id key, ctrl_com key}
    layout = ["// LUT-Lock key layout. Generated by tools/lutlock/lock.py; do not edit."]
    full, total = 0, 0
    for block in KEY_ORDER:
        if block in results:
            lk = results[block][0]
            layout.append(f"`define {KEY_DEFINE[block]} {lk.key_bits}")
            full = (full << lk.key_bits) | lk.key
            total += lk.key_bits
    with open(os.path.join(a.out, "key_layout.svh"), "w") as f:
        f.write("\n".join(layout) + "\n")
    with open(os.path.join(a.out, "key.hex"), "w") as f:
        f.write(f"{full:0{(total + 3) // 4}x}\n")
    manifest = {"strategy": a.strategy, "seed": a.seed, "key_bits": total,
                "key_order": [b for b in KEY_ORDER if b in results],
                "blocks": {b: info for b, (_, info) in results.items()}}
    with open(os.path.join(a.out, "lock.json"), "w") as f:
        json.dump(manifest, f, indent=2)

    print(f"{'block':9} {'LUTs':>5} {'cap':>4} {'cands':>5} {'keybits':>7} {'depth':>8} {'adj':>4}  checks")
    for b, (_, i) in results.items():
        c = i["checks"]
        print(f"{b:9} {i['placed']:>5} {i['capacity_lutlock']:>4} {i['candidates']:>5} {i['key_bits']:>7} "
              f"{i['depth_before']:>3}->{i['depth_after']:<4} {i['rule3_violations']:>4}  "
              f"sim ok, SAT equiv (correct key) {'PROVEN' if c['sat_equivalent_correct_key'] else 'FAIL'}, "
              f"zero key {'differs' if not c['sat_equivalent_zero_key'] else 'EQUIVALENT?!'}, bench ok")
    print(f"key: {total} bits -> {os.path.join(a.out, 'key.hex')}")
    if a.report:
        with open(a.report, "w") as f:
            f.write(report_md(manifest))
    return 0


if __name__ == "__main__":
    sys.exit(main())
