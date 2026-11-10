"""Oracle-guided SAT attack (Subramanyan, Ray, Malik, HOST 2015) on a locked netlist.

The attacker has the locked netlist (with free `key` inputs) and a working chip (oracle:
here, simulation of the original netlist). Loop:
  1. Miter: two copies of the locked circuit, same data input X, keys K1 / K2,
     outputs required to differ. SAT -> X is a distinguishing input pattern (DIP).
  2. Query the oracle on the DIP: Y = orig(X).
  3. Constrain both keys: locked(X, K1) == Y and locked(X, K2) == Y.
  4. Repeat until the miter is UNSAT: every key still allowed is functionally correct.
     Any model of the accumulated constraints is a correct key.
The recovered key is then checked with an independent SAT miter (cnf.equivalent):
success = functionally equivalent to the original, NOT bit-equal to the lock's key
(equivalent keys are expected, e.g. LUT entries for input patterns that never occur).

Each DIP copy is encoded with constant propagation: the data inputs are constants, so
most gates fold to constants and a LUT whose data inputs are known collapses to one key
literal. This keeps the formula small without changing what the attack can learn.

CLI (one attack; used as a subprocess by experiment.py so it can be killed on timeout):
  python -m lutlock.attack --circuit c432 --strategy lutlock --n 16 --seed 1
Prints one JSON line with the result; progress ("dip <i> <seconds>") goes to stderr.
"""
from __future__ import annotations

import argparse
import json
import resource
import sys
import time
from dataclasses import asdict, dataclass

from .cnf import VarPool, _gate_clauses
from .netlist import LUT_TYPES, Netlist, truth_table

SOLVER = "Cadical153"


@dataclass
class AttackResult:
    status: str          # "solved" | "dip_limit"
    dips: int
    time_s: float
    key: int | None      # recovered key (bit i = key[i])
    key_equivalent: bool | None
    key_bit_equal: bool | None
    key_hamming: int | None
    vars: int
    clauses: int


def _data_ports(locked: Netlist):
    return [(p.name, i) for p in locked.ports if p.direction == "input" and p.name != "key"
            for i in range(len(p.bits))]


def _key_bits(locked: Netlist) -> list:
    for p in locked.ports:
        if p.direction == "input" and p.name == "key":
            return p.bits
    raise ValueError("locked netlist has no `key` input port")


_PRIME = {}


def _prime_cnf(m: int, f: int) -> list:
    """Clauses for y <-> f(x0..x{m-1}) from the prime implicants of f and of ~f (the
    'complete' Tseitin encoding: unit propagation infers everything it can). Returned as
    [(cube, out)]: cube = [(j, bit)] means 'x_j == bit for all j -> y == out'."""
    key = (m, f)
    if key in _PRIME:
        return _PRIME[key]
    from itertools import product
    out = []
    for want in (1, 0):
        imps = []
        for c in product((None, 0, 1), repeat=m):   # every cube; keep the implicants
            if all(((f >> i) & 1) == want for i in range(1 << m)
                   if all(b is None or ((i >> j) & 1) == b for j, b in enumerate(c))):
                imps.append(c)
        for c in imps:   # keep primes: no implicant has a strict subset of its literals
            fixed = {j for j, b in enumerate(c) if b is not None}
            if not any(d != c and {j for j, b in enumerate(d) if b is not None} < fixed
                       and all(c[j] == d[j] for j, b in enumerate(d) if b is not None) for d in imps):
                out.append(([(j, b) for j, b in enumerate(c) if b is not None], want))
    _PRIME[key] = out
    return out


