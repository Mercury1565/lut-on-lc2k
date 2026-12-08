"""Area and logic-depth cost of every lock in the SAT-attack experiments, measured by synthesis.

Each lock recorded in SOURCES (circuit, strategy, LUT count, seed) is rebuilt exactly as the
attack built it, written as Verilog and synthesized with the flow and gate set of
yosys/synth.sh. The unlocked circuit goes through the same flow, so both are optimized alike.

  cells   gates after synthesis. A LUT2 maps to 3 MUX cells and a LUT3 to 7, and synthesis
          cannot simplify logic across a LUT, so the cost can exceed the LUT cells alone.
  depth   longest topological path (Yosys `ltp`), in gates.

The key storage (about 4 cells per key bit, SYSTEM_SPEC §2.4) is not included; key_bits is
recorded so it can be added.

Run: python -m lutlock.attack.area   (or `make area`; settings below)
`make area-summary` only prints the summary of the rows already in CSV.
"""

from __future__ import annotations

import csv
import functools
import os
import re
import statistics
import subprocess
import tempfile
from concurrent.futures import ProcessPoolExecutor, as_completed

from ..circuit.netlist import Netlist, Port
from ..locking.locked_netlist import lock_netlist, locked_verilog
from .sat_attack import load_circuit, lock_circuit

# ---- settings ----
SOURCES = ("results/attack.csv", "results/scaling.csv")  # the locks to measure
CSV = "results/area.csv"
JOBS = 8  # parallel syntheses: at most cores - 2
YOSYS = os.environ.get("YOSYS", "yosys")
ROOT = "."
STRATEGIES = ("random", "lutlock", "lutlock_fill", "lutlock_wide")

FIELDS = [
    "circuit", "strategy", "n_req", "seed", "lut2", "lut3", "key_bits",
    "cells_before", "cells_after", "area_pct", "depth_before", "depth_after",
]


def recorded_locks(sources=SOURCES) -> list[tuple]:
    """(circuit, strategy, LUT count, seed) of every attack in the source CSVs, once each."""
    locks = set()
    for path in sources:
        with open(path) as f:
            for r in csv.DictReader(f):
                locks.add((r["circuit"], r["strategy"], int(r["n_req"]), int(r["seed"])))
    return sorted(locks, key=lambda lock: (-lock[2], lock))  # most LUTs first: slowest


@functools.lru_cache(maxsize=None)
def circuit(name: str):
    """The netlist and p1 the attack used (cached: computing p1 is slow on large circuits).
    Ports whose name is not a Verilog identifier (ISCAS uses numbers, and c7552 has an input
    and an output both named 241) become i_<name> / o_<name>."""
    nl, p1, _ = load_circuit(name, ROOT)
    ports = [p if p.name.isidentifier() else Port(f"{p.direction[0]}_{p.name}", p.direction, p.bits)
             for p in nl.ports]
    return Netlist(nl.top, ports, nl.gates), p1


def synthesize(verilog: str, top: str) -> tuple[int, int]:
    """(cells, depth) of a Verilog netlist after the synth.sh flow."""
    lut_sv = os.path.abspath(os.path.join(ROOT, "verilog", "lut.sv"))
    with tempfile.TemporaryDirectory() as tmp:
        src, rep = os.path.join(tmp, "locked.v"), os.path.join(tmp, "stat.rep")
        with open(src, "w") as f:
            f.write(verilog)
        script = (
            f"read_verilog -sv {src} {lut_sv}; synth -flatten -top {top}; "
            "abc -g AND,NAND,OR,NOR,XOR,XNOR,ANDNOT,ORNOT,MUX; opt_clean -purge; "
            f"tee -q -o {rep} stat; tee -q -a {rep} ltp -noff"
        )
        subprocess.run([YOSYS, "-q", "-p", script], check=True, capture_output=True)
        report = open(rep).read()
    cells = int(re.search(r"^\s*(\d+) cells$", report, re.M).group(1))
    depth = int(re.search(r"Longest topological path in \S+ \(length=(\d+)\)", report).group(1))
    return cells, depth


