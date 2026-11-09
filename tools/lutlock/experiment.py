"""Phase 4 experiment grid: SAT-attack time, LUT-Lock vs random placement.

Runs `python -m lutlock.attack` as one subprocess per job (so a job can be killed at
the timeout and its peak memory is its own), in parallel, appending one CSV row per job.
Re-running with the same --csv skips jobs already recorded (resumable).

  python -m lutlock.experiment run --csv results/attack.csv --timeout 600 --jobs 10 \\
      --circuits c432 c880 c6288 c7552 ctrl_id ctrl_com decoder --luts 8 16 32 64 \\
      --random-seeds 5
  python -m lutlock.experiment summary --csv results/attack.csv --md results/attack_summary.md

LUT-Lock placement is deterministic (no seed), so it runs once per (circuit, LUTs);
random placement runs --random-seeds times. The SAT solver is deterministic too.
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import statistics
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor

FIELDS = ["circuit", "gates", "pis", "pos", "strategy", "n_req", "n_placed", "key_bits", "seed",
          "status", "dips", "time_s", "timeout_s", "mem_mb", "key_equivalent", "key_bit_equal",
          "key_hamming", "depth_before", "depth_after", "adj_pairs", "p1_source", "vars", "clauses"]


def run_job(circuit, strategy, n, seed, timeout, root):
    cmd = [sys.executable, "-m", "lutlock.attack", "--circuit", circuit, "--strategy", strategy,
           "--n", str(n), "--seed", str(seed), "--root", root]
    env = dict(os.environ, PYTHONPATH=os.path.join(root, "tools"))
    t0 = time.time()
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, env=env, cwd=root)
        out, err, timed_out = p.stdout, p.stderr, False
    except subprocess.TimeoutExpired as e:
        out = e.stdout.decode() if isinstance(e.stdout, bytes) else (e.stdout or "")
        err = e.stderr.decode() if isinstance(e.stderr, bytes) else (e.stderr or "")
        timed_out = True
    row = {"circuit": circuit, "strategy": strategy, "n_req": n, "seed": seed, "timeout_s": timeout}
    meta = None
    dips, last_t = 0, None
    for line in err.splitlines():
        if line.startswith("{"):
            try:
                meta = json.loads(line)
            except json.JSONDecodeError:
                pass
        elif line.startswith("dip "):
            _, d, t = line.split()
            dips, last_t = int(d), float(t)
    if meta:
        row.update({k: meta[k] for k in FIELDS if k in meta})
    if timed_out:
        row.update(status="timeout", dips=dips, time_s=round(time.time() - t0, 1))
        return row
    try:
        res = json.loads(out.strip().splitlines()[-1])
        row.update({k: res[k] for k in FIELDS if k in res})
    except (IndexError, json.JSONDecodeError):
        row.update(status="error", dips=dips, time_s=round(time.time() - t0, 1))
        sys.stderr.write(f"[error] {circuit} {strategy} {n} {seed}:\n{err[-2000:]}\n")
    return row


def cmd_run(a):
    root = os.path.abspath(a.root)
    done = set()
    if os.path.exists(a.csv):
        with open(a.csv) as f:
            for r in csv.DictReader(f):
                done.add((r["circuit"], r["strategy"], int(r["n_req"]), int(r["seed"])))
    jobs = []
    for c in a.circuits:
        for n in a.luts:
            for st in a.strategies:
                seeds = range(1, 2) if st.startswith("lutlock") else range(1, a.random_seeds + 1)
                for s in seeds:
                    if (c, st, n, s) not in done:
                        jobs.append((c, st, n, s))
    # biggest first so the long ones start early
    jobs.sort(key=lambda j: (-j[2], j[0]))
    print(f"{len(jobs)} jobs ({len(done)} already in {a.csv}), {a.jobs} parallel, timeout {a.timeout}s",
          flush=True)
    os.makedirs(os.path.dirname(os.path.abspath(a.csv)), exist_ok=True)
    new = not os.path.exists(a.csv)
    lock = threading.Lock()
    f = open(a.csv, "a", newline="")
    w = csv.DictWriter(f, fieldnames=FIELDS, extrasaction="ignore")
    if new:
        w.writeheader()
        f.flush()

    def go(j):
        r = run_job(*j, a.timeout, root)
        with lock:
            w.writerow(r)
            f.flush()
            print(f"{r['circuit']:9} {r['strategy']:12} n={r['n_req']:<3} seed={r['seed']} "
                  f"placed={r.get('n_placed', '?')} {r['status']:8} dips={r.get('dips')} "
                  f"t={r.get('time_s')}s equiv={r.get('key_equivalent', '')}", flush=True)

    with ThreadPoolExecutor(a.jobs) as ex:
        list(ex.map(go, jobs))
    f.close()


def _fmt_t(rows, timeout):
    """Median time; '>T' if the median job timed out; plus #timeouts."""
    ts = sorted(float(r["time_s"]) if r["status"] == "solved" else float("inf") for r in rows)
    med = statistics.median(ts) if ts else None
    to = sum(r["status"] == "timeout" for r in rows)
    s = f">{int(float(timeout))}" if med == float("inf") else f"{med:.2f}"
    if len(rows) > 1:
        s += f" ({to}/{len(rows)} TO)" if to else ""
    elif to:
        s += " (TO)"
    return s


