"""Tests for the netlist model (run: make pytest).

These pin down facts later phases rely on:
  - Yosys gate semantics and the LUT config bit order cfg[{c,b,a}] (a = first pin)
  - the decoder netlist reproduces the baseline truth table exactly
  - the Python model agrees with Yosys (cell count, depth) and with Verilator (values)
"""
import os
import re
import shutil

import pytest

from lutlock.netlist import GATE_INPUTS, Netlist, truth_table
from lutlock.metrics import po_cones, po_reach

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
SYNTH = os.path.join(ROOT, "synth")
BLOCKS = ["decoder", "ctrl_id", "ctrl_com"]


def need(block):
    p = os.path.join(SYNTH, f"{block}.json")
    if not os.path.exists(p):
        pytest.skip(f"{p} missing (run make synth/{block}.vg)")
    return p


# ---------- gate semantics / LUT bit order ----------
@pytest.mark.parametrize("gtype,tt", [
    ("$_AND_", 0b1000), ("$_NAND_", 0b0111), ("$_OR_", 0b1110), ("$_NOR_", 0b0001),
    ("$_XOR_", 0b0110), ("$_XNOR_", 0b1001),
    ("$_ANDNOT_", 0b0010),   # A & ~B : only a=1,b=0 -> index {b,a}=01
    ("$_ORNOT_", 0b1011),    # A | ~B : 0 only for a=0,b=1 -> index 10
    ("$_MUX_", 0xCA),        # S ? B : A, index {s,b,a}: bits 1,3 (s=0,a=1) and 6,7 (s=1,b=1)
    ("$_NOT_", 0b01), ("$_BUF_", 0b10),
])
def test_truth_table_bit_order(gtype, tt):
    assert truth_table(gtype) == tt


# ---------- decoder reproduces the baseline truth table ----------
def ref_ctrl(op):
    """Baseline per-opcode lists (same as test/decoder_tb.sv), packed like CTRL:
    {reads_regA, reads_regB, writes_reg, dest_is_regB, is_load, is_store, is_beq,
     is_jalr, is_halt, is_illegal, alu_op[1:0]} MSB first."""
    regB_is_dest = op in (2, 5, 8)
    reads_2 = op in (0, 1, 3, 4, 9)
    dest_is_dest = reads_2 and op not in (3, 4)
    alu = {0: 0, 1: 1, 9: 2}.get(op, 3)
    bits = [reads_2 or regB_is_dest, reads_2, dest_is_dest or regB_is_dest, regB_is_dest,
            op == 2, op == 3, op == 4, op == 5, op == 6, op > 9]
    v = 0
    for b in bits:
        v = (v << 1) | int(b)
    return (v << 2) | alu


def test_decoder_netlist_exhaustive():
    nl = Netlist.from_yosys_json(need("decoder"))
    assert (nl.n_pi, nl.n_po) == (4, 12)
    assert nl.eval_ints(list(range(16))) == [ref_ctrl(op) for op in range(16)]


# ---------- agreement with Yosys' own report ----------
@pytest.mark.parametrize("block", BLOCKS)
def test_counts_and_depth_match_yosys(block):
    nl = Netlist.from_yosys_json(need(block))
    rep = open(os.path.join(SYNTH, f"{block}.rep")).read()
    cells = int(re.search(r"^\s*(\d+) cells$", rep, re.M).group(1))
    depth = int(re.search(r"Longest topological path in \S+ \(length=(\d+)\)", rep).group(1))
    assert len(nl.gates) == cells
    assert nl.depth() == depth
    assert all(g.type in GATE_INPUTS for g in nl.gates)


@pytest.mark.parametrize("block", BLOCKS)
def test_cones_and_reach_consistent(block):
    nl = Netlist.from_yosys_json(need(block))
    cones = po_cones(nl)
    reach = po_reach(nl, cones)
    used = set().union(*cones) if cones else set()
    # every gate feeds some PO (synthesis removed dead logic) and reach counts cones
    assert used == {g.name for g in nl.gates}
    assert all(reach[g] == sum(g in c for c in cones) for g in reach)


# ---------- agreement with Verilator on the .vg ----------
@pytest.mark.skipif(shutil.which("verilator") is None, reason="verilator not on PATH")
@pytest.mark.parametrize("block", BLOCKS)
def test_python_sim_matches_verilator(block):
    from lutlock.vcheck import vcheck
    bad = vcheck(need(block), os.path.join(SYNTH, f"{block}.vg"), n=2048)
    assert bad == 0


# ---------- structural errors are caught ----------
def _mini(cells, ports):
    return {"modules": {"m": {"attributes": {"top": "1"}, "ports": ports, "cells": cells}}}


def _write(tmp_path, d):
    import json
    p = tmp_path / "m.json"
    p.write_text(json.dumps(d))
    return str(p)


def test_loop_detected(tmp_path):
    cells = {
        "g1": {"type": "$_AND_", "connections": {"A": [2], "B": [4], "Y": [3]}},
        "g2": {"type": "$_NOT_", "connections": {"A": [3], "Y": [4]}},
    }
    ports = {"a": {"direction": "input", "bits": [2]}, "y": {"direction": "output", "bits": [3]}}
    with pytest.raises(ValueError, match="loop"):
        Netlist.from_yosys_json(_write(tmp_path, _mini(cells, ports)))


def test_constants_and_flops_rejected_or_handled(tmp_path):
    cells = {"g1": {"type": "$_OR_", "connections": {"A": [2], "B": ["1"], "Y": [3]}}}
    ports = {"a": {"direction": "input", "bits": [2]},
             "y": {"direction": "output", "bits": [3, "0"]}}
    nl = Netlist.from_yosys_json(_write(tmp_path, _mini(cells, ports)))
    assert nl.eval_ints([0, 1]) == [0b01, 0b01]
    cells["ff"] = {"type": "$_DFF_P_", "connections": {"C": [2], "D": [3], "Q": [5]}}
    with pytest.raises(ValueError, match="unsupported cell"):
        Netlist.from_yosys_json(_write(tmp_path, _mini(cells, ports)))
