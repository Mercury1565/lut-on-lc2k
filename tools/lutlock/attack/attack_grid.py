"""Run the SAT attack over a grid of circuits, LUT counts and placement strategies.

Each attack runs in its own process, so it can be killed at TIMEOUT. Results are appended
to CSV one row at a time; re-running skips the rows already there, so a stopped run can be
resumed. lutlock* placements are deterministic and run once; random runs RANDOM_SEEDS times.

Run: python -m lutlock.attack.attack_grid   (or `make attack`; settings below)
`make attack-summary` only prints the summary of the rows already in CSV.
"""

from __future__ import annotations

import csv
import multiprocessing
import os
import statistics
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor

# ---- settings ----
# circuit -> LUT counts to try. For ISCAS these are 1, 2, 3 and 5 % of the gates.
GRID = {
    "c6288": [24, 48, 72, 120],
    "c7552": [35, 70, 105, 175],
    "decoder": [2, 4, 8],
    "ctrl_com": [4, 8, 12],
    "ctrl_id": [8, 16, 30],
}
STRATEGIES = ["lutlock", "lutlock_fill", "lutlock_wide", "random"]
RANDOM_SEEDS = 5  # runs per random placement
TIMEOUT = 600  # seconds per attack
JOBS = 4  # parallel attacks: 2-4 on a laptop, at most cores - 2 on a desktop
CSV = "results/attack.csv"
ROOT = "."  # project root

FIELDS = [
    "circuit",
    "gates",
    "pis",
    "pos",
    "strategy",
    "n_req",
    "n_placed",
    "key_bits",
    "seed",
    "status",
    "dips",
    "time_s",
    "timeout_s",
    "mem_mb",
    "key_equivalent",
    "key_bit_equal",
    "key_hamming",
    "depth_before",
    "depth_after",
    "adj_pairs",
    "p1_source",
    "vars",
    "clauses",
]


def _attack_in_child(job, root, pipe, dips_so_far):
    """Runs in the child process. Sends ("start", row), then ("done", row) or ("error", text)."""
    from .sat_attack import run_one

    try:
        row = run_one(
            *job,
            root=root,
            on_start=lambda r: pipe.send(("start", r)),
            progress=lambda dips, _: setattr(dips_so_far, "value", dips),
        )
        pipe.send(("done", row))
    except Exception:
        pipe.send(("error", traceback.format_exc()))
    finally:
        pipe.close()


def run_job(circuit, strategy, n, seed, timeout, root) -> dict:
    """One attack in a child process. Returns its CSV row; status is timeout or error on failure."""
    context = multiprocessing.get_context("spawn")
    receive, send = context.Pipe(duplex=False)
    dips_so_far = context.Value("i", 0)
    child = context.Process(
        target=_attack_in_child,
        daemon=True,
        args=((circuit, strategy, n, seed), root, send, dips_so_far),
    )
    start = time.time()
    child.start()
    send.close()
    row = {
        "circuit": circuit,
        "strategy": strategy,
        "n_req": n,
        "seed": seed,
        "timeout_s": timeout,
    }
    while True:
        time_left = start + timeout - time.time()
        if time_left <= 0 or not receive.poll(time_left):
            row.update(
                status="timeout",
                dips=dips_so_far.value,
                time_s=round(time.time() - start, 1),
            )
            break
        try:
            kind, data = receive.recv()
        except EOFError:
            kind, data = "error", "child process died"
        if kind == "start":
            row.update({k: data[k] for k in FIELDS if k in data})
            continue
        if kind == "done":
            row.update({k: data[k] for k in FIELDS if k in data})
        else:
            row.update(
                status="error",
                dips=dips_so_far.value,
                time_s=round(time.time() - start, 1),
            )
            print(
                f"[error] {circuit} {strategy} {n} {seed}:\n{data[-2000:]}", flush=True
            )
        break
    if child.is_alive():
        child.kill()
    child.join()
    return row


