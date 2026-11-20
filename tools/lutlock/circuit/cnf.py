"""CNF encoding of netlists (LUTs included) and SAT equivalence checks, using PySAT.

Variables are positive ints; a negative int is the negated variable (DIMACS style).
"""

from __future__ import annotations

from .netlist import LUT_SIZE, Netlist


class VarPool:
    """Hands out fresh SAT variables 1, 2, 3, ..."""

    def __init__(self):
        self.count = 0

    def new(self) -> int:
        self.count += 1
        return self.count


def add_gate_clauses(clauses: list, gate_type: str, ins: list, y: int):
    """Clauses that force y == gate(ins)."""
    if gate_type in LUT_SIZE:
        n = LUT_SIZE[gate_type]
        data, cfg = ins[:n], ins[n:]
        for index in range(1 << n):
            # If the data inputs select row `index`, then y == cfg[index].
            not_selected = [-d if (index >> k) & 1 else d for k, d in enumerate(data)]
            clauses.append(not_selected + [-cfg[index], y])
            clauses.append(not_selected + [cfg[index], -y])
        return
    if gate_type == "$_BUF_":
        a = ins[0]
        clauses += [[-a, y], [a, -y]]
        return
    if gate_type == "$_NOT_":
        a = ins[0]
        clauses += [[a, y], [-a, -y]]
        return
    if gate_type == "$_MUX_":
        a, b, s = ins
        clauses += [[s, -a, y], [s, a, -y], [-s, -b, y], [-s, b, -y]]
        return
    a, b = ins
    if gate_type == "$_ANDNOT_":
        gate_type, b = "$_AND_", -b
    elif gate_type == "$_ORNOT_":
        gate_type, b = "$_OR_", -b
    if gate_type in ("$_AND_", "$_NAND_"):
        z = y if gate_type == "$_AND_" else -y
        clauses += [[-z, a], [-z, b], [z, -a, -b]]
    elif gate_type in ("$_OR_", "$_NOR_"):
        z = y if gate_type == "$_OR_" else -y
        clauses += [[z, -a], [z, -b], [-z, a, b]]
    elif gate_type in ("$_XOR_", "$_XNOR_"):
        z = y if gate_type == "$_XOR_" else -y
        clauses += [[-z, a, b], [-z, -a, -b], [z, -a, b], [z, a, -b]]
    else:
        raise ValueError(f"no CNF for {gate_type}")


def add_xor_clauses(clauses: list, a: int, b: int, d: int):
    """Clauses that force d == a XOR b."""
    clauses += [[-d, a, b], [-d, -a, -b], [d, -a, b], [d, a, -b]]


def encode(
    nl: Netlist, pool: VarPool, clauses: list, input_vars: dict | None = None
) -> dict:
    """Add the clauses of `nl`. Returns signal -> variable for every signal.

    input_vars (input bit -> variable) lets two encoded netlists share inputs;
    inputs not in it get fresh variables.
    """
    var = {}
    true = pool.new()
    clauses.append([true])
    var["1"], var["0"] = true, -true
    for b in nl.input_bits:
        var[b] = (input_vars or {}).get(b) or pool.new()
    for g in nl.gates:
        y = pool.new()
        var[g.out] = y
        add_gate_clauses(clauses, g.type, [var[s] for s in g.ins], y)
    return var


def equivalent(
    nl_a: Netlist, nl_b: Netlist, fixed_inputs: dict | None = None
) -> tuple[bool, dict | None]:
    """Do nl_a and nl_b compute the same outputs for every input?

    Inputs and outputs are matched by (port name, bit). An input only one netlist has
    (such as the locked netlist's `key`) is free unless fixed_inputs {(port, bit): 0/1} sets it.
    Returns (True, None), or (False, a counterexample {(port, bit): 0/1}).
    """
    from pysat.solvers import Cadical153

    pool, clauses = VarPool(), []
    names_a = dict(zip(_input_names(nl_a), nl_a.input_bits))
    names_b = dict(zip(_input_names(nl_b), nl_b.input_bits))
    shared = {name: pool.new() for name in set(names_a) | set(names_b)}
    vars_a = encode(nl_a, pool, clauses, {names_a[n]: shared[n] for n in names_a})
    vars_b = encode(nl_b, pool, clauses, {names_b[n]: shared[n] for n in names_b})
    for name, value in (fixed_inputs or {}).items():
        clauses.append([shared[name] if value else -shared[name]])

    outputs_a = dict(zip(nl_a.output_names(), nl_a.output_bits))
    outputs_b = dict(zip(nl_b.output_names(), nl_b.output_bits))
    if set(outputs_a) != set(outputs_b):
        raise ValueError("netlists have different outputs")
    differences = []
    for name in sorted(outputs_a):
        d = pool.new()
        add_xor_clauses(clauses, vars_a[outputs_a[name]], vars_b[outputs_b[name]], d)
        differences.append(d)
    clauses.append(differences)  # some output differs

    with Cadical153(bootstrap_with=clauses) as solver:
        if not solver.solve():
            return True, None
        true_vars = {v for v in solver.get_model() if v > 0}
        return False, {name: int(v in true_vars) for name, v in shared.items()}


def _input_names(nl: Netlist) -> list:
    return [
        (p.name, i)
        for p in nl.ports
        if p.direction == "input"
        for i in range(len(p.bits))
    ]
