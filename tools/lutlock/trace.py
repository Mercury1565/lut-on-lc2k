"""Workload traces of the control blocks (written by `make traces`).

Each output_trace/<prog>.ctrl_{id,com}.trace has a header line
    # <input port names...> | <output port names...>
and one line per cycle with each port's value in hex, in the same order. The port
names are the block's RTL port names, which are also the Yosys netlist port names.

Uses:
  - signal probability p1 of every gate under real programs (LUT-Lock rule 2)
  - a strong check that the netlist model and the in-CPU block agree cycle by cycle
    (the traced outputs must equal the netlist evaluated on the traced inputs)
"""
from __future__ import annotations

import glob
import os

import numpy as np

from .netlist import Netlist, eval_gate


def read_trace(path: str):
    """-> (input names, output names, rows) where rows = [(in_values, out_values)] as ints."""
    with open(path) as f:
        header = f.readline()
        if not header.startswith("#"):
            raise ValueError(f"{path}: missing header")
        ins_s, _, outs_s = header[1:].partition("|")
        ins, outs = ins_s.split(), outs_s.split()
        rows = []
        for line in f:
            if not line.strip():
                continue
            a, _, b = line.partition("|")
            iv = [int(x, 16) for x in a.split()]
            ov = [int(x, 16) for x in b.split()]
            if len(iv) != len(ins) or len(ov) != len(outs):
                raise ValueError(f"{path}: malformed line {line!r}")
            rows.append((iv, ov))
    return ins, outs, rows


def trace_files(trace_dir: str, block: str) -> list[str]:
    return sorted(glob.glob(os.path.join(trace_dir, f"*.{block}.trace")))


def load_vectors(nl: Netlist, paths: list[str]):
    """Traced cycles as packed PI words for `nl` plus the traced PO values.

    PI bits of ports absent from the trace (e.g. the unused `key` input of the unlocked
    netlist) are 0. Returns (pi_words [n_pi, n_words], n_vectors, po_expected list of
    ints in nl PO order, or None for ports missing from the trace)."""
    pidx = nl.pi_index()
    out_names = nl.po_names()
    vecs, exp = [], []
    for path in paths:
        ins, outs, rows = read_trace(path)
        widths = {p.name: len(p.bits) for p in nl.ports}
        for name in ins + outs:
            if name not in widths:
                raise ValueError(f"{path}: port {name} not in netlist {nl.top}")
        for iv, ov in rows:
            v = 0
            for name, val in zip(ins, iv):
                for i in range(widths[name]):
                    if (val >> i) & 1:
                        v |= 1 << pidx[(name, i)]
            vecs.append(v)
            omap = dict(zip(outs, ov))
            e = 0
            for k, (name, i) in enumerate(out_names):
                if name in omap and (omap[name] >> i) & 1:
                    e |= 1 << k
            exp.append(e)
    n = len(vecs)
    nw = max(1, (n + 63) // 64)
    words = np.zeros((nl.n_pi, nw), np.uint64)
    for j, v in enumerate(vecs):
        w, b = j // 64, np.uint64(j % 64)
        k = 0
        while v:
            if v & 1:
                words[k, w] |= np.uint64(1) << b
            v >>= 1
            k += 1
    return words, n, exp


def gate_probabilities(nl: Netlist, words: np.ndarray, n: int) -> dict:
    """p1 of every gate output over the first n vectors of `words`."""
    nw = words.shape[1]
    mask = np.zeros(nw, np.uint64)
    for j in range(n):
        mask[j // 64] |= np.uint64(1) << np.uint64(j % 64)
    val = {"0": np.zeros(nw, np.uint64), "1": np.full(nw, np.uint64(2**64 - 1), np.uint64)}
    for k, b in enumerate(nl.pi_bits):
        val[b] = words[k]
    p1 = {}
    for g in nl.gates:
        v = eval_gate(g.type, [val[s] for s in g.ins])
        val[g.out] = v
        p1[g.name] = int(np.unpackbits((v & mask).view(np.uint8)).sum()) / max(n, 1)
    return p1


def workload_p1(nl: Netlist, trace_dir: str, block: str | None = None) -> tuple[dict, int]:
    """(p1 per gate from all traces of `block`, number of traced cycles)."""
    paths = trace_files(trace_dir, block or nl.top)
    if not paths:
        raise FileNotFoundError(f"no {block or nl.top} traces in {trace_dir} (run make traces)")
    words, n, _ = load_vectors(nl, paths)
    return gate_probabilities(nl, words, n), n


def check_against_trace(nl: Netlist, paths: list[str]) -> tuple[int, int]:
    """(mismatching cycles, cycles): netlist(traced inputs) vs traced outputs."""
    words, n, exp = load_vectors(nl, paths)
    po = nl.simulate(words)
    bad = 0
    for j in range(n):
        w, b = j // 64, np.uint64(j % 64)
        got = 0
        for k in range(nl.n_po):
            if (po[k, w] >> b) & np.uint64(1):
                got |= 1 << k
        if got != exp[j]:
            bad += 1
    return bad, n
