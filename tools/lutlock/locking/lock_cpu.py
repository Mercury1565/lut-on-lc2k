"""Lock the CPU control blocks and write the locked netlists and the key to OUT_DIR.

For each block: pick gates (placement.py), replace them with LUTs (locked_netlist.py), then
check the result before writing anything:
  - simulation: with the correct key, outputs equal the original on random and traced inputs
  - SAT: with the correct key, the locked block equals the original for every input
  - SAT: with the all-zero key (an unprogrammed chip), it does not
  - the written .bench file computes the same function as the locked netlist

Files written per block <b>: <b>_locked.v, <b>.v (drop-in for the CPU), <b>_ck.v (correct
key tied on, for proofs only), <b>.bench, <b>.key. Plus key.hex (the full CPU key),
key_layout.svh (key widths for the RTL), lock.json (what was chosen, and the checks), and
one provisioned chip for simulation: chip_otp.hex (a random device share for its OTP) and
chip_blob.hex (key XOR device share, the blob its board loads at power-up).

Run: python -m lutlock.locking.lock_cpu   (or `make lock`; settings below)
"""

from __future__ import annotations

import json
import os
import random
import secrets

import numpy as np

from ..circuit.bench import parse_bench, write_bench
from ..circuit.cnf import equivalent
from ..circuit.netlist import Netlist, random_input_words
from ..circuit.traces import load_vectors, trace_files
from .locked_netlist import (
    LockedNetlist,
    correct_key_verilog,
    lock_netlist,
    locked_verilog,
    wrapper_verilog,
)
from .metrics import is_candidate, uniform_p1, workload_p1
from .placement import capacity, place

# ---- settings ----
BLOCKS = {"ctrl_id": 8, "ctrl_com": 4}  # block -> number of LUTs
STRATEGY = "lutlock_wide"  # lutlock_wide | lutlock | lutlock_fill | random
SEED = 1
DEPTH_BUDGET = None  # max logic depth; None = keep the original depth
SYNTH_DIR = "synth"  # reads <block>.json from here
TRACE_DIR = "output_trace"  # workload traces for p1; None = uniform random inputs
OUT_DIR = "build/lock"

KEY_ORDER = ["ctrl_id", "ctrl_com"]  # key.hex = {ctrl_id key, ctrl_com key}
KEY_DEFINE = {"ctrl_id": "KEY_ID_BITS", "ctrl_com": "KEY_COM_BITS"}


def locked_input_words(
    orig: Netlist, lk: LockedNetlist, words: np.ndarray, key: int
) -> np.ndarray:
    """Simulator input for the locked netlist: the same data inputs as `words`, plus `key`."""
    original_position = orig.input_index()
    locked_words = np.zeros((lk.netlist.n_inputs, words.shape[1]), np.uint64)

    for (port, i), k in lk.netlist.input_index().items():
        if port == "key":
            locked_words[k] = np.uint64(2**64 - 1) if (key >> i) & 1 else np.uint64(0)
        else:
            locked_words[k] = words[original_position[(port, i)]]

    return locked_words


def count_mismatches(
    orig: Netlist, lk: LockedNetlist, words: np.ndarray, key: int
) -> int:
    """Number of 64-vector words in which some output of locked(key) differs from the original."""
    expected = dict(zip(orig.output_names(), orig.simulate(words)))
    got = lk.netlist.simulate(locked_input_words(orig, lk, words, key))
    differ = np.zeros(words.shape[1], np.uint64)

    for name, row in zip(lk.netlist.output_names(), got):
        differ |= expected[name] ^ row

    return int(np.count_nonzero(differ))


def bench_matches(lk: LockedNetlist, n: int = 2048, seed: int = 3) -> bool:
    """Does the .bench text we write compute the same function as the locked netlist?"""
    bench = parse_bench(bench_text(lk), top=lk.netlist.top)
    bench_position = bench.input_index()
    bench_outputs = {name: k for k, (name, _) in enumerate(bench.output_names())}
    rng = random.Random(seed)
    vectors, bench_vectors = [], []

    for _ in range(n):
        v = rng.getrandbits(lk.netlist.n_inputs)
        vb = 0
        for (port, i), k in lk.netlist.input_index().items():
            if (v >> k) & 1:
                name = ("key", i) if port == "key" else (f"{port}_{i}", 0)
                vb |= 1 << bench_position[name]
        vectors.append(v)
        bench_vectors.append(vb)

    for x, y in zip(lk.netlist.eval_ints(vectors), bench.eval_ints(bench_vectors)):
        for k, (port, i) in enumerate(lk.netlist.output_names()):
            if (x >> k) & 1 != (y >> bench_outputs[f"{port}_{i}_o"]) & 1:
                return False

    return True


def bench_text(lk: LockedNetlist) -> str:
    nl = lk.netlist
    return write_bench(
        nl,
        f"LUT-Lock locked {nl.top}: {len(lk.luts)} LUTs, {lk.key_bits} key inputs (tools/lutlock)",
    )


