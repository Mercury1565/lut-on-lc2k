"""The oracle-guided SAT attack (Subramanyan, Ray and Malik, HOST 2015) on a locked netlist.

The attacker has the locked netlist and a working chip (the oracle). The attack loop:
  1. Find an input X on which two keys K1 and K2, both still possible, give different
     outputs. Such an X is a distinguishing input pattern (DIP).
  2. Ask the oracle for the correct output Y = chip(X).
  3. Require locked(X, K1) == Y and locked(X, K2) == Y from now on.
  4. Repeat until no DIP is left. Every key still possible is then functionally correct.
The attack succeeds when the recovered key is proven equivalent to the original circuit,
which is not the same as being bit-equal to the lock's key.

Run one attack: python -m lutlock.attack.sat_attack   (settings below)
"""

from __future__ import annotations

import json
import os
import resource
import sys
import time
from dataclasses import asdict, dataclass
from itertools import product

from ..circuit.bench import read_bench
from ..circuit.cnf import VarPool, add_gate_clauses, add_xor_clauses
from ..circuit.netlist import LUT_SIZE, Netlist, truth_table
from ..locking.locked_netlist import lock_netlist
from ..locking.metrics import uniform_p1, workload_p1
from ..locking.placement import place

# ---- settings ----
CIRCUIT = "c432"  # an ISCAS-85 name (benchmarks/iscas85/<name>.bench) or a netlist synth/<name>.json
STRATEGY = "lutlock_wide"
N_LUTS = 16
SEED = 1
MAX_DIPS = None  # give up after this many DIPs; None = run to the end
ROOT = "."  # project root

TRACED_BLOCKS = ("ctrl_id", "ctrl_com")  # p1 from the workload traces (output_trace/)
SOLVER = "Cadical153"


@dataclass
class AttackResult:
    status: str  # "solved" or "dip_limit"
    dips: int
    time_s: float
    key: int | None  # the recovered key (bit i = key[i])
    key_equivalent: bool | None  # proven to make the circuit correct?
    key_bit_equal: bool | None  # identical to the lock's key?
    key_hamming: int | None  # bits that differ from the lock's key
    vars: int
    clauses: int


# ---- CNF encoding with constant folding ----
#
# During the attack most inputs are constants (a DIP fixes every data input), so most gates
# fold to constants and a LUT whose data inputs are known reduces to one key bit. The
# encoder below exploits that. A signal's value is either a Python bool (a constant) or a
# SAT literal (a non-zero int). Gates that compute the same function of the same literals
# share one variable, so the two key copies share all logic that doesn't depend on the key.

_prime_clause_cache = {}


def prime_clauses(m: int, f: int) -> list:
    """Clauses for y == f(x0..x{m-1}), where f is a truth table, built from the prime
    implicants of f and of NOT f. Unit propagation then derives everything it can.

    Returns [(cube, out)]: if x_j == bit for every (j, bit) in cube, then y == out.
    """
    if (m, f) in _prime_clause_cache:
        return _prime_clause_cache[(m, f)]

    def matches(cube, i):  # does input row i satisfy the cube?
        return all(bit is None or ((i >> j) & 1) == bit for j, bit in enumerate(cube))

    def fixed(cube):
        return {j for j, bit in enumerate(cube) if bit is not None}

    clauses = []
    for out in (1, 0):
        # Implicants: cubes (None = don't care) on which f is always `out`.
        implicants = [
            cube
            for cube in product((None, 0, 1), repeat=m)
            if all(((f >> i) & 1) == out for i in range(1 << m) if matches(cube, i))
        ]
        for cube in implicants:
            # Prime: no other implicant fixes a strict subset of its inputs and agrees with it.
            is_prime = not any(
                other != cube
                and fixed(other) < fixed(cube)
                and all(cube[j] == other[j] for j in fixed(other))
                for other in implicants
            )
            if is_prime:
                clauses.append(
                    ([(j, bit) for j, bit in enumerate(cube) if bit is not None], out)
                )
    _prime_clause_cache[(m, f)] = clauses
    return clauses


