"""Tests for the SAT attack and its encoder. Run: make pytest."""
import os
import random

import pytest
from pysat.solvers import Cadical153

from lutlock.attack.sat_attack import (Encoder, attack_locked, load_circuit, lock_circuit, make_oracle,
                                       prime_clauses, sat_attack, verify_key)
from lutlock.circuit.bench import read_bench
from lutlock.circuit.cnf import VarPool, equivalent
from lutlock.locking.locked_netlist import lock_netlist
from lutlock.locking.placement import STRATEGIES, place

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))


def bench(name):
    path = os.path.join(ROOT, "benchmarks", "iscas85", f"{name}.bench")
    if not os.path.exists(path):
        pytest.skip(f"{path} missing")
    return read_bench(path, top=name)


def literal_is_true(value, true_vars):
    return value if isinstance(value, bool) else (abs(value) in true_vars) == (value > 0)


def test_iscas_gate_counts_match_the_published_ones():
    assert len(bench("c17").gates) == 6
    nl = bench("c6288")
    assert (nl.n_inputs, nl.n_outputs, len(nl.gates)) == (32, 32, 2416)


def test_prime_clauses_define_the_function():
    for m in (2, 3):
        for f in range(1 << (1 << m)):
            clauses = prime_clauses(m, f)
            for row in range(1 << m):
                forced = {out for cube, out in clauses if all(((row >> j) & 1) == bit for j, bit in cube)}
                assert forced == {(f >> row) & 1}, (m, f, row)


def test_encoder_with_constant_inputs_matches_simulation():
    nl = bench("c432")
    locked = lock_netlist(nl, place(nl, 12, "random", seed=4).chosen).netlist
    key_signals = locked.port("key").bits
    rng = random.Random(1)
    for _ in range(5):
        inputs = {b: bool(rng.getrandbits(1)) for b in locked.input_bits if b not in key_signals}
        pool, clauses = VarPool(), []
        key_vars = [pool.new() for _ in key_signals]
        out = Encoder(pool, clauses).circuit(locked, {**inputs, **dict(zip(key_signals, key_vars))})
        with Cadical153(bootstrap_with=clauses) as solver:
            for _ in range(5):
                key = rng.getrandbits(len(key_vars))
                assert solver.solve(assumptions=[v if (key >> i) & 1 else -v for i, v in enumerate(key_vars)])
                true_vars = {v for v in solver.get_model() if v > 0}
                vector = 0
                for k, b in enumerate(locked.input_bits):
                    bit = (key >> key_signals.index(b)) & 1 if b in key_signals else inputs[b]
                    vector |= int(bit) << k
                expected = locked.eval_ints([vector])[0]
                for j, b in enumerate(locked.output_bits):
                    assert bool(literal_is_true(out[b], true_vars)) == bool((expected >> j) & 1)


def test_encoder_with_free_inputs_matches_simulation():
    nl = bench("c432")
    locked = lock_netlist(nl, place(nl, 12, "random", seed=4).chosen).netlist
    pool, clauses = VarPool(), []
    input_vars = {b: pool.new() for b in locked.input_bits}
    out = Encoder(pool, clauses).circuit(locked, input_vars)
    rng = random.Random(2)
    with Cadical153(bootstrap_with=clauses) as solver:
        for _ in range(40):
            vector = rng.getrandbits(locked.n_inputs)
            assert solver.solve(assumptions=[input_vars[b] if (vector >> k) & 1 else -input_vars[b]
                                             for k, b in enumerate(locked.input_bits)])
            true_vars = {v for v in solver.get_model() if v > 0}
            expected = locked.eval_ints([vector])[0]
            for j, b in enumerate(locked.output_bits):
                assert bool(literal_is_true(out[b], true_vars)) == bool((expected >> j) & 1)


def test_recovered_key_is_correct_on_every_input():
    """c17 is small enough to check the recovered key by brute force."""
    nl = bench("c17")
    locked = lock_netlist(nl, place(nl, 2, "random", seed=1).chosen).netlist
    key, _, status, _, _ = sat_attack(locked, make_oracle(nl))
    assert status == "solved"
    key_signals = locked.port("key").bits
    data = [b for b in locked.input_bits if b not in key_signals]
    orig_position = nl.input_index()
    for x in range(1 << len(data)):
        v_orig = v_locked = 0
        for (port, i), k in locked.input_index().items():
            bit = (key >> i) & 1 if port == "key" else (x >> data.index(locked.input_bits[k])) & 1
            v_locked |= bit << k
            if port != "key":
                v_orig |= bit << orig_position[(port, i)]
        assert nl.eval_ints([v_orig]) == locked.eval_ints([v_locked])


@pytest.mark.parametrize("circuit,n", [("c432", 16), ("c880", 16)])
@pytest.mark.parametrize("strategy", list(STRATEGIES) + ["random"])
def test_attack_recovers_an_equivalent_key(circuit, n, strategy):
    nl, p1, _ = load_circuit(circuit, ROOT)
    lk, placement = lock_circuit(nl, p1, strategy, n, seed=2)
    assert placement.adjacent_luts == 0 or strategy == "random"
    result = attack_locked(nl, lk.netlist, lk.key)
    assert result.status == "solved" and result.key_equivalent and result.dips > 0


def test_dip_limit_stops_the_attack():
    nl, p1, _ = load_circuit("c432", ROOT)
    lk, _ = lock_circuit(nl, p1, "random", 16, seed=2)
    result = attack_locked(nl, lk.netlist, lk.key, max_dips=2)
    assert result.status == "dip_limit" and result.key is None and result.key_equivalent is None


@pytest.mark.parametrize("block", ["ctrl_id", "ctrl_com", "decoder"])
def test_attack_on_cpu_blocks(block):
    if not os.path.exists(os.path.join(ROOT, "synth", f"{block}.json")):
        pytest.skip("no synth json")
    nl, p1, _ = load_circuit(block, ROOT)
    lk, _ = lock_circuit(nl, p1, "lutlock", 6, seed=1)
    result = attack_locked(nl, lk.netlist, lk.key)
    assert result.status == "solved" and result.key_equivalent


@pytest.mark.parametrize("circuit", ["c432", "c880"])
def test_verify_key_agrees_with_a_plain_miter(circuit):
    nl = bench(circuit)
    lk = lock_netlist(nl, place(nl, 16, "random", seed=3).chosen)
    recovered = attack_locked(nl, lk.netlist).key
    rng = random.Random(5)
    keys = ([lk.key, recovered] + [lk.key ^ (1 << rng.randrange(lk.key_bits)) for _ in range(6)]
            + [rng.getrandbits(lk.key_bits) for _ in range(3)])
    outcomes = set()
    for key in keys:
        expected = equivalent(nl, lk.netlist, lk.key_inputs(key))[0]
        assert verify_key(nl, lk.netlist, key) == expected, hex(key)
        outcomes.add(expected)
    assert outcomes == {True, False}
