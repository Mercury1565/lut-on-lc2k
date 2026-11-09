"""Phase 3 tests: LUT bit order end to end, placement rules, locking correctness.

Run: make pytest (needs synth/*.json; trace tests also need `make traces`).
"""
import os
import random
import shutil
import tempfile

import pytest

from lutlock.cnf import equivalent
from lutlock.emit import lock_netlist, locked_verilog, read_bench, to_bench
from lutlock.lock import bench_roundtrip_ok, check_equal_sim
from lutlock.netlist import Gate, Netlist, Port, random_pi_words, truth_table
from lutlock.place import adjacent_pairs, capacity, is_candidate, lut_drivers, lut_loads, place, timing
from lutlock.trace import check_against_trace, trace_files, workload_p1

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
SYNTH = os.path.join(ROOT, "synth")
TRACES = os.path.join(ROOT, "output_trace")
HAVE_VERILATOR = shutil.which("verilator") is not None


def load(block):
    p = os.path.join(SYNTH, f"{block}.json")
    if not os.path.exists(p):
        pytest.skip(f"{p} missing (make synth/{block}.vg)")
    return Netlist.from_yosys_json(p)


def single_lut(n):
    """Netlist with one LUTn: ports in[n-1:0], cfg[2^n-1:0] (named key), out."""
    ins = list(range(2, 2 + n))
    cfg = list(range(2 + n, 2 + n + (1 << n)))
    out = 100
    ports = [Port("in", "input", ins), Port("key", "input", cfg), Port("out", "output", [out])]
    nl = Netlist("lutw", ports, [Gate("l", f"$_LUT{n}_", ins + cfg, out)])
    nl.pi_bits, nl.po_bits = ins + cfg, [out]
    nl._toposort()
    return nl


# ---------- LUT bit order: Python model == Verilog lut.sv == .bench ----------
@pytest.mark.parametrize("n", [2, 3])
def test_lut_bit_order_python(n):
    nl = single_lut(n)
    for cfg in [0b0110, 0b1000, 0xCA] if n == 3 else [0b0110, 0b1000, 0b0010]:
        for idx in range(1 << n):
            v = idx | (cfg << n)
            assert nl.eval_ints([v]) == [(cfg >> idx) & 1]


@pytest.mark.skipif(not HAVE_VERILATOR, reason="verilator not on PATH")
@pytest.mark.parametrize("n", [2, 3])
def test_lut_bit_order_verilog(n, tmp_path):
    from lutlock.vcheck import vcheck_netlist
    w = tmp_path / "lutw.sv"
    w.write_text(f"module lutw(input [{n-1}:0] in, input [{(1<<n)-1}:0] key, output out);\n"
                 f"  lut #(.N({n})) u (.in(in), .cfg(key), .out(out));\nendmodule\n")
    assert vcheck_netlist(single_lut(n), [str(w), os.path.join(ROOT, "verilog", "lut.sv")], n=512) == 0


@pytest.mark.parametrize("n", [2, 3])
def test_lut_bit_order_bench(n):
    from lutlock.emit import Locked, LutInfo
    nl = single_lut(n)
    # wrap as a Locked whose single LUT uses key[0..]
    lk = Locked(nl, [LutInfo("l", "$_MUX_" if n == 3 else "$_AND_", n, 0, 0)], 1 << n, 0)
    assert bench_roundtrip_ok(lk, n=512)


@pytest.mark.parametrize("gtype", ["$_AND_", "$_NAND_", "$_OR_", "$_NOR_", "$_XOR_", "$_XNOR_",
                                   "$_ANDNOT_", "$_ORNOT_", "$_MUX_"])
def test_lut_with_gate_truth_table_equals_gate(gtype):
    n = 3 if gtype == "$_MUX_" else 2
    ins = list(range(2, 2 + n))
    g = Netlist("g", [Port("in", "input", ins), Port("out", "output", [50])], [Gate("x", gtype, ins, 50)])
    g.pi_bits, g.po_bits = ins, [50]
    g._toposort()
    lut = single_lut(n)
    tt = truth_table(gtype)
    assert g.eval_ints(list(range(1 << n))) == lut.eval_ints([i | (tt << n) for i in range(1 << n)])


# ---------- placement rules ----------
@pytest.mark.parametrize("block", ["ctrl_id", "ctrl_com"])
@pytest.mark.parametrize("n", [1, 4, 8, 100])
def test_lutlock_placement_rules(block, n):
    nl = load(block)
    pl = place(nl, n, "lutlock")
    cs = set(pl.chosen)
    by = {g.name: g for g in nl.gates}
    assert len(pl.chosen) == len(cs) <= n
    assert all(is_candidate(by[c]) for c in cs)
    assert adjacent_pairs(nl, cs) == 0                    # rule 3
    assert pl.depth_after <= pl.budget == nl.depth()      # rule 4 (default budget)
    assert timing(nl, cs)[2] == pl.depth_after