class Encoder:
    def __init__(self, pool: VarPool, clauses: list):
        self.pool = pool
        self.clauses = clauses
        self.true = pool.new()
        clauses.append([self.true])
        self._truth_tables = {}
        self._shared = {}  # (function, input literals) -> output literal

    def literal(self, value) -> int:
        """A SAT literal for a value that may be a constant."""
        if isinstance(value, bool):
            return self.true if value else -self.true
        return value

    def circuit(self, nl: Netlist, input_values: dict) -> dict:
        """Encode nl with the given input values (input bit -> bool or literal).
        Returns signal -> value for every signal."""
        value = {"0": False, "1": True, **input_values}
        for g in nl.gates:
            value[g.out] = self.gate(g.type, [value[s] for s in g.ins])
        return value

    def gate(self, gate_type: str, values: list):
        if gate_type not in LUT_SIZE:
            if gate_type not in self._truth_tables:
                self._truth_tables[gate_type] = truth_table(gate_type)
            return self.function(self._truth_tables[gate_type], values)
        n = LUT_SIZE[gate_type]
        data, cfg = values[:n], values[n:]
        if all(
            isinstance(v, bool) for v in data
        ):  # data known: the output is one cfg bit
            return cfg[sum(1 << k for k, v in enumerate(data) if v)]
        if all(isinstance(v, bool) for v in cfg):  # key known: a plain n-input function
            return self.function(sum(1 << k for k, v in enumerate(cfg) if v), data)
        return self.lut(gate_type, values)

    def function(self, table: int, values: list):
        """Output of the function with truth table `table` (bit k of the row index = values[k]).

        The function is first put in a canonical form (constants folded, inputs it doesn't
        depend on dropped, inputs sorted, output normalized so f(0..0) = 0), so that any two
        gates computing the same function of the same signals get the same variable.
        """
        base_row = sum(1 << k for k, v in enumerate(values) if v is True)
        free = [(k, v) for k, v in enumerate(values) if not isinstance(v, bool)]
        variables = sorted({abs(v) for _, v in free})

        # Truth table over the free variables (with their polarity folded in).
        f = 0
        for row in range(1 << len(variables)):
            assignment = {x: (row >> j) & 1 for j, x in enumerate(variables)}
            original_row = base_row
            for k, v in free:
                if assignment[abs(v)] ^ (v < 0):
                    original_row |= 1 << k
            f |= ((table >> original_row) & 1) << row

        # Drop variables f doesn't depend on.
        j = 0
        while j < len(variables):
            rows = range(1 << len(variables))
            low = [(f >> i) & 1 for i in rows if not (i >> j) & 1]
            high = [(f >> i) & 1 for i in rows if (i >> j) & 1]
            if low == high:
                f = sum(bit << i for i, bit in enumerate(low))
                del variables[j]
            else:
                j += 1

        m = len(variables)
        if m == 0:
            return bool(f & 1)
        negated = bool(f & 1)
        if negated:
            f ^= (1 << (1 << m)) - 1
        if m == 1:  # f is the variable itself
            return -variables[0] if negated else variables[0]
        key = (m, f, tuple(variables))
        y = self._shared.get(key)
        if y is None:
            y = self.pool.new()
            for cube, out in prime_clauses(m, f):
                self.clauses.append(
                    [-variables[j] if bit else variables[j] for j, bit in cube]
                    + [y if out else -y]
                )
            self._shared[key] = y
        return -y if negated else y

    def lut(self, gate_type: str, values: list) -> int:
        """A LUT with unknown key bits. Identical LUTs on identical inputs share one variable."""
        key = (gate_type, tuple(values))
        if key not in self._shared:
            y = self.pool.new()
            add_gate_clauses(
                self.clauses, gate_type, [self.literal(v) for v in values], y
            )
            self._shared[key] = y
        return self._shared[key]


# ---- the attack ----


def data_inputs(locked: Netlist) -> list:
    """(port, bit) of every input except the key."""
    return [
        (p.name, i)
        for p in locked.ports
        if p.direction == "input" and p.name != "key"
        for i in range(len(p.bits))
    ]


def make_oracle(orig: Netlist):
    """The working chip: {(port, bit): 0/1} inputs -> {(port, bit): 0/1} outputs.
    Inputs the original has but the attacker doesn't see (the unused 1-bit `key` of the
    unlocked CPU blocks) are 0."""
    position = orig.input_index()
    names = orig.output_names()

    def oracle(x: dict) -> dict:
        vector = sum(1 << k for name, k in position.items() if x.get(name, 0))
        out = orig.eval_ints([vector])[0]
        return {name: (out >> k) & 1 for k, name in enumerate(names)}

    return oracle


