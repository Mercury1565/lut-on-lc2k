"""Tests for LUT bit order, the placement rules and locking. Run: make pytest.
The trace test needs `make traces`."""
import os
import random
import shutil

import pytest

from lutlock.circuit.cnf import equivalent
from lutlock.circuit.netlist import Gate, Netlist, Port, random_input_words, truth_table
from lutlock.circuit.traces import check_against_trace, trace_files
from lutlock.locking.lock_cpu import bench_matches, count_mismatches
from lutlock.locking.locked_netlist import LockedNetlist, LutInfo, lock_netlist, locked_verilog
from lutlock.locking.metrics import is_candidate, workload_p1
from lutlock.locking.placement import adjacent_luts, capacity, lut_drivers, lut_loads, place, timing

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
SYNTH = os.path.join(ROOT, "synth")
TRACES = os.path.join(ROOT, "output_trace")
LUT_VERILOG = os.path.join(ROOT, "verilog", "lut.sv")
HAVE_VERILATOR = shutil.which("verilator") is not None


def load(block):
    path = os.path.join(SYNTH, f"{block}.json")
    if not os.path.exists(path):
        pytest.skip(f"{path} missing (make synth/{block}.vg)")
    return Netlist.from_yosys_json(path)


def single_lut(n):
    """A netlist with one n-input LUT: inputs in[n-1:0] and key[2^n-1:0] (its config), output out."""
    data = list(range(2, 2 + n))
    cfg = list(range(2 + n, 2 + n + (1 << n)))
    ports = [Port("in", "input", data), Port("key", "input", cfg), Port("out", "output", [100])]
    return Netlist("lutw", ports, [Gate("l", f"$_LUT{n}_", data + cfg, 100)])


# ---- the LUT bit order is the same in Python, Verilog and .bench ----

@pytest.mark.parametrize("n", [2, 3])
def test_lut_bit_order_python(n):
    nl = single_lut(n)
    for cfg in ([0b0110, 0b1000, 0xCA] if n == 3 else [0b0110, 0b1000, 0b0010]):
        for row in range(1 << n):
            assert nl.eval_ints([row | (cfg << n)]) == [(cfg >> row) & 1]


@pytest.mark.skipif(not HAVE_VERILATOR, reason="verilator not on PATH")
@pytest.mark.parametrize("n", [2, 3])
def test_lut_bit_order_verilog(n, tmp_path):
    from lutlock.circuit.verilator_check import count_mismatches as verilator_mismatches
    wrapper = tmp_path / "lutw.sv"
    wrapper.write_text(f"module lutw(input [{n - 1}:0] in, input [{(1 << n) - 1}:0] key, output out);\n"
                       f"  lut #(.N({n})) u (.in(in), .cfg(key), .out(out));\nendmodule\n")
    assert verilator_mismatches(single_lut(n), [str(wrapper), LUT_VERILOG], n=512) == 0


@pytest.mark.parametrize("n", [2, 3])
def test_lut_bit_order_bench(n):
    lut = LutInfo("l", "$_MUX_" if n == 3 else "$_AND_", n, 0, 0)
    assert bench_matches(LockedNetlist(single_lut(n), [lut], 1 << n, 0), n=512)


@pytest.mark.parametrize("gate_type", ["$_AND_", "$_NAND_", "$_OR_", "$_NOR_", "$_XOR_", "$_XNOR_",
                                       "$_ANDNOT_", "$_ORNOT_", "$_MUX_"])
def test_lut_with_the_gate_truth_table_equals_the_gate(gate_type):
    n = 3 if gate_type == "$_MUX_" else 2
    data = list(range(2, 2 + n))
    gate = Netlist("g", [Port("in", "input", data), Port("out", "output", [50])], [Gate("x", gate_type, data, 50)])
    table = truth_table(gate_type)
    rows = list(range(1 << n))
    assert gate.eval_ints(rows) == single_lut(n).eval_ints([row | (table << n) for row in rows])


# ---- placement rules ----

@pytest.mark.parametrize("block", ["ctrl_id", "ctrl_com"])
@pytest.mark.parametrize("n", [1, 4, 8, 100])
def test_lutlock_placement_follows_the_rules(block, n):
    nl = load(block)
    placement = place(nl, n, "lutlock")
    chosen = set(placement.chosen)
    gate = {g.name: g for g in nl.gates}
    assert len(placement.chosen) == len(chosen) <= n
    assert all(is_candidate(gate[name]) for name in chosen)
    assert adjacent_luts(nl, chosen) == 0                                       # rule 3
    assert placement.depth_after <= placement.depth_budget == nl.depth()       # rule 4
    assert timing(nl, chosen)[2] == placement.depth_after