class _Encoder:
    """Tseitin with constant propagation. A signal value is either a Python bool
    (constant) or a non-zero int literal."""

    def __init__(self, pool: VarPool, clauses: list):
        self.pool, self.cl = pool, clauses
        self.true = pool.new()
        clauses.append([self.true])
        self._tt = {}
        self._hash = {}   # structural hashing: (type, input values) -> output value

    def tt(self, t):
        if t not in self._tt:
            self._tt[t] = truth_table(t)
        return self._tt[t]

    def gate(self, t: str, vals: list):
        n = LUT_TYPES.get(t)
        if n:
            data, cfg = vals[:n], vals[n:]
            if all(isinstance(v, bool) for v in data):
                return cfg[sum(1 << k for k, v in enumerate(data) if v)]
            if all(isinstance(v, bool) for v in cfg):   # known key: a plain n-input function
                return self.func(sum(1 << k for k, v in enumerate(cfg) if v), data)
            return self._tseitin(t, vals)
        return self.func(self.tt(t), vals)

    def func(self, tt: int, vals: list):
        """Output of the function with truth table `tt` (bit k of the index = vals[k]),
        in canonical form: constant inputs folded, unused inputs dropped, inputs as sorted
        positive variables, output polarity normalized so f(0..0) = 0. Two gates that compute
        the same function of the same signals then share one variable, whatever their cell
        type (e.g. a LUT with a known key and the gate it replaced; AND(a,~b) and ANDNOT(a,b))."""
        base = sum(1 << k for k, v in enumerate(vals) if v is True)
        free = [(k, v) for k, v in enumerate(vals) if not isinstance(v, bool)]
        uv = sorted({abs(v) for _, v in free})
        m = len(uv)
        f = 0
        for idx in range(1 << m):
            a = {x: (idx >> j) & 1 for j, x in enumerate(uv)}
            old = base
            for k, v in free:
                if a[abs(v)] ^ (v < 0):
                    old |= 1 << k
            f |= ((tt >> old) & 1) << idx
        j = 0
        while j < m:   # drop inputs f does not depend on
            lo = [(f >> i) & 1 for i in range(1 << m) if not (i >> j) & 1]
            hi = [(f >> i) & 1 for i in range(1 << m) if (i >> j) & 1]
            if lo == hi:
                f = sum(b << i for i, b in enumerate(lo))
                del uv[j]
                m -= 1
            else:
                j += 1
        if m == 0:
            return bool(f & 1)
        neg = bool(f & 1)
        if neg:
            f ^= (1 << (1 << m)) - 1
        if m == 1:   # f = x
            return -uv[0] if neg else uv[0]
        h = (m, f, tuple(uv))
        y = self._hash.get(h)
        if y is None:
            y = self.pool.new()
            for cube, out in _prime_cnf(m, f):
                self.cl.append([(-uv[j] if bit else uv[j]) for j, bit in cube] + [y if out else -y])
            self._hash[h] = y
        return -y if neg else y

    def _tseitin(self, t, vals):
        # LUT with unknown key bits. Identical LUTs on identical inputs share one variable.
        # Together with func(), this makes the two miter copies share all key-independent
        # logic (as attack tools such as `sld` do) and lets DIP copies reuse it too.
        h = (t, tuple(vals))
        y = self._hash.get(h)
        if y is not None:
            return y
        lits = [(self.true if v else -self.true) if isinstance(v, bool) else v for v in vals]
        y = self.pool.new()
        _gate_clauses(t, lits, y, self.cl)
        self._hash[h] = y
        return y

    def circuit(self, nl: Netlist, pi_vals: dict) -> dict:
        """pi_vals: PI bit id -> bool or literal. Returns signal -> value."""
        val = {"0": False, "1": True}
        val.update(pi_vals)
        for g in nl.gates:
            val[g.out] = self.gate(g.type, [val[s] for s in g.ins])
        return val


def oracle_fn(orig: Netlist):
    """X dict {(port, bit): 0/1} -> {(port, bit): 0/1} using the original netlist.
    Ports the original has but the locked one doesn't (the CPU blocks' unused 1-bit
    placeholder `key`) are 0."""
    idx = orig.pi_index()
    names = orig.po_names()

    def f(x: dict) -> dict:
        v = 0
        for nb, k in idx.items():
            if x.get(nb, 0):
                v |= 1 << k
        out = orig.eval_ints([v])[0]
        return {nb: (out >> k) & 1 for k, nb in enumerate(names)}
    return f


