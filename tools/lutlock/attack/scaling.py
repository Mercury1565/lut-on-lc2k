"""Does the advantage of placement over random grow with the size of the locked logic?

Three series of circuits. Each circuit is locked at 1, 2, 3 and 5 % of its gates with every
placement strategy and attacked (attack_grid.run_grid; random placement uses RANDOM_SEEDS):

  processor   ctrl_com, ctrl_id -> stage_com (adds the ALU, branch compare and memory
              address) -> cpu_scan (the whole CPU, every flip-flop cut at the scan chain)
  alu         the LC2K ALU's operations at 8, 16 and 32 bits (benchmarks/scaling/alu.sv)
  multiplier  4 x 4 to 16 x 16 (benchmarks/scaling/mult.sv): LC2K has none, full-scale cores do

The summary gives, per circuit and LUT count, the median attack time of each strategy, the
advantage of lutlock_wide over random, and the time per DIP (how hard each SAT query is).

Run: python -m lutlock.attack.scaling   (or `make scaling`; settings below)
`make scaling-summary` only prints the summary of the rows already in CSV.
"""

from __future__ import annotations

import csv
import statistics

from .attack_grid import STRATEGIES, median_time, run_grid
from .sat_attack import load_circuit

# ---- settings ----
SERIES = {  # keep the netlists in sync with SCALING_NETLISTS in the Makefile
    "processor": ["ctrl_com", "ctrl_id", "stage_com", "cpu_scan"],
    "alu": ["alu8", "alu16", "alu32"],
    "multiplier": ["mult4", "mult8", "mult12", "mult16"],
}
PERCENT = (1, 2, 3, 5)  # LUTs as a share of the circuit's gates
RANDOM_SEEDS = 5
TIMEOUT = 3600  # seconds per attack
JOBS = 4  # parallel attacks: 2-4 on a laptop, at most cores - 2 on a desktop
CSV = "results/scaling.csv"
ROOT = "."


def lut_counts(gates: int) -> list[int]:
    """The LUT counts for PERCENT of `gates` (at least 1; duplicates merged)."""
    return sorted({max(1, round(gates * p / 100)) for p in PERCENT})


def median_seconds(runs: list) -> float:
    """Median attack time; a run that timed out counts as infinitely long."""
    return statistics.median(
        float(r["time_s"]) if r["status"] == "solved" else float("inf") for r in runs
    )


def seconds_per_dip(runs: list) -> str:
    """Median attack time per DIP (for runs that timed out: up to the timeout)."""
    values = [float(r["time_s"]) / int(r["dips"]) for r in runs if int(r["dips"] or 0)]
    return f"{statistics.median(values):.3g}" if values else "–"


def advantage(wide: list, random: list) -> str:
    """Median lutlock_wide time over median random time."""
    w, r = median_seconds(wide), median_seconds(random)
    if r == float("inf"):
        return "–"
    if w == float("inf"):
        return f"> {float(wide[0]['timeout_s']) / r:.0f}×"
    return f"{w / r:.2g}×"


def print_summary(csv_path: str = CSV):
    with open(csv_path) as f:
        rows = list(csv.DictReader(f))
    lines = [
        "# Scaling study: placement advantage vs size of the locked logic",
        "",
        f"Source: `{csv_path}` ({len(rows)} attacks). Times are median seconds to a key proven "
        "equivalent; random = median over seeds; `>T` = the median run hit the timeout T. "
        "*wide / random* = how many times longer lutlock_wide takes than random. "
        "*s per DIP* = median attack time per distinguishing input.",
    ]
    for series, circuits in SERIES.items():
        lines += [
            "",
            f"## {series}",
            "",
            "| circuit | gates | LUTs (% of gates) | "
            + " | ".join(STRATEGIES)
            + " | wide / random | s per DIP: random / wide |",
            "|---|---|---|" + "---|" * len(STRATEGIES) + "---|---|",
        ]
        for circuit in circuits:
            rows_c = [r for r in rows if r["circuit"] == circuit]
            for n in sorted({int(r["n_req"]) for r in rows_c}):
                runs = {
                    s: [r for r in rows_c if r["strategy"] == s and int(r["n_req"]) == n]
                    for s in STRATEGIES
                }
                gates = int(rows_c[0]["gates"])
                times = [
                    median_time(runs[s], runs[s][0]["timeout_s"]) if runs[s] else "–"
                    for s in STRATEGIES
                ]
                lines.append(
                    f"| {circuit} | {gates} | {n} ({100 * n / gates:.1f} %) | "
                    + " | ".join(times)
                    + f" | {advantage(runs['lutlock_wide'], runs['random'])}"
                    + f" | {seconds_per_dip(runs['random'])} / {seconds_per_dip(runs['lutlock_wide'])} |"
                )
    wrong = [r for r in rows if r["status"] == "solved" and r["key_equivalent"] != "True"]
    errors = [r for r in rows if r["status"] == "error"]
    lines += [
        "",
        f"Checks: solved attacks whose key is NOT equivalent: **{len(wrong)}** (must be 0); "
        f"errors: {len(errors)}.",
    ]
    print("\n".join(lines))


def main():
    grid = {}
    for circuits in SERIES.values():
        for circuit in circuits:
            netlist, _, _ = load_circuit(circuit, ROOT)
            grid[circuit] = lut_counts(len(netlist.gates))
    run_grid(grid, CSV, TIMEOUT, JOBS, STRATEGIES, RANDOM_SEEDS)
    print_summary(CSV)


if __name__ == "__main__":
    main()