@pytest.mark.parametrize("block", ["ctrl_id", "ctrl_com"])
def test_capacity_is_maximal_greedy(block):
    nl = load(block)
    cap = capacity(nl)
    assert len(place(nl, cap + 5, "lutlock").chosen) == cap > 0


def test_random_placement_is_seeded_and_unconstrained():
    nl = load("ctrl_id")
    a, b = place(nl, 10, "random", seed=3), place(nl, 10, "random", seed=3)
    assert a.chosen == b.chosen and len(a.chosen) == 10


# ---------- locking correctness ----------
@pytest.mark.parametrize("block,n", [("ctrl_id", 8), ("ctrl_com", 4), ("decoder", 3)])
def test_locked_correct_key_equivalent_wrong_keys_not(block, n):
    nl = load(block)
    lk = lock_netlist(nl, place(nl, n, "lutlock").chosen)
    # each LUT's correct configuration is the replaced gate's truth table
    by = {g.name: g for g in nl.gates}
    for l in lk.luts:
        assert l.cfg == truth_table(by[l.gate].type)
        assert (lk.key >> l.lo) & ((1 << (1 << l.n)) - 1) == l.cfg
    # simulation and SAT: correct key == original
    assert check_equal_sim(nl, lk, random_pi_words(nl.n_pi, 4096, 5), lk.key) == 0
    assert equivalent(nl, lk.netlist, lk.key_assignment())[0]
    # all-zero key and random keys are not equivalent (they could be by luck; these aren't)
    assert not equivalent(nl, lk.netlist, lk.key_assignment(0))[0]
    rng = random.Random(11)
    wrong = [k for k in (rng.getrandbits(lk.key_bits) for _ in range(5)) if k != lk.key]
    assert all(not equivalent(nl, lk.netlist, lk.key_assignment(k))[0] for k in wrong)
    assert bench_roundtrip_ok(lk, n=1024)


def test_single_lut_wrong_config_can_be_equivalent_or_not():
    """A wrong key differing in one LUT is sometimes still functionally equivalent
    (e.g. a don't-care input combination). Equivalence, not key equality, is the test."""
    nl = load("ctrl_id")
    lk = lock_netlist(nl, place(nl, 8, "lutlock").chosen)
    results = set()
    for l in lk.luts:
        for bit in range(1 << l.n):
            k = lk.key ^ (1 << (l.lo + bit))
            results.add(equivalent(nl, lk.netlist, lk.key_assignment(k))[0])
    assert False in results   # at least some single-bit errors are caught


@pytest.mark.skipif(not HAVE_VERILATOR, reason="verilator not on PATH")
@pytest.mark.parametrize("block,n", [("ctrl_id", 8), ("ctrl_com", 4)])
def test_emitted_locked_verilog_matches_model(block, n, tmp_path):
    from lutlock.vcheck import vcheck_netlist
    nl = load(block)
    lk = lock_netlist(nl, place(nl, n, "lutlock").chosen)
    v = tmp_path / f"{block}_locked.v"
    v.write_text(locked_verilog(lk, f"{block}_locked"))
    # random vectors over data inputs AND key: Verilog == Python model for any key
    assert vcheck_netlist(lk.netlist, [str(v), os.path.join(ROOT, "verilog", "lut.sv")],
                          module=f"{block}_locked", n=2048) == 0


# ---------- workload traces ----------
@pytest.mark.parametrize("block", ["ctrl_id", "ctrl_com"])
def test_netlist_reproduces_traced_cpu_outputs(block):
    nl = load(block)
    paths = trace_files(TRACES, block)
    if not paths:
        pytest.skip("no traces (make traces)")
    bad, n = check_against_trace(nl, paths)
    assert n > 1000 and bad == 0
    p1, _ = workload_p1(nl, TRACES, block)
    assert all(0.0 <= v <= 1.0 for v in p1.values())


# ---------- review fixes ----------
@pytest.mark.parametrize("block", ["ctrl_id", "ctrl_com"])
@pytest.mark.parametrize("n", [4, 8, 100])
def test_rule3_holds_through_inverters(block, n):
    nl = load(block)
    cs = set(place(nl, n, "lutlock").chosen)
    fo = nl.fanout()
    by = {g.name: g for g in nl.gates}
    for c in cs:
        assert not (lut_drivers(nl, by[c]) & cs) and not (lut_loads(nl, by[c], fo) & cs)


@pytest.mark.parametrize("block,n", [("ctrl_id", 8), ("ctrl_com", 4)])
def test_locked_verilog_does_not_leak_key(block, n):
    """The foundry netlist must not name the replaced gate types or Yosys cell names."""
    nl = load(block)
    lk = lock_netlist(nl, place(nl, n, "lutlock").chosen)
    v = locked_verilog(lk, f"{block}_locked")
    for word in ("AND", "OR", "XOR", "MUX", "NAND", "NOR", "replaces", "$abc", "abc_"):
        lut_lines = [ln for ln in v.splitlines() if ln.strip().startswith("lut ")]
        assert all(word not in ln for ln in lut_lines), word
    assert f"{lk.key:x}" not in v or len(f"{lk.key:x}") < 4
