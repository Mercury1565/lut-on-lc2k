"""Phase 4 tests: the SAT attack and its constant-propagating encoder."""
import os
import random

import pytest

from lutlock.attack import _Encoder, attack_locked, lock_circuit, load_circuit, oracle_fn, sat_attack
from lutlock.cnf import VarPool
from lutlock.emit import lock_netlist, read_bench
from lutlock.place import STRATEGIES, place

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
BENCH = os.path.join(ROOT, "benchmarks", "iscas85")


def bench(name):
    p = os.path.join(BENCH, f"{name}.bench")
    if not os.path.exists(p):
        pytest.skip(f"{p} missing")
    return read_bench(p, top=name)


def test_iscas_gate_counts_match_published():
    # 2-input-only circuits keep their published gate counts (n-input gates are folded)
    assert len(bench("c17").gates) == 6
    nl = bench("c6288")
    assert (nl.n_pi, len(nl.po_bits), len(nl.gates)) == (32, 32, 2416)


def test_encoder_matches_simulation():
    """Constant data inputs + free key literals: the CNF output literals must equal
    simulation for random keys (checks constant propagation + structural hashing)."""
    from pysat.solvers import Cadical153
    nl = bench("c432")
    lk = lock_netlist(nl, place(nl, 12, "random", seed=4).chosen)
    L = lk.netlist
    kport = next(p for p in L.ports if p.name == "key")
    rng = random.Random(1)
    for _ in range(5):
        x = {b: bool(rng.getrandbits(1)) for b in L.pi_bits if b not in kport.bits}
        pool, cl = VarPool(), []
        enc = _Encoder(pool, cl)
        kv = [pool.new() for _ in kport.bits]
        vals = enc.circuit(L, {**x, **dict(zip(kport.bits, kv))})
        with Cadical153(bootstrap_with=cl) as s:
            for _ in range(5):
                key = rng.getrandbits(len(kv))
                assert s.solve(assumptions=[v if (key >> i) & 1 else -v for i, v in enumerate(kv)])
                pos = set(v for v in s.get_model() if v > 0)
                vec = 0
                for k, b in enumerate(L.pi_bits):
                    bit = (key >> kport.bits.index(b)) & 1 if b in kport.bits else x[b]
                    vec |= int(bit) << k
                sim = L.eval_ints([vec])[0]
                for j, b in enumerate(L.po_bits):
                    v = vals[b]
                    got = v if isinstance(v, bool) else (abs(v) in pos) == (v > 0)
                    assert bool(got) == bool((sim >> j) & 1)


def test_attack_key_correct_by_brute_force():
    """Independent of the SAT miter: on c17 with 2 LUTs (8 key bits) the recovered key
    must match the oracle on every input (exhaustive)."""
    nl = bench("c17")
    lk = lock_netlist(nl, place(nl, 2, "random", seed=1).chosen)
    key, dips, status, _, _ = sat_attack(lk.netlist, oracle_fn(nl))
    assert status == "solved"
    L = lk.netlist
    kbits = next(p for p in L.ports if p.name == "key").bits
    data = [b for b in L.pi_bits if b not in kbits]
    oidx, lidx = nl.pi_index(), L.pi_index()
    for x in range(1 << len(data)):
        vo = vl = 0
        for (name, i), k in lidx.items():
            bit = (key >> i) & 1 if name == "key" else (x >> data.index(L.pi_bits[k])) & 1
            vl |= bit << k
            if name != "key":
                vo |= bit << oidx[(name, i)]
        assert nl.eval_ints([vo])[0] == L.eval_ints([vl])[0]


@pytest.mark.parametrize("circuit,n", [("c432", 16), ("c880", 16)])
@pytest.mark.parametrize("strategy", list(STRATEGIES) + ["random"])
def test_attack_recovers_equivalent_key(circuit, n, strategy):
    nl, p1, _ = load_circuit(circuit, ROOT)
    lk, pl = lock_circuit(nl, p1, strategy, n, seed=2)
    assert pl.rule3_violations == 0 or strategy == "random"
    r = attack_locked(nl, lk.netlist, lk.key)
    assert r.status == "solved" and r.key_equivalent and r.dips > 0