def cmd_summary(a):
    with open(a.csv) as f:
        rows = [r for r in csv.DictReader(f)]
    bad = [r for r in rows if r["status"] == "solved" and r["key_equivalent"] != "True"]
    errs = [r for r in rows if r["status"] == "error"]
    circuits = list(dict.fromkeys(r["circuit"] for r in rows))
    strategies = list(dict.fromkeys(r["strategy"] for r in rows))
    L = ["# SAT attack: LUT-Lock vs random placement", "",
         f"Source: `{a.csv}` ({len(rows)} attacks). Generated by `python -m lutlock.experiment summary`.",
         "Time = median wall-clock seconds to a key that is **proven functionally equivalent** "
         "(independent SAT miter); random placement = median over seeds; `>T` = the median run hit the "
         "timeout T. DIPs = median distinguishing inputs. Solver: CaDiCaL 1.5.3 (PySAT), one core per attack.", ""]
    for c in circuits:
        cr = [r for r in rows if r["circuit"] == c]
        g = cr[0].get("gates", "?")
        L += [f"## {c} ({g} gates, {cr[0].get('pis', '?')} PIs, {cr[0].get('pos', '?')} POs; p1: {cr[0].get('p1_source', '')})", "",
              "| LUTs requested | " + " | ".join(f"{s}: placed / key bits / DIPs / time s" for s in strategies) + " |",
              "|---|" + "---|" * len(strategies)]
        for n in sorted({int(r["n_req"]) for r in cr}):
            cells = []
            for s in strategies:
                rs = [r for r in cr if r["strategy"] == s and int(r["n_req"]) == n]
                if not rs:
                    cells.append("–")
                    continue
                placed = "/".join(sorted({r.get("n_placed", "?") for r in rs}))
                kb = "/".join(sorted({r.get("key_bits", "?") for r in rs}, key=lambda x: (len(x), x)))
                dips = statistics.median(int(r["dips"] or 0) for r in rs)
                cells.append(f"{placed} / {kb} / {dips:g} / {_fmt_t(rs, rs[0]['timeout_s'])}")
            L.append(f"| {n} | " + " | ".join(cells) + " |")
        L.append("")
    L += ["## Checks", "",
          f"- Solved attacks whose key is NOT equivalent: **{len(bad)}** (must be 0).",
          f"- Errors: {len(errs)}.",
          f"- Recovered key bit-equal to the lock's key: "
          f"{sum(r['key_bit_equal'] == 'True' for r in rows)} of {sum(r['status'] == 'solved' for r in rows)} solved "
          "(the rest are different but equivalent keys).", ""]
    with open(a.md, "w") as f:
        f.write("\n".join(L))
    print("\n".join(L))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--csv", required=True)
    r.add_argument("--circuits", nargs="+", required=True)
    r.add_argument("--luts", nargs="+", type=int, required=True)
    r.add_argument("--strategies", nargs="+", default=["lutlock", "random"])
    r.add_argument("--random-seeds", type=int, default=5)
    r.add_argument("--timeout", type=float, default=600)
    r.add_argument("--jobs", type=int, default=max(1, (os.cpu_count() or 2) - 2))
    r.add_argument("--root", default=".")
    s = sub.add_parser("summary")
    s.add_argument("--csv", required=True)
    s.add_argument("--md", required=True)
    a = ap.parse_args(argv)
    return {"run": cmd_run, "summary": cmd_summary}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
