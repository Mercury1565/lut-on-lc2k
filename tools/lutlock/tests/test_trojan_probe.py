"""Phase 5 tests: the netlist probe (lutlock.trojan_probe)."""
import os

import pytest

from lutlock.emit import lock_netlist, read_bench
from lutlock.trojan_probe import Probe, _hidden_outputs, _inside, _targets

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))


def c17():
    p = os.path.join(ROOT, "benchmarks", "iscas85", "c17.bench")
    if not os.path.exists(p):
        pytest.skip(f"{p} missing")
    return read_bench(p, top="c17")


def _po_cone(nl, gate):
    """Output labels whose cone contains `gate`."""
    fo = nl.fanout()
    seen, todo = set(), [gate.out]
    while todo:
        s = todo.pop()
        if s in seen:
            continue
        seen.add(s)
        todo += [g.out for g in fo.get(s, [])]
    return {lab for lab, lits in _targets(nl) if nl.port(lits[0][0]).bits[lits[0][1]] in seen}


def test_unlocked_every_output_is_located():
    nl = c17()
    pr = Probe(nl)
    for _, lits in _targets(nl):
        pr._cur = lits
        assert _inside(pr.matches(pr.target(lits)))


def test_locked_gate_hides_only_its_cone():
    nl = c17()
    hid_any = False
    for g in nl.gates:
        if g.type in ("$_NOT_", "$_BUF_"):
            continue
        lk = lock_netlist(nl, [g.name])
        hid = set(_hidden_outputs("c17", nl, lk))
        assert hid <= _po_cone(nl, g)          # outputs outside the LUT's cone stay locatable
        hid_any |= bool(hid)
        # with the key fixed to the correct one, every output is located again
        pr = Probe(nl, lk.netlist, lk.key_bits)
        for _, lits in _targets(nl):
            pr._cur = lits
            assert _inside(pr.matches(pr.target(lits), lk.key))
    assert hid_any


def test_support_and_comparator():
    nl = c17()
    lk = lock_netlist(nl, [nl.gates[0].name])
    pr = Probe(nl, lk.netlist, lk.key_bits)
    for _, lits in _targets(nl):
        pr._cur = lits
        t = pr.target(lits)
        sup = pr.support(t)
        assert sup and all(p != "key" for p, _ in sup)
        assert pr.comparator_ok(t, sup)
