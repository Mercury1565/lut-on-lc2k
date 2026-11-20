"""Tests for the netlist probe (studies/trojan_probe.py), on c17. Run: make pytest."""
import os

import pytest

from lutlock.circuit.bench import read_bench
from lutlock.locking.locked_netlist import lock_netlist
from lutlock.studies.trojan_probe import Probe, hidden_outputs, targets, wires_inside

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))


def c17():
    path = os.path.join(ROOT, "benchmarks", "iscas85", "c17.bench")
    if not os.path.exists(path):
        pytest.skip(f"{path} missing")
    return read_bench(path, top="c17")


def outputs_fed_by(nl, gate):
    """Labels of the outputs that depend on `gate`."""
    fanout = nl.fanout()
    reached, todo = set(), [gate.out]
    while todo:
        signal = todo.pop()
        if signal not in reached:
            reached.add(signal)
            todo += [g.out for g in fanout.get(signal, [])]
    return {t.label for t in targets(nl) if t.signal in reached}


def test_every_output_is_found_in_the_unlocked_netlist():
    nl = c17()
    probe = Probe(nl)
    for t in targets(nl):
        assert wires_inside(probe.matches(t))


def test_a_lut_hides_only_outputs_it_feeds():
    nl = c17()
    some_hidden = False
    for gate in nl.gates:
        if gate.type in ("$_NOT_", "$_BUF_"):
            continue
        lk = lock_netlist(nl, [gate.name])
        hidden = set(hidden_outputs(nl, lk))
        assert hidden <= outputs_fed_by(nl, gate)
        some_hidden |= bool(hidden)

        # With the correct key fixed, every output is found again.
        probe = Probe(nl, lk.netlist)
        for t in targets(nl):
            assert wires_inside(probe.matches(t, lk.key))
    assert some_hidden


def test_support_has_no_key_bits_and_own_comparator_works():
    nl = c17()
    lk = lock_netlist(nl, [nl.gates[0].name])
    probe = Probe(nl, lk.netlist)
    for t in targets(nl):
        support = probe.support(t)
        assert support and all(port != "key" for port, _ in support)
        assert probe.own_comparator_works(t, support)