def sat_attack(locked: Netlist, oracle, max_dips: int | None = None, progress=None):
    """Run the attack. Returns (key or None, number of DIPs, status, #variables, #clauses)."""
    from pysat import solvers

    pool, clauses = VarPool(), []
    enc = Encoder(pool, clauses)
    inputs = data_inputs(locked)
    position = locked.input_index()
    key_signals = locked.port("key").bits
    X = {name: pool.new() for name in inputs}
    K1 = [pool.new() for _ in key_signals]
    K2 = [pool.new() for _ in key_signals]

    def input_values(x_values: dict, key_vars: list) -> dict:
        values = {locked.input_bits[position[name]]: x_values[name] for name in inputs}
        values.update({b: key_vars[i] for i, b in enumerate(key_signals)})
        return values

    # The miter: same X, keys K1 and K2, some output differs. `active` switches it on.
    out1 = enc.circuit(locked, input_values(X, K1))
    out2 = enc.circuit(locked, input_values(X, K2))
    active = pool.new()
    differences = []
    for b in locked.output_bits:
        a, c = enc.literal(out1[b]), enc.literal(out2[b])
        if a == c:
            continue
        d = pool.new()
        add_xor_clauses(clauses, a, c, d)
        differences.append(d)
    clauses.append([-active] + differences)

    solver = getattr(solvers, SOLVER)(bootstrap_with=clauses)
    n_clauses = len(clauses)
    clauses.clear()
    output_names = locked.output_names()
    dips, status = 0, "solved"
    start = time.time()
    try:
        while solver.solve(assumptions=[active]):
            if max_dips is not None and dips >= max_dips:
                status = "dip_limit"
                break
            true_vars = {v for v in solver.get_model() if v > 0}
            dip = {name: int(X[name] in true_vars) for name in inputs}
            correct = oracle(dip)
            dip_values = {name: bool(v) for name, v in dip.items()}
            # Both keys must reproduce the oracle on this DIP.
            for key_vars in (K1, K2):
                out = enc.circuit(locked, input_values(dip_values, key_vars))
                for name, b in zip(output_names, locked.output_bits):
                    value, want = out[b], correct[name]
                    if isinstance(value, bool):
                        if value != bool(
                            want
                        ):  # impossible: the correct key reproduces the oracle
                            raise RuntimeError(
                                f"constant output {name} contradicts the oracle"
                            )
                        continue
                    clauses.append([value if want else -value])
            for clause in clauses:
                solver.add_clause(clause)
            n_clauses += len(clauses)
            clauses.clear()
            dips += 1
            if progress:
                progress(dips, time.time() - start)
        if status != "solved":
            return None, dips, status, solver.nof_vars(), n_clauses
        # No DIP left: any key that fits all the oracle answers is correct.
        assert solver.solve(assumptions=[-active])
        true_vars = {v for v in solver.get_model() if v > 0}
        key = sum(1 << i for i, v in enumerate(K1) if v in true_vars)
        return key, dips, status, solver.nof_vars(), n_clauses
    finally:
        solver.delete()


def verify_key(orig: Netlist, locked: Netlist, key: int) -> bool:
    """Is locked(X, key) == orig(X) for every X?

    Uses the same encoder as the attack, with the key as constants, so each LUT that got
    its gate's function back merges with the original gate. This is much faster than a
    plain miter (cnf.equivalent) on a multiplier like c6288. Inputs the locked netlist
    doesn't have are 0, as in the oracle.
    """
    from pysat import solvers

    pool, clauses = VarPool(), []
    enc = Encoder(pool, clauses)
    position = locked.input_index()
    X = {name: pool.new() for name in data_inputs(locked)}
    locked_values = {locked.input_bits[position[name]]: v for name, v in X.items()}
    locked_values.update(
        {b: bool((key >> i) & 1) for i, b in enumerate(locked.port("key").bits)}
    )
    orig_values = {
        b: X.get(name, False) for name, b in zip(orig.input_index(), orig.input_bits)
    }
    locked_out = enc.circuit(locked, locked_values)
    orig_out = enc.circuit(orig, orig_values)
    locked_signal = dict(zip(locked.output_names(), locked.output_bits))
    differences = []
    for name, b in zip(orig.output_names(), orig.output_bits):
        a, c = orig_out[b], locked_out[locked_signal[name]]
        if type(a) is type(c) and a == c:
            continue
        if isinstance(a, bool) and isinstance(c, bool):
            return False
        d = pool.new()
        add_xor_clauses(clauses, enc.literal(a), enc.literal(c), d)
        differences.append(d)
    if not differences:
        return True
    clauses.append(differences)
    solver = getattr(solvers, SOLVER)(bootstrap_with=clauses)
    try:
        return not solver.solve()
    finally:
        solver.delete()


