"""Netlist measurements that LUT placement is based on, and a per-block summary table.

  output cones   for each output bit, the gates it depends on   (rule 1: few outputs)
  output reach   for each gate, how many output bits it feeds     (rule 1)
  p1             probability that a gate's output is 1             (rule 2: skewed signals)

Run: python -m lutlock.locking.metrics   (or `make block-metrics`; settings below)
"""

from __future__ import annotations

import csv
import os
from collections import Counter

import numpy as np

from ..circuit.netlist import Netlist, count_ones, eval_gate, random_input_words
from ..circuit.traces import load_vectors, trace_files

# ---- settings ----
BLOCKS = ["decoder", "ctrl_id", "ctrl_com"]  # reads <SYNTH_DIR>/<block>.json
SYNTH_DIR = "synth"
CSV = "results/block_metrics.csv"  # None = don't write


def output_cones(nl: Netlist) -> list[set]:
    """For each output bit, the names of the gates in its fan-in."""
    cone = {}  # signal -> names of the gates it depends on
    for g in nl.gates:
        names = {g.name}
        for s in g.ins:
            names |= cone.get(s, frozenset())
        cone[g.out] = frozenset(names)
    return [set(cone.get(b, ())) for b in nl.output_bits]


def output_reach(nl: Netlist, cones: list[set] | None = None) -> dict:
    """For each gate, how many output bits it feeds."""
    reach = Counter()
    for cone in cones if cones is not None else output_cones(nl):
        reach.update(cone)
    return {g.name: reach.get(g.name, 0) for g in nl.gates}


def gate_p1(nl: Netlist, words: np.ndarray, n: int) -> dict:
    """For each gate, the fraction of the first n vectors in `words` where its output is 1."""
    n_words = words.shape[1]
    mask = np.zeros(n_words, np.uint64)
    mask[: n // 64] = np.uint64(0xFFFFFFFFFFFFFFFF)
    if n % 64:
        mask[n // 64] = np.uint64((1 << (n % 64)) - 1)
    value = nl.simulate(words, return_all=True)
    return {g.name: count_ones(value[g.out] & mask) / max(n, 1) for g in nl.gates}


def uniform_p1(nl: Netlist, n_vectors: int = 1 << 16, seed: int = 0) -> dict:
    """p1 of every gate under uniformly random inputs."""
    return gate_p1(nl, random_input_words(nl.n_inputs, n_vectors, seed), n_vectors)


def workload_p1(
    nl: Netlist, trace_dir: str, block: str | None = None
) -> tuple[dict, int]:
    """p1 of every gate over all traced cycles of `block`. Returns (p1, number of cycles)."""
    paths = trace_files(trace_dir, block or nl.top)
    if not paths:
        raise FileNotFoundError(
            f"no {block or nl.top} traces in {trace_dir} (run make traces)"
        )
    words, n, _ = load_vectors(nl, paths)
    return gate_p1(nl, words, n), n


def is_candidate(gate) -> bool:
    """Every gate except inverters and buffers can become a LUT (MUX -> LUT3, others -> LUT2)."""
    return gate.type not in ("$_NOT_", "$_BUF_")


# ---- summary table ----

COLUMNS = [
    "block",
    "cells",
    "candidates",
    "lut3_candidates",
    "pi_bits",
    "po_bits",
    "const_po_bits",
    "depth",
    "cone_min",
    "cone_median",
    "cone_max",
    "po_reach_1",
    "skewed_p1_0.4",
]


def block_summary(path: str) -> dict:
    nl = Netlist.from_yosys_json(path)
    cones = output_cones(nl)
    reach = output_reach(nl, cones)
    p1 = uniform_p1(nl)
    candidates = [g for g in nl.gates if is_candidate(g)]
    cone_sizes = sorted(len(c) for c in cones)
    return {
        "block": nl.top,
        "cells": len(nl.gates),
        "candidates": len(candidates),
        "lut3_candidates": sum(g.type == "$_MUX_" for g in candidates),
        "pi_bits": nl.n_inputs,
        "po_bits": nl.n_outputs,
        "const_po_bits": sum(not isinstance(s, int) for s in nl.output_bits),
        "depth": nl.depth(),
        "cone_min": cone_sizes[0] if cone_sizes else 0,
        "cone_median": cone_sizes[len(cone_sizes) // 2] if cone_sizes else 0,
        "cone_max": cone_sizes[-1] if cone_sizes else 0,
        "po_reach_1": sum(reach[g.name] == 1 for g in candidates),
        "skewed_p1_0.4": sum(
            abs(p1[g.name] - 0.5) >= 0.4 for g in candidates
        ),  # p1 <= 0.1 or >= 0.9
        "types": dict(sorted(Counter(g.type.strip("$_") for g in nl.gates).items())),
    }


def main():
    rows = [block_summary(os.path.join(SYNTH_DIR, f"{b}.json")) for b in BLOCKS]
    gate_types = sorted({t for r in rows for t in r["types"]})
    header = COLUMNS + gate_types
    table = [
        [r[c] for c in COLUMNS] + [r["types"].get(t, 0) for t in gate_types]
        for r in rows
    ]
    for line in [header] + table:
        print("  ".join(str(x) for x in line))
    if CSV:
        with open(CSV, "w", newline="") as f:
            csv.writer(f).writerows([header] + table)


if __name__ == "__main__":
    main()