def test_dip_limit_reports_unsolved():
    nl, p1, _ = load_circuit("c432", ROOT)
    lk, _ = lock_circuit(nl, p1, "random", 16, seed=2)
    r = attack_locked(nl, lk.netlist, lk.key, max_dips=2)
    assert r.status == "dip_limit" and r.key is None and r.key_equivalent is None


@pytest.mark.parametrize("block", ["ctrl_id", "ctrl_com", "decoder"])
def test_attack_cpu_blocks(block):
    if not os.path.exists(os.path.join(ROOT, "synth", f"{block}.json")):
        pytest.skip("no synth json")
    nl, p1, _ = load_circuit(block, ROOT)
    lk, _ = lock_circuit(nl, p1, "lutlock", 6, seed=1)
    r = attack_locked(nl, lk.netlist, lk.key)
    assert r.status == "solved" and r.key_equivalent


def test_prime_cnf_defines_function():
    """y <-> f exactly, for every 2- and 3-input function: under each input assignment the
    clauses force y = f(x) (they are unit after the inputs are set) and allow nothing else."""
    from lutlock.attack import _prime_cnf
    for m in (2, 3):
        for f in range(1 << (1 << m)):
            cnf = _prime_cnf(m, f)
            for i in range(1 << m):
                forced = {out for cube, out in cnf if all(((i >> j) & 1) == b for j, b in cube)}
                assert forced == {(f >> i) & 1}, (m, f, i)


def test_encoder_free_inputs_matches_simulation():
    """Free data inputs AND free key bits (exercises canonical hashing, the path the
    DIP-loop miter and verify_key take): CNF outputs == simulation."""
    from pysat.solvers import Cadical153
    nl = bench("c432")
    lk = lock_netlist(nl, place(nl, 12, "random", seed=4).chosen)
    L = lk.netlist
    pool, cl = VarPool(), []
    enc = _Encoder(pool, cl)
    pv = {b: pool.new() for b in L.pi_bits}
    vals = enc.circuit(L, pv)
    rng = random.Random(2)
    with Cadical153(bootstrap_with=cl) as s:
        for _ in range(40):
            vec = rng.getrandbits(len(L.pi_bits))
            assert s.solve(assumptions=[pv[b] if (vec >> k) & 1 else -pv[b] for k, b in enumerate(L.pi_bits)])
            pos = set(v for v in s.get_model() if v > 0)
            sim = L.eval_ints([vec])[0]
            for j, b in enumerate(L.po_bits):
                v = vals[b]
                got = v if isinstance(v, bool) else (abs(v) in pos) == (v > 0)
                assert bool(got) == bool((sim >> j) & 1)


@pytest.mark.parametrize("circuit", ["c432", "c880"])
def test_verify_key_agrees_with_plain_miter(circuit):
    """verify_key (hashed, used for success) == cnf.equivalent (plain Tseitin miter,
    independent code) on the correct key, an attack-recovered key and wrong keys."""
    from lutlock.attack import verify_key
    from lutlock.cnf import equivalent
    nl = bench(circuit)
    lk = lock_netlist(nl, place(nl, 16, "random", seed=3).chosen)
    L = lk.netlist
    r = attack_locked(nl, L)
    rng = random.Random(5)
    keys = [lk.key, r.key] + [lk.key ^ (1 << rng.randrange(lk.key_bits)) for _ in range(6)] \
        + [rng.getrandbits(lk.key_bits) for _ in range(3)]
    seen = set()
    for k in keys:
        ref = equivalent(nl, L, {("key", i): (k >> i) & 1 for i in range(lk.key_bits)})[0]
        assert verify_key(nl, L, k) == ref, hex(k)
        seen.add(ref)
    assert seen == {True, False}   # both outcomes exercised