def sat_attack(locked: Netlist, oracle, max_dips: int | None = None, progress=None) -> tuple[int | None, int, str, int, int]:
    """Run the attack. Returns (key or None, #DIPs, status, #vars, #clauses)."""
    from pysat import solvers
    pool, cl = VarPool(), []
    enc = _Encoder(pool, cl)
    dports = _data_ports(locked)
    pidx = locked.pi_index()
    kbits = _key_bits(locked)
    X = {nb: pool.new() for nb in dports}
    K1 = [pool.new() for _ in kbits]
    K2 = [pool.new() for _ in kbits]

    def pis(xvals, K):
        m = {locked.pi_bits[pidx[nb]]: xvals[nb] for nb in dports}
        m.update({b: K[i] for i, b in enumerate(kbits)})
        return m

    def lit(v):
        return (enc.true if v else -enc.true) if isinstance(v, bool) else v

    v1 = enc.circuit(locked, pis(X, K1))
    v2 = enc.circuit(locked, pis(X, K2))
    act = pool.new()
    diffs = []
    for b in locked.po_bits:
        a, c = lit(v1[b]), lit(v2[b])
        if a == c:
            continue
        d = pool.new()
        cl += [[-d, a, c], [-d, -a, -c], [d, -a, c], [d, a, -c]]
        diffs.append(d)
    cl.append([-act] + diffs)
    s = getattr(solvers, SOLVER)(bootstrap_with=cl)
    added = len(cl)
    cl.clear()
    names = locked.po_names()
    dips, status = 0, "solved"
    t0 = time.time()
    try:
        while s.solve(assumptions=[act]):
            if max_dips is not None and dips >= max_dips:
                status = "dip_limit"
                break
            model = s.get_model()
            pos = set(v for v in model if v > 0)
            xd = {nb: int(X[nb] in pos) for nb in dports}
            y = oracle(xd)
            xc = {nb: bool(v) for nb, v in xd.items()}
            for K in (K1, K2):
                vals = enc.circuit(locked, pis(xc, K))
                for nb, b in zip(names, locked.po_bits):
                    v, want = vals[b], y[nb]
                    if isinstance(v, bool):
                        if v != bool(want):   # cannot happen: some key reproduces the oracle
                            raise RuntimeError(f"constant output {nb} contradicts the oracle")
                        continue
                    cl.append([v if want else -v])
            for c in cl:
                s.add_clause(c)
            added += len(cl)
            cl.clear()
            dips += 1
            if progress:
                progress(dips, time.time() - t0)
        if status != "solved":
            return None, dips, status, s.nof_vars(), added
        assert s.solve(assumptions=[-act])   # the correct key always satisfies the I/O constraints
        pos = set(v for v in s.get_model() if v > 0)
        key = sum(1 << i for i, v in enumerate(K1) if v in pos)
        nvars = s.nof_vars()
        return key, dips, status, nvars, added
    finally:
        s.delete()


def verify_key(orig: Netlist, locked: Netlist, key: int) -> bool:
    """True iff locked(X, key) == orig(X) for every X (SAT miter UNSAT).

    Same structurally hashed encoder as the attack, with the key as constants: every LUT
    becomes a known function, and a LUT whose recovered function equals the replaced gate
    merges with it. A plain miter (cnf.equivalent) of two copies of a multiplier is a
    classic hard SAT instance (c6288: > 90 s even for 8 LUTs); hashed, the miter shrinks
    to the LUTs that differ from the original only on don't-care patterns.
    Ports the original has but the locked netlist doesn't (the CPU blocks' placeholder
    `key`) are tied to 0, as in oracle_fn. Cross-checked against cnf.equivalent in tests."""
    from pysat import solvers
    pool, cl = VarPool(), []
    enc = _Encoder(pool, cl)
    lidx = locked.pi_index()
    X = {nb: pool.new() for nb in _data_ports(locked)}
    kb = _key_bits(locked)
    lv = {locked.pi_bits[lidx[nb]]: v for nb, v in X.items()}
    lv.update({b: bool((key >> i) & 1) for i, b in enumerate(kb)})
    ov = {b: X.get(nb, False) for nb, b in zip(orig.pi_index(), orig.pi_bits)}
    vl = enc.circuit(locked, lv)
    vo = enc.circuit(orig, ov)
    lo_bits = dict(zip(locked.po_names(), locked.po_bits))
    diffs = []
    for nb, b in zip(orig.po_names(), orig.po_bits):
        a, c = vo[b], vl[lo_bits[nb]]
        if type(a) is type(c) and a == c:
            continue
        if isinstance(a, bool) and isinstance(c, bool):
            return False
        a = (enc.true if a else -enc.true) if isinstance(a, bool) else a
        c = (enc.true if c else -enc.true) if isinstance(c, bool) else c
        d = pool.new()
        cl += [[-d, a, c], [-d, -a, -c], [d, -a, c], [d, a, -c]]
        diffs.append(d)
    if not diffs:
        return True
    cl.append(diffs)
    s = getattr(solvers, SOLVER)(bootstrap_with=cl)
    try:
        return not s.solve()
    finally:
        s.delete()