def run_grid(
    grid=GRID,
    csv_path=CSV,
    timeout=TIMEOUT,
    jobs=JOBS,
    strategies=STRATEGIES,
    random_seeds=RANDOM_SEEDS,
):
    """Attack every (circuit, LUT count, strategy, seed) in grid that csv_path doesn't have yet."""
    done = set()
    if os.path.exists(csv_path):
        with open(csv_path) as f:
            done = {
                (r["circuit"], r["strategy"], int(r["n_req"]), int(r["seed"]))
                for r in csv.DictReader(f)
            }
    os.makedirs(os.path.dirname(os.path.abspath(csv_path)), exist_ok=True)
    is_new = not os.path.exists(csv_path)
    f = open(csv_path, "a", newline="")
    writer = csv.DictWriter(f, fieldnames=FIELDS, extrasaction="ignore")
    if is_new:
        writer.writeheader()
        f.flush()
    write_lock = threading.Lock()
    root = os.path.abspath(ROOT)

    def run_and_record(job):
        r = run_job(*job, timeout, root)
        with write_lock:
            writer.writerow(r)
            f.flush()
            print(
                f"{r['circuit']:9} {r['strategy']:12} n={r['n_req']:<3} seed={r['seed']} "
                f"placed={r.get('n_placed', '?')} {r['status']:8} dips={r.get('dips')} "
                f"t={r.get('time_s')}s equiv={r.get('key_equivalent', '')}",
                flush=True,
            )

    todo = []
    for circuit, lut_counts in grid.items():
        for n in lut_counts:
            for strategy in strategies:
                n_seeds = 1 if strategy.startswith("lutlock") else random_seeds
                todo += [
                    (circuit, strategy, n, s)
                    for s in range(1, n_seeds + 1)
                    if (circuit, strategy, n, s) not in done
                ]
    todo.sort(key=lambda job: -job[2])  # most LUTs first, so the slow ones start early
    print(f"{len(todo)} attacks, {jobs} parallel, timeout {timeout}s", flush=True)
    with ThreadPoolExecutor(jobs) as pool:
        list(pool.map(run_and_record, todo))
    f.close()


def median_time(rows: list, timeout) -> str:
    """Median attack time, or '>T' if the median run hit the timeout T, plus the number of timeouts."""
    times = sorted(
        float(r["time_s"]) if r["status"] == "solved" else float("inf") for r in rows
    )
    median = statistics.median(times) if times else None
    timeouts = sum(r["status"] == "timeout" for r in rows)
    text = f">{int(float(timeout))}" if median == float("inf") else f"{median:.2f}"
    if len(rows) > 1:
        text += f" ({timeouts}/{len(rows)} TO)" if timeouts else ""
    elif timeouts:
        text += " (TO)"
    return text


def print_summary(csv_path=CSV):
    with open(csv_path) as f:
        rows = list(csv.DictReader(f))
    wrong = [
        r for r in rows if r["status"] == "solved" and r["key_equivalent"] != "True"
    ]
    errors = [r for r in rows if r["status"] == "error"]
    circuits = list(dict.fromkeys(r["circuit"] for r in rows))
    strategies = list(dict.fromkeys(r["strategy"] for r in rows))
    lines = [
        "# SAT attack: LUT-Lock vs random placement",
        "",
        f"Source: `{csv_path}` ({len(rows)} attacks).",
        "Time = median wall-clock seconds to a key that is **proven functionally equivalent** "
        "(independent SAT miter); random placement = median over seeds; `>T` = the median run hit the "
        "timeout T. DIPs = median distinguishing inputs. Solver: CaDiCaL 1.5.3 (PySAT), one core per attack.",
        "",
    ]
    for c in circuits:
        rows_c = [r for r in rows if r["circuit"] == c]
        first = rows_c[0]
        lines += [
            f"## {c} ({first.get('gates', '?')} gates, {first.get('pis', '?')} PIs, "
            f"{first.get('pos', '?')} POs; p1: {first.get('p1_source', '')})",
            "",
            "| LUTs requested | "
            + " | ".join(f"{s}: placed / key bits / DIPs / time s" for s in strategies)
            + " |",
            "|---|" + "---|" * len(strategies),
        ]
        for n in sorted({int(r["n_req"]) for r in rows_c}):
            cells = []
            for s in strategies:
                runs = [
                    r for r in rows_c if r["strategy"] == s and int(r["n_req"]) == n
                ]
                if not runs:
                    cells.append("–")
                    continue
                placed = "/".join(sorted({r.get("n_placed", "?") for r in runs}))
                key_bits = "/".join(
                    sorted(
                        {r.get("key_bits", "?") for r in runs},
                        key=lambda x: (len(x), x),
                    )
                )
                dips = statistics.median(int(r["dips"] or 0) for r in runs)
                cells.append(
                    f"{placed} / {key_bits} / {dips:g} / {median_time(runs, runs[0]['timeout_s'])}"
                )
            lines.append(f"| {n} | " + " | ".join(cells) + " |")
        lines.append("")
    lines += [
        "## Checks",
        "",
        f"- Solved attacks whose key is NOT equivalent: **{len(wrong)}** (must be 0).",
        f"- Errors: {len(errors)}.",
        f"- Recovered key bit-equal to the lock's key: "
        f"{sum(r['key_bit_equal'] == 'True' for r in rows)} of {sum(r['status'] == 'solved' for r in rows)} solved "
        "(the rest are different but equivalent keys).",
        "",
    ]
    print("\n".join(lines))


def main():
    run_grid()
    print_summary()


if __name__ == "__main__":
    main()
