"""Tests for the netlist model: gate semantics, LUT bit order, the decoder's truth table,
and agreement with Yosys and Verilator. Run: make pytest."""
import json
import os
import re
import shutil

import pytest

from lutlock.circuit.netlist import GATE_PINS, Netlist, truth_table
from lutlock.locking.metrics import output_cones, output_reach

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
SYNTH = os.path.join(ROOT, "synth")
BLOCKS = ["decoder", "ctrl_id", "ctrl_com"]


def synth_json(block):
    path = os.path.join(SYNTH, f"{block}.json")
    if not os.path.exists(path):
        pytest.skip(f"{path} missing (run make synth/{block}.vg)")
    return path


# Truth table bit i = output when pin k has the value of bit k of i (pins in A, B, S order).
@pytest.mark.parametrize("gate_type,table", [
    ("$_AND_", 0b1000), ("$_NAND_", 0b0111), ("$_OR_", 0b1110), ("$_NOR_", 0b0001),
    ("$_XOR_", 0b0110), ("$_XNOR_", 0b1001),
    ("$_ANDNOT_", 0b0010),   # A & ~B: 1 only for a=1, b=0, row 0b01
    ("$_ORNOT_", 0b1011),    # A | ~B: 0 only for a=0, b=1, row 0b10
    ("$_MUX_", 0xCA),        # S ? B : A
    ("$_NOT_", 0b01), ("$_BUF_", 0b10),
])
def test_truth_table_bit_order(gate_type, table):
    assert truth_table(gate_type) == table


def expected_ctrl(opcode):
    """The CTRL bits the decoder must produce (same lists as test/decoder_tb.sv)."""
    writes_regB = opcode in (2, 5, 8)
    reads_both = opcode in (0, 1, 3, 4, 9)
    writes_dest = reads_both and opcode not in (3, 4)
    alu_op = {0: 0, 1: 1, 9: 2}.get(opcode, 3)
    flags = [reads_both or writes_regB, reads_both, writes_dest or writes_regB, writes_regB,
             opcode == 2, opcode == 3, opcode == 4, opcode == 5, opcode == 6, opcode > 9]   # MSB first
    value = 0
    for flag in flags:
        value = (value << 1) | int(flag)
    return (value << 2) | alu_op


def test_decoder_netlist_matches_isa():
    nl = Netlist.from_yosys_json(synth_json("decoder"))
    assert (nl.n_inputs, nl.n_outputs) == (4, 12)
    assert nl.eval_ints(list(range(16))) == [expected_ctrl(op) for op in range(16)]


@pytest.mark.parametrize("block", BLOCKS)
def test_gate_count_and_depth_match_yosys(block):
    nl = Netlist.from_yosys_json(synth_json(block))
    report = open(os.path.join(SYNTH, f"{block}.rep")).read()
    cells = int(re.search(r"^\s*(\d+) cells$", report, re.M).group(1))
    depth = int(re.search(r"Longest topological path in \S+ \(length=(\d+)\)", report).group(1))
    assert len(nl.gates) == cells
    assert nl.depth() == depth
    assert all(g.type in GATE_PINS for g in nl.gates)


@pytest.mark.parametrize("block", BLOCKS)
def test_cones_and_reach(block):
    nl = Netlist.from_yosys_json(synth_json(block))
    cones = output_cones(nl)
    reach = output_reach(nl, cones)
    assert set().union(*cones) == {g.name for g in nl.gates}   # synthesis left no dead logic
    assert all(reach[g] == sum(g in cone for cone in cones) for g in reach)


@pytest.mark.skipif(shutil.which("verilator") is None, reason="verilator not on PATH")
@pytest.mark.parametrize("block", BLOCKS)
def test_python_simulator_matches_verilator(block):
    from lutlock.circuit.verilator_check import count_mismatches
    nl = Netlist.from_yosys_json(synth_json(block))
    assert count_mismatches(nl, [os.path.join(SYNTH, f"{block}.vg")], n=2048) == 0


def write_module(tmp_path, ports, cells):
    path = tmp_path / "m.json"
    path.write_text(json.dumps({"modules": {"m": {"attributes": {"top": "1"}, "ports": ports, "cells": cells}}}))
    return str(path)


def test_combinational_loop_is_rejected(tmp_path):
    ports = {"a": {"direction": "input", "bits": [2]}, "y": {"direction": "output", "bits": [3]}}
    cells = {"g1": {"type": "$_AND_", "connections": {"A": [2], "B": [4], "Y": [3]}},
             "g2": {"type": "$_NOT_", "connections": {"A": [3], "Y": [4]}}}
    with pytest.raises(ValueError, match="loop"):
        Netlist.from_yosys_json(write_module(tmp_path, ports, cells))


def test_constants_work_and_flip_flops_are_rejected(tmp_path):
    ports = {"a": {"direction": "input", "bits": [2]}, "y": {"direction": "output", "bits": [3, "0"]}}
    cells = {"g1": {"type": "$_OR_", "connections": {"A": [2], "B": ["1"], "Y": [3]}}}
    nl = Netlist.from_yosys_json(write_module(tmp_path, ports, cells))
    assert nl.eval_ints([0, 1]) == [0b01, 0b01]

    cells["ff"] = {"type": "$_DFF_P_", "connections": {"C": [2], "D": [3], "Q": [5]}}
    with pytest.raises(ValueError, match="unsupported cell"):
        Netlist.from_yosys_json(write_module(tmp_path, ports, cells))


def test_scan_cut_turns_each_flip_flop_into_an_input_and_an_output(tmp_path):
    # y = a XOR q, and the flop's next state d = NOT y.
    ports = {"a": {"direction": "input", "bits": [2]}, "y": {"direction": "output", "bits": [3]}}
    cells = {
        "g1": {"type": "$_XOR_", "connections": {"A": [2], "B": [5], "Y": [3]}},
        "g2": {"type": "$_NOT_", "connections": {"A": [3], "Y": [4]}},
        "ff": {"type": "$_DFF_P_", "connections": {"C": [2], "D": [4], "Q": [5]}},
    }
    nl = Netlist.from_yosys_json(write_module(tmp_path, ports, cells), scan_cut=True)
    assert [p.name for p in nl.ports] == ["a", "y", "scan_q", "scan_d"]
    # input vector = {scan_q, a}, output vector = {scan_d, y}
    assert nl.eval_ints([0b00, 0b01, 0b10, 0b11]) == [0b10, 0b01, 0b01, 0b10]
