"""Tseitin CNF encoding of a Netlist (incl. LUT gates) and SAT miters (PySAT).

Used for:
  - Phase 3: proving locked(correct key) == original (miter UNSAT)
  - Phase 4: the SAT attack (two key copies, DIP loop) builds on the same encoder
"""
from __future__ import annotations

from itertools import count

from .netlist import LUT_TYPES, Netlist


class VarPool:
    def __init__(self):
        self._c = count(1)

    def new(self) -> int:
        return next(self._c)


def encode(nl: Netlist, pool: VarPool, clauses: list, pi_vars: dict | None = None) -> dict:
    """Add clauses for `nl` to `clauses`. pi_vars maps PI bit id -> var (shared inputs);
    missing PIs get fresh vars. Returns signal -> var for every signal (PIs, gates,
    constants "0"/"1")."""
    var = {}
    t = pool.new()
    clauses.append([t])
    var["1"], var["0"] = t, -t
    for b in nl.pi_bits:
        var[b] = (pi_vars or {}).get(b) or pool.new()
    for g in nl.gates:
        y = pool.new()
        var[g.out] = y
        i = [var[s] for s in g.ins]
        _gate_clauses(g.type, i, y, clauses)
    return var


def _gate_clauses(t: str, i: list, y: int, cl: list):
    n = LUT_TYPES.get(t)
    if n:
        data, cfg = i[:n], i[n:]
        for idx in range(1 << n):
            # minterm(idx) & cfg[idx] -> y ;  minterm(idx) & ~cfg[idx] -> ~y
            neg_m = [(-d if (idx >> k) & 1 else d) for k, d in enumerate(data)]
            cl.append(neg_m + [-cfg[idx], y])
            cl.append(neg_m + [cfg[idx], -y])
        return
    if t == "$_BUF_":
        a = i[0]; cl += [[-a, y], [a, -y]]; return
    if t == "$_NOT_":
        a = i[0]; cl += [[a, y], [-a, -y]]; return
    if t == "$_MUX_":
        a, b, s = i
        cl += [[s, -a, y], [s, a, -y], [-s, -b, y], [-s, b, -y]]
        return
    a, b = i
    if t == "$_ANDNOT_":
        b = -b; t = "$_AND_"
    elif t == "$_ORNOT_":
        b = -b; t = "$_OR_"
    if t in ("$_AND_", "$_NAND_"):
        z = y if t == "$_AND_" else -y
        cl += [[-z, a], [-z, b], [z, -a, -b]]
    elif t in ("$_OR_", "$_NOR_"):
        z = y if t == "$_OR_" else -y
        cl += [[z, -a], [z, -b], [-z, a, b]]
    elif t in ("$_XOR_", "$_XNOR_"):
        z = y if t == "$_XOR_" else -y
        cl += [[-z, a, b], [-z, -a, -b], [z, -a, b], [z, a, -b]]
    else:
        raise ValueError(f"no CNF for {t}")


def miter(nl_a: Netlist, nl_b: Netlist, fixed_b: dict | None = None):
    """CNF that is SAT iff nl_a and nl_b differ on some input.

    PIs are matched by (port name, bit); ports only in one netlist (e.g. the locked
    netlist's `key`) are free unless fixed by `fixed_b` = {(port, bit): 0/1}.
    POs are matched by (port name, bit) and must have the same set.
    Returns (clauses, pi_var map (port, bit) -> var, n_vars)."""
    pool, cl = VarPool(), []
    names_a = {nb: b for nb, b in zip(_pi_names(nl_a), nl_a.pi_bits)}
    names_b = {nb: b for nb, b in zip(_pi_names(nl_b), nl_b.pi_bits)}
    shared = {}
    for nb in set(names_a) | set(names_b):
        shared[nb] = pool.new()
    va = encode(nl_a, pool, cl, {names_a[nb]: shared[nb] for nb in names_a})
    vb = encode(nl_b, pool, cl, {names_b[nb]: shared[nb] for nb in names_b})
    for nb, val in (fixed_b or {}).items():
        cl.append([shared[nb] if val else -shared[nb]])
    po_a = dict(zip(nl_a.po_names(), nl_a.po_bits))
    po_b = dict(zip(nl_b.po_names(), nl_b.po_bits))
    if set(po_a) != set(po_b):
        raise ValueError("netlists have different outputs")
    diffs = []
    for name in sorted(po_a):
        x, y, d = va[po_a[name]], vb[po_b[name]], pool.new()
        cl += [[-d, x, y], [-d, -x, -y], [d, -x, y], [d, x, -y]]   # d = x xor y
        diffs.append(d)
    cl.append(diffs)
    return cl, shared, next(pool._c) - 1


def _pi_names(nl: Netlist):
    return [(p.name, i) for p in nl.ports if p.direction == "input" for i in range(len(p.bits))]


def equivalent(nl_a: Netlist, nl_b: Netlist, fixed_b: dict | None = None, ignore_ports=()) -> tuple[bool, dict | None]:
    """(True, None) if equivalent for all inputs; else (False, counterexample {(port,bit): v}).
    `ignore_ports`: input ports to tie to 0 in both (e.g. the unused placeholder key)."""
    from pysat.solvers import Cadical153
    fixed = dict(fixed_b or {})
    for nl in (nl_a, nl_b):
        for p in nl.ports:
            if p.direction == "input" and p.name in ignore_ports:
                for i in range(len(p.bits)):
                    fixed.setdefault((p.name, i), 0)
    cl, shared, _ = miter(nl_a, nl_b, fixed)
    with Cadical153(bootstrap_with=cl) as s:
        if not s.solve():
            return True, None
        model = set(v for v in s.get_model() if v > 0)
        return False, {nb: int(v in model) for nb, v in shared.items()}