def attack_locked(orig: Netlist, locked: Netlist, true_key: int | None = None,
                  max_dips: int | None = None, progress=None) -> AttackResult:
    t0 = time.time()
    key, dips, status, nv, nc = sat_attack(locked, oracle_fn(orig), max_dips, progress)
    dt = time.time() - t0
    eq = beq = ham = None
    if key is not None:
        eq = verify_key(orig, locked, key)
        if true_key is not None:
            beq = key == true_key
            ham = bin(key ^ true_key).count("1")
    return AttackResult(status, dips, round(dt, 3), key, eq, beq, ham, nv, nc)


# ---------------------------------------------------------------- circuits + CLI
CPU_BLOCKS = ("ctrl_id", "ctrl_com", "decoder")


def load_circuit(name: str, root: str = "."):
    """(original netlist, p1 dict, p1 source). ISCAS: uniform-random p1 (as the paper);
    CPU blocks: workload-trace p1 when traces exist (decoder: uniform)."""
    import os
    from .emit import read_bench
    from .metrics import signal_prob
    if name in CPU_BLOCKS:
        nl = Netlist.from_yosys_json(os.path.join(root, "synth", f"{name}.json"))
        tdir = os.path.join(root, "output_trace")
        if name != "decoder" and os.path.isdir(tdir):
            from .trace import workload_p1
            p1, n = workload_p1(nl, tdir, name)
            return nl, p1, f"workload ({n} cycles)"
        return nl, signal_prob(nl), "uniform"
    nl = read_bench(os.path.join(root, "benchmarks", "iscas85", f"{name}.bench"), top=name)
    return nl, signal_prob(nl), "uniform"


def lock_circuit(nl: Netlist, p1: dict, strategy: str, n: int, seed: int):
    from .emit import lock_netlist
    from .place import place
    pl = place(nl, n, strategy, seed=seed, p1=p1)
    return lock_netlist(nl, pl.chosen), pl


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--circuit", required=True, help="c432, c6288, ... or ctrl_id / ctrl_com / decoder")
    ap.add_argument("--strategy", default="lutlock")
    ap.add_argument("--n", type=int, required=True, help="number of LUTs")
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--max-dips", type=int)
    ap.add_argument("--root", default=".")
    a = ap.parse_args(argv)
    nl, p1, p1src = load_circuit(a.circuit, a.root)
    lk, pl = lock_circuit(nl, p1, a.strategy, a.n, a.seed)
    meta = {"circuit": a.circuit, "gates": len(nl.gates), "pis": len(_data_ports(lk.netlist)),
            "pos": len(nl.po_bits), "strategy": a.strategy, "n_req": a.n, "n_placed": len(pl.chosen),
            "key_bits": lk.key_bits, "seed": a.seed, "p1_source": p1src,
            "depth_before": pl.depth_before, "depth_after": pl.depth_after, "adj_pairs": pl.rule3_violations}
    print(json.dumps({"event": "start", **meta}), file=sys.stderr, flush=True)

    def progress(d, t):
        print(f"dip {d} {t:.2f}", file=sys.stderr, flush=True)

    r = attack_locked(nl, lk.netlist, lk.key, a.max_dips, progress)
    rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    mem_mb = rss / (1 << 20) if sys.platform == "darwin" else rss / 1024
    out = {**meta, **asdict(r), "mem_mb": round(mem_mb, 1)}
    out["key"] = None if r.key is None else f"{r.key:x}"
    print(json.dumps(out), flush=True)
    return 0 if (r.status != "solved" or r.key_equivalent) else 2


if __name__ == "__main__":
    sys.exit(main())