@pytest.mark.parametrize("block", ["ctrl_id", "ctrl_com"])
@pytest.mark.parametrize("n", [4, 8, 100])
def test_no_lut_next_to_a_lut_even_through_inverters(block, n):
    nl = load(block)
    chosen = set(place(nl, n, "lutlock").chosen)
    fanout = nl.fanout()
    gate = {g.name: g for g in nl.gates}
    for name in chosen:
        assert not lut_drivers(nl, gate[name]) & chosen
        assert not lut_loads(gate[name], fanout) & chosen


@pytest.mark.parametrize("block", ["ctrl_id", "ctrl_com"])
def test_capacity_is_the_most_lutlock_can_place(block):
    nl = load(block)
    cap = capacity(nl)
    assert len(place(nl, cap + 5, "lutlock").chosen) == cap > 0


def test_random_placement_depends_only_on_the_seed():
    nl = load("ctrl_id")
    a, b = place(nl, 10, "random", seed=3), place(nl, 10, "random", seed=3)
    assert a.chosen == b.chosen and len(a.chosen) == 10


# ---- locking ----

@pytest.mark.parametrize("block,n", [("ctrl_id", 8), ("ctrl_com", 4), ("decoder", 3)])
def test_correct_key_works_and_wrong_keys_dont(block, n):
    nl = load(block)
    lk = lock_netlist(nl, place(nl, n, "lutlock").chosen)
    gate = {g.name: g for g in nl.gates}

    # Each LUT's correct configuration is the replaced gate's truth table.
    for lut in lk.luts:
        assert lut.cfg == truth_table(gate[lut.gate].type)
        assert (lk.key >> lut.lo) & ((1 << (1 << lut.n)) - 1) == lut.cfg

    assert count_mismatches(nl, lk, random_input_words(nl.n_inputs, 4096, 5), lk.key) == 0
    assert equivalent(nl, lk.netlist, lk.key_inputs())[0]
    assert not equivalent(nl, lk.netlist, lk.key_inputs(0))[0]

    rng = random.Random(11)
    wrong_keys = [k for k in (rng.getrandbits(lk.key_bits) for _ in range(5)) if k != lk.key]
    assert all(not equivalent(nl, lk.netlist, lk.key_inputs(k))[0] for k in wrong_keys)
    assert bench_matches(lk, n=1024)


def test_some_one_bit_wrong_keys_are_caught():
    """A key one bit off can still be equivalent (a don't-care row), but not always."""
    nl = load("ctrl_id")
    lk = lock_netlist(nl, place(nl, 8, "lutlock").chosen)
    results = set()
    for lut in lk.luts:
        for bit in range(1 << lut.n):
            results.add(equivalent(nl, lk.netlist, lk.key_inputs(lk.key ^ (1 << (lut.lo + bit))))[0])
    assert False in results


@pytest.mark.skipif(not HAVE_VERILATOR, reason="verilator not on PATH")
@pytest.mark.parametrize("block,n", [("ctrl_id", 8), ("ctrl_com", 4)])
def test_written_verilog_matches_the_model_for_any_key(block, n, tmp_path):
    from lutlock.circuit.verilator_check import count_mismatches as verilator_mismatches
    nl = load(block)
    lk = lock_netlist(nl, place(nl, n, "lutlock").chosen)
    verilog = tmp_path / f"{block}_locked.v"
    verilog.write_text(locked_verilog(lk, f"{block}_locked"))
    assert verilator_mismatches(lk.netlist, [str(verilog), LUT_VERILOG], module=f"{block}_locked", n=2048) == 0


@pytest.mark.parametrize("block,n", [("ctrl_id", 8), ("ctrl_com", 4)])
def test_written_verilog_does_not_leak_the_key(block, n):
    """The netlist sent to the foundry must not name the replaced gates or their types."""
    nl = load(block)
    lk = lock_netlist(nl, place(nl, n, "lutlock").chosen)
    verilog = locked_verilog(lk, f"{block}_locked")
    lut_lines = [line for line in verilog.splitlines() if line.strip().startswith("lut ")]
    for word in ("AND", "OR", "XOR", "MUX", "NAND", "NOR", "replaces", "$abc", "abc_"):
        assert all(word not in line for line in lut_lines), word
    assert f"{lk.key:x}" not in verilog or len(f"{lk.key:x}") < 4


# ---- workload traces ----

@pytest.mark.parametrize("block", ["ctrl_id", "ctrl_com"])
def test_netlist_reproduces_the_traced_cpu_outputs(block):
    nl = load(block)
    paths = trace_files(TRACES, block)
    if not paths:
        pytest.skip("no traces (make traces)")
    mismatches, cycles = check_against_trace(nl, paths)
    assert cycles > 1000 and mismatches == 0
    p1, _ = workload_p1(nl, TRACES, block)
    assert all(0.0 <= v <= 1.0 for v in p1.values())
