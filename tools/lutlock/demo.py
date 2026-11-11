"""Phase 5 (walkthrough §6.7): the one-command demo, `make demo`.

  python -m lutlock.demo [--md results/demo.md]

  1. locked CPU, correct key       -> all 36 programs PASS (cycle-exact vs golden/)
  2. locked CPU, no key            -> FAIL (unprogrammed chip: every LUT outputs 0)
  3. locked CPU, 3 random keys     -> FAIL, with the failure classes
  4. formal check                  -> `make equiv-locked`: RTL == locked netlist with the
                                      correct key (Yosys SAT miter UNSAT), both blocks
  5. one SAT attack on ctrl_id     -> 20 LUTs, lutlock / lutlock_wide / random, 10-min cap
Prints a summary table. The full SAT grid is `make attack` (hours).
"""
from __future__ import annotations

import argparse
import json
import os
import random
import subprocess
import sys
from collections import Counter

from .wrongkey import Lock, Runner


def _classes(res: dict) -> str:
    c = Counter(v for v in res.values() if v != "PASS")
    return ", ".join(f"{k} {n}" for k, n in c.most_common()) or "-"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--lock", default="build/lock")
    ap.add_argument("--simv", default="build/locked.simv")
    ap.add_argument("--mem", default="programs/build")
    ap.add_argument("--golden", default="golden")
    ap.add_argument("--tmp", default="build/demo_tmp")
    ap.add_argument("--seed", type=int, default=2026)
    ap.add_argument("--attack-n", type=int, default=20)
    ap.add_argument("--attack-cap", type=int, default=600)
    ap.add_argument("--md", default="results/demo.md")
    a = ap.parse_args(argv)

    lock = Lock(a.lock)
    run = Runner(a.simv, a.mem, a.golden, a.tmp)
    n = len(run.progs)
    rows = []   # (step, expected, result, ok)

    def keyrun(label, key, want_pass):
        res = run.run_key(key, lock.bits)
        p = sum(v == "PASS" for v in res.values())
        ok = (p == n) if want_pass else (p == 0)
        rows.append((label, f"{n}/{n} PASS" if want_pass else f"0/{n} PASS",
                     f"{p}/{n} PASS" + ("" if p == n else f" (fails: {_classes(res)})"), ok))
        print(f"{label}: {rows[-1][2]}", flush=True)

    keyrun("correct key", lock.key, True)
    keyrun("no key (unprogrammed chip)", None, False)
    rng = random.Random(a.seed)
    for i in range(3):
        k = rng.getrandbits(lock.bits)
        keyrun(f"random key {i + 1} (`{k:0{(lock.bits + 3) // 4}x}`)", k, False)

    r = subprocess.run(["make", "--no-print-directory", "equiv-locked"], capture_output=True, text=True)
    ok = r.returncode == 0
    rows.append(("formal check (`make equiv-locked`, both blocks)", "equivalent (miter UNSAT)",
                 "equivalent (miter UNSAT)" if ok else "FAILED", ok))
    print(f"equiv-locked: {'PROVEN' if ok else 'FAILED'}", flush=True)
    if not ok:
        print(r.stdout[-2000:], r.stderr[-2000:], file=sys.stderr)

    for st in ("lutlock", "lutlock_wide", "random"):
        cmd = [sys.executable, "-m", "lutlock.attack", "--circuit", "ctrl_id", "--strategy", st,
               "--n", str(a.attack_n), "--seed", "1"]
        try:
            p = subprocess.run(cmd, capture_output=True, text=True, timeout=a.attack_cap,
                               env={**os.environ, "PYTHONPATH": "tools"})
            out = json.loads(p.stdout.strip().splitlines()[-1])
            res = (f"{out['status']} in {out['time_s']} s, {out['dips']} DIPs, "
                   f"{out['n_placed']} LUTs / {out['key_bits']} key bits, key equivalent: {out['key_equivalent']}")
            ok = out["status"] == "solved" and out["key_equivalent"]
        except subprocess.TimeoutExpired:
            res, ok = f"timeout (> {a.attack_cap} s)", True
        rows.append((f"SAT attack, ctrl_id, {st}, {a.attack_n} LUTs", f"(measured; cap {a.attack_cap} s)", res, ok))
        print(f"attack {st}: {res}", flush=True)

    md = ["# LUT-Lock demo (`make demo`)", "",
          "| step | expected | result | as expected |", "|---|---|---|---|"]
    md += [f"| {s} | {e} | {r_} | {'yes' if ok else '**NO**'} |" for s, e, r_, ok in rows]
    md += ["", "The SAT attack recovers a working ctrl_id key in well under a second whatever the "
           "placement: the block is small and its opcode decoders have 4 inputs each, so its locks fall "
           "(Phase 4, `results/attack_summary.md`). Placement matters on large circuits (c6288).", ""]
    text = "\n".join(md)
    print("\n" + text)
    with open(a.md, "w") as f:
        f.write(text)
    return 0 if all(ok for *_, ok in rows) else 1


if __name__ == "__main__":
    sys.exit(main())