@functools.lru_cache(maxsize=None)
def unlocked(name: str) -> tuple[int, int]:
    nl, _ = circuit(name)
    return synthesize(locked_verilog(lock_netlist(nl, []), name), name)


def measure(name: str, strategy: str, n: int, seed: int) -> dict:
    nl, p1 = circuit(name)
    lk, _ = lock_circuit(nl, p1, strategy, n, seed)
    cells_before, depth_before = unlocked(name)
    cells_after, depth_after = synthesize(locked_verilog(lk, name), name)
    return {
        "circuit": name, "strategy": strategy, "n_req": n, "seed": seed,
        "lut2": sum(lut.n == 2 for lut in lk.luts),
        "lut3": sum(lut.n == 3 for lut in lk.luts),
        "key_bits": lk.key_bits,
        "cells_before": cells_before, "cells_after": cells_after,
        "area_pct": round(100 * (cells_after - cells_before) / cells_before, 2),
        "depth_before": depth_before, "depth_after": depth_after,
    }


def run(csv_path=CSV, jobs=JOBS):
    """Measure every recorded lock that csv_path doesn't have yet."""
    done = set()
    if os.path.exists(csv_path):
        with open(csv_path) as f:
            done = {(r["circuit"], r["strategy"], int(r["n_req"]), int(r["seed"]))
                    for r in csv.DictReader(f)}
    todo = [lock for lock in recorded_locks() if lock not in done]
    print(f"{len(todo)} locks to synthesize, {jobs} parallel", flush=True)
    is_new = not os.path.exists(csv_path)
    with open(csv_path, "a", newline="") as f, ProcessPoolExecutor(jobs) as pool:
        writer = csv.DictWriter(f, fieldnames=FIELDS)
        if is_new:
            writer.writeheader()
        for future in as_completed([pool.submit(measure, *lock) for lock in todo]):
            r = future.result()
            writer.writerow(r)
            f.flush()
            print(f"{r['circuit']:9} {r['strategy']:12} n={r['n_req']:<3} seed={r['seed']} "
                  f"cells {r['cells_before']} -> {r['cells_after']} ({r['area_pct']:+.1f} %) "
                  f"depth {r['depth_before']} -> {r['depth_after']}", flush=True)


def load(csv_path=CSV) -> list[dict]:
    with open(csv_path) as f:
        return list(csv.DictReader(f))


def median_of(rows: list, field: str) -> float:
    return statistics.median(float(r[field]) for r in rows)


def print_summary(csv_path=CSV):
    rows = load(csv_path)
    lines = [
        "# Area and depth cost of each placement (measured by synthesis)",
        "",
        f"Source: `{csv_path}` ({len(rows)} locks). *area* = extra cells after synthesis, as % "
        "of the unlocked circuit synthesized the same way; random = median over seeds. "
        "*depth* = longest path in gates, unlocked → worst lock of that strategy.",
        "",
        "| circuit | cells | LUTs | " + " | ".join(f"area: {s}" for s in STRATEGIES)
        + " | " + " | ".join(f"depth: {s}" for s in STRATEGIES) + " |",
        "|---|---|---|" + "---|" * (2 * len(STRATEGIES)),
    ]
    for name in dict.fromkeys(r["circuit"] for r in rows):
        rows_c = [r for r in rows if r["circuit"] == name]
        for n in sorted({int(r["n_req"]) for r in rows_c}):
            runs = {s: [r for r in rows_c if r["strategy"] == s and int(r["n_req"]) == n]
                    for s in STRATEGIES}
            area = [f"{median_of(runs[s], 'area_pct'):+.1f} %" if runs[s] else "–"
                    for s in STRATEGIES]
            depth = [f"{runs[s][0]['depth_before']} → {max(int(r['depth_after']) for r in runs[s])}"
                     if runs[s] else "–" for s in STRATEGIES]
            lines.append(f"| {name} | {rows_c[0]['cells_before']} | {n} | "
                         + " | ".join(area) + " | " + " | ".join(depth) + " |")
    print("\n".join(lines))


def main():
    run()
    print_summary()


if __name__ == "__main__":
    main()