def attack_locked(
    orig: Netlist,
    locked: Netlist,
    true_key: int | None = None,
    max_dips: int | None = None,
    progress=None,
) -> AttackResult:
    start = time.time()
    key, dips, status, n_vars, n_clauses = sat_attack(
        locked, make_oracle(orig), max_dips, progress
    )
    seconds = time.time() - start
    equivalent = bit_equal = hamming = None
    if key is not None:
        equivalent = verify_key(orig, locked, key)
        if true_key is not None:
            bit_equal = key == true_key
            hamming = bin(key ^ true_key).count("1")
    return AttackResult(
        status,
        dips,
        round(seconds, 3),
        key,
        equivalent,
        bit_equal,
        hamming,
        n_vars,
        n_clauses,
    )


# ---- one complete experiment ----


def load_circuit(name: str, root: str = "."):
    """Returns (netlist, p1, description of where p1 came from).

    A Yosys netlist synth/<name>.json if there is one (flip-flops cut at the scan chain),
    otherwise the ISCAS-85 benchmark. ctrl_id and ctrl_com get p1 from the workload traces;
    everything else from uniform random inputs.
    """
    json_path = os.path.join(root, "synth", f"{name}.json")
    if os.path.exists(json_path):
        nl = Netlist.from_yosys_json(json_path, scan_cut=True)
        trace_dir = os.path.join(root, "output_trace")
        if name in TRACED_BLOCKS and os.path.isdir(trace_dir):
            p1, n_cycles = workload_p1(nl, trace_dir, name)
            return nl, p1, f"workload ({n_cycles} cycles)"
        return nl, uniform_p1(nl), "uniform"
    nl = read_bench(
        os.path.join(root, "benchmarks", "iscas85", f"{name}.bench"), top=name
    )
    return nl, uniform_p1(nl), "uniform"


def lock_circuit(nl: Netlist, p1: dict, strategy: str, n: int, seed: int):
    placement = place(nl, n, strategy, seed=seed, p1=p1)
    return lock_netlist(nl, placement.chosen), placement


def run_one(
    circuit, strategy, n, seed, max_dips=None, root=".", on_start=None, progress=None
) -> dict:
    """Lock `circuit` with n LUTs, attack it, and return one result row.
    on_start(row so far) is called once the lock is built; progress(dips, seconds) after each DIP.
    """
    nl, p1, p1_source = load_circuit(circuit, root)
    lk, placement = lock_circuit(nl, p1, strategy, n, seed)
    row = {
        "circuit": circuit,
        "gates": len(nl.gates),
        "pis": len(data_inputs(lk.netlist)),
        "pos": len(nl.output_bits),
        "strategy": strategy,
        "n_req": n,
        "n_placed": len(placement.chosen),
        "key_bits": lk.key_bits,
        "seed": seed,
        "p1_source": p1_source,
        "depth_before": placement.depth_before,
        "depth_after": placement.depth_after,
        "adj_pairs": placement.adjacent_luts,
    }
    if on_start:
        on_start(row)
    result = attack_locked(nl, lk.netlist, lk.key, max_dips, progress)
    peak = resource.getrusage(
        resource.RUSAGE_SELF
    ).ru_maxrss  # bytes on macOS, KB on Linux
    mem_mb = peak / (1 << 20) if sys.platform == "darwin" else peak / 1024
    row.update(asdict(result), mem_mb=round(mem_mb, 1))
    row["key"] = None if result.key is None else f"{result.key:x}"
    return row


def main():
    row = run_one(
        CIRCUIT,
        STRATEGY,
        N_LUTS,
        SEED,
        MAX_DIPS,
        ROOT,
        progress=lambda dips, t: print(
            f"dip {dips} {t:.2f}", file=sys.stderr, flush=True
        ),
    )
    print(json.dumps(row), flush=True)
    return 0 if row["status"] != "solved" or row["key_equivalent"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