def lock_block(
    block: str,
    json_path: str,
    n: int,
    strategy: str,
    seed: int,
    trace_dir: str | None,
    depth_budget: int | None,
) -> tuple[LockedNetlist, dict]:
    """Lock one block and check it. Returns the locked netlist and its lock.json entry."""
    nl = Netlist.from_yosys_json(json_path)

    if trace_dir:
        p1, n_cycles = workload_p1(nl, trace_dir, block)
        p1_source = f"workload traces ({n_cycles} cycles)"
    else:
        p1, p1_source = uniform_p1(nl), "uniform random vectors (2^16)"

    placement = place(nl, n, strategy, seed=seed, p1=p1, depth_budget=depth_budget)
    if not placement.chosen:
        raise SystemExit(f"{block}: no LUT could be placed")
    lk = lock_netlist(nl, placement.chosen)

    random_mismatches = count_mismatches(
        nl, lk, random_input_words(nl.n_inputs, 1 << 14, seed=seed + 100), lk.key
    )
    trace_mismatches = None

    if trace_dir:
        words, _, _ = load_vectors(nl, trace_files(trace_dir, block))
        trace_mismatches = count_mismatches(nl, lk, words, lk.key)

    correct_key_ok, counterexample = equivalent(nl, lk.netlist, lk.key_inputs())
    zero_key_ok, _ = equivalent(nl, lk.netlist, lk.key_inputs(0))
    bench_ok = bench_matches(lk)
    all_ok = (
        random_mismatches == 0
        and not trace_mismatches
        and correct_key_ok
        and not zero_key_ok
        and bench_ok
    )

    info = {
        "block": block,
        "strategy": strategy,
        "seed": seed,
        "requested": n,
        "placed": len(placement.chosen),
        "capacity_lutlock": capacity(nl, p1, depth_budget),
        "candidates": sum(is_candidate(g) for g in nl.gates),
        "cells": len(nl.gates),
        "key_bits": lk.key_bits,
        "key_hex": f"{lk.key:x}",
        "depth_before": placement.depth_before,
        "depth_after": placement.depth_after,
        "depth_budget": placement.depth_budget,
        "rule3_violations": placement.adjacent_luts,
        "p1_source": p1_source,
        "luts": [
            {
                "gate": lut.gate,
                "was": lut.orig_type.strip("$_"),
                "lut": f"LUT{lut.n}",
                "key_lo": lut.lo,
                "key_hi": lut.lo + (1 << lut.n) - 1,
                "cfg": f"{lut.cfg:0{(1 << lut.n) // 4}x}",
                "p1": round(p1.get(lut.gate, 0.5), 4),
            }
            for lut in lk.luts
        ],
        "checks": {
            "sim_random_mismatch_words": random_mismatches,
            "sim_trace_mismatch_words": trace_mismatches,
            "sat_equivalent_correct_key": correct_key_ok,
            "sat_equivalent_zero_key": zero_key_ok,
            "bench_roundtrip": bench_ok,
            "all_ok": all_ok,
        },
    }
    if not all_ok:
        raise SystemExit(
            f"{block}: verification FAILED: {json.dumps(info['checks'])} cex={counterexample}"
        )
    return lk, info


def write_file(name: str, text: str):
    with open(os.path.join(OUT_DIR, name), "w") as f:
        f.write(text)


def main():
    os.makedirs(OUT_DIR, exist_ok=True)
    locked = {}
    for block, n in BLOCKS.items():
        lk, info = lock_block(
            block,
            os.path.join(SYNTH_DIR, f"{block}.json"),
            n,
            STRATEGY,
            SEED,
            TRACE_DIR,
            DEPTH_BUDGET,
        )
        locked[block] = (lk, info)
        write_file(f"{block}_locked.v", locked_verilog(lk, f"{block}_locked"))
        write_file(
            f"{block}.v",
            wrapper_verilog(
                lk, block, f"{block}_locked", KEY_DEFINE.get(block, "KEY_BITS")
            ),
        )
        write_file(f"{block}_ck.v", correct_key_verilog(lk, block, f"{block}_locked"))
        write_file(f"{block}.bench", bench_text(lk))
        write_file(f"{block}.key", f"{lk.key:0{(lk.key_bits + 3) // 4}x}\n")

    # The CPU key is the block keys concatenated in KEY_ORDER, first block in the high bits.
    layout = [
        "// LUT-Lock key layout. Generated by tools/lutlock/locking/lock_cpu.py; do not edit."
    ]
    full_key, total_bits = 0, 0
    for block in KEY_ORDER:
        if block in locked:
            lk = locked[block][0]
            layout.append(f"`define {KEY_DEFINE[block]} {lk.key_bits}")
            full_key = (full_key << lk.key_bits) | lk.key
            total_bits += lk.key_bits
    write_file("key_layout.svh", "\n".join(layout) + "\n")
    digits = (total_bits + 3) // 4
    write_file("key.hex", f"{full_key:0{digits}x}\n")
    device_share = secrets.randbits(total_bits)
    write_file("chip_otp.hex", f"{device_share:0{digits}x}\n")
    write_file("chip_blob.hex", f"{full_key ^ device_share:0{digits}x}\n")
    manifest = {
        "strategy": STRATEGY,
        "seed": SEED,
        "key_bits": total_bits,
        "key_order": [b for b in KEY_ORDER if b in locked],
        "blocks": {b: info for b, (_, info) in locked.items()},
    }
    with open(os.path.join(OUT_DIR, "lock.json"), "w") as f:
        json.dump(manifest, f, indent=2)

    print(
        f"{'block':9} {'LUTs':>5} {'max':>4} {'gates':>5} {'keybits':>7} {'depth':>8} {'adj':>4}"
    )
    for block, (_, i) in locked.items():
        print(
            f"{block:9} {i['placed']:>5} {i['capacity_lutlock']:>4} {i['candidates']:>5} {i['key_bits']:>7} "
            f"{i['depth_before']:>3}->{i['depth_after']:<4} {i['rule3_violations']:>4}"
        )
    print(
        f"all checks passed; key: {total_bits} bits -> {os.path.join(OUT_DIR, 'key.hex')}"
    )


if __name__ == "__main__":
    main()
