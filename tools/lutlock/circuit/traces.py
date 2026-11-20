"""Workload traces of the control blocks, written by `make traces`.

Each file output_trace/<program>.<block>.trace starts with a header
    # <input port names> | <output port names>
followed by one line per clock cycle with each port's value in hex, in the same order.
"""

from __future__ import annotations

import glob
import os

import numpy as np

from .netlist import Netlist, pack_vectors, unpack_vectors


def trace_files(trace_dir: str, block: str) -> list[str]:
    return sorted(glob.glob(os.path.join(trace_dir, f"*.{block}.trace")))


def read_trace(path: str):
    """Returns (input port names, output port names, [(input values, output values)])."""
    with open(path) as f:
        header = f.readline()
        if not header.startswith("#"):
            raise ValueError(f"{path}: missing header")
        input_part, _, output_part = header[1:].partition("|")
        input_names, output_names = input_part.split(), output_part.split()
        rows = []
        for line in f:
            if not line.strip():
                continue
            input_part, _, output_part = line.partition("|")
            in_values = [int(x, 16) for x in input_part.split()]
            out_values = [int(x, 16) for x in output_part.split()]
            if len(in_values) != len(input_names) or len(out_values) != len(
                output_names
            ):
                raise ValueError(f"{path}: malformed line {line!r}")
            rows.append((in_values, out_values))
    return input_names, output_names, rows


def load_vectors(nl: Netlist, paths: list[str]):
    """All traced cycles as simulator input for `nl`.

    Returns (input words, number of cycles, expected outputs as ints in nl's output order).
    Inputs the trace doesn't have (like the unlocked block's unused `key`) are 0.
    """
    position = nl.input_index()
    width = {p.name: len(p.bits) for p in nl.ports}
    output_names = nl.output_names()
    vectors, expected = [], []
    for path in paths:
        input_names, trace_outputs, rows = read_trace(path)
        for port in input_names + trace_outputs:
            if port not in width:
                raise ValueError(f"{path}: port {port} not in netlist {nl.top}")
        for in_values, out_values in rows:
            vector = 0
            for port, value in zip(input_names, in_values):
                for i in range(width[port]):
                    if (value >> i) & 1:
                        vector |= 1 << position[(port, i)]
            vectors.append(vector)
            traced = dict(zip(trace_outputs, out_values))
            out = 0
            for k, (port, i) in enumerate(output_names):
                if port in traced and (traced[port] >> i) & 1:
                    out |= 1 << k
            expected.append(out)
    return pack_vectors(vectors, nl.n_inputs), len(vectors), expected


def check_against_trace(nl: Netlist, paths: list[str]) -> tuple[int, int]:
    """Simulate the traced inputs and compare with the traced outputs.
    Returns (number of mismatching cycles, number of cycles)."""
    words, n, expected = load_vectors(nl, paths)
    got = unpack_vectors(nl.simulate(words), n)
    return sum(a != b for a, b in zip(got, expected)), n
