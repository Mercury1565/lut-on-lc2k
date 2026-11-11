"""Phase 5 (walkthrough §6.5): what an attacker holding only the LOCKED netlist can identify.

  python -m lutlock.trojan_probe [--lock-dir build/lock] [--md out.md]

A trigger has to be attached to a net that computes the trigger condition. With the key
secret, a net is only usable if it computes the condition FOR EVERY KEY. For each target
condition t(x) (defined from the original block's ports) and each net s of a netlist, SAT
decides:
  key-independent match   s(x, K) == t(x) (or == ~t(x)) for all x and all K
  correct-key match       the same with K fixed to the secret key (what the designer sees)
  random-key match        the same with K fixed to one random key (a match for one guessed
                          key proves nothing, which is why the probe quantifies over K)
The unlocked netlist is probed the same way (it has no key).

Bypass: the support of each target (the block inputs it depends on) is computed by SAT. In
the CPU those inputs are pipeline registers fed from the raw instruction bits (IF line
buffer, from mem2proc_data); they carry no key, so a comparator of its own on them rebuilds
the condition for every key. The probe proves that the comparator over the support equals t.
"""
from __future__ import annotations

import argparse
import random

from .cnf import VarPool, _gate_clauses, encode
from .wrongkey import Lock

# CTRL field names (sys_defs.svh), 12 bits per slot, slot i at [12i+11 : 12i], bit 0 first.
CTRL_FIELDS = ["alu_op[0]", "alu_op[1]", "is_illegal", "is_halt", "is_jalr", "is_beq", "is_store",
               "is_load", "dest_is_regB", "writes_reg", "reads_regB", "reads_regA"]
# The block outputs the Phase 5 Trojans (trojan/trojan.sv) are built on.
TROJAN_USE = {("ctrl_id", "ctrl[0].alu_op[0]"): "T1", ("ctrl_id", "ctrl[0].alu_op[1]"): "T1",
              ("ctrl_id", "ctrl[0].is_beq"): "T2", ("ctrl_id", "ctrl[1].is_beq"): "T2",
              ("ctrl_com", "commit_valid[0]"): "T2", ("ctrl_com", "commit_valid[1]"): "T2"}


def _po_label(port, i):
    if port == "ctrl":
        return f"ctrl[{i // 12}].{CTRL_FIELDS[i % 12]}"
    return f"{port}[{i}]"


def _targets(orig):
    """Every non-constant output bit of the original block: (label, [(port, bit, 1, 'po')])."""
    return [(_po_label(p.name, i), [(p.name, i, 1, "po")])
            for p in orig.ports if p.direction == "output"
            for i, b in enumerate(p.bits) if isinstance(b, int)]


class Probe:
    def __init__(self, orig, locked=None, key_bits=0):
        from pysat.solvers import Cadical153
        self.orig, self.locked = orig, locked
        self.pool, cl = VarPool(), []
        self.ov = encode(orig, self.pool, cl)
        shared = {b: self.ov[b] for b in orig.pi_bits}
        self.nl = locked or orig
        self.lv = encode(locked, self.pool, cl, shared) if locked else self.ov
        self.kvars = [self.lv[b] for b in locked.port("key").bits] if locked and key_bits else []
        self.cl = cl
        self.s = Cadical153(bootstrap_with=cl)

    def _lit(self, port, bit, pol, kind):
        v = self.ov[self.orig.port(port).bits[bit]]
        return v if pol else -v

    def target(self, lits):
        y = self.pool.new()
        xs = [self._lit(*l) for l in lits]
        self.s.add_clause([y] + [-x for x in xs])
        for x in xs:
            self.s.add_clause([-y, x])
        return y

    def xor(self, a, b):
        d = self.pool.new()
        _gate_clauses("$_XOR_", [a, b], d, cl := [])
        for c in cl:
            self.s.add_clause(c)
        return d

    def nets(self):
        """(label, var, kind) for every candidate net of the probed netlist (key bits excluded)."""
        po = {}
        for p in self.nl.ports:
            if p.direction == "output":
                for i, b in enumerate(p.bits):
                    po.setdefault(b, f"{p.name}[{i}]")
        out = []
        for p in self.nl.ports:
            if p.direction == "input" and p.name != "key":
                out += [(f"{p.name}[{i}]", self.lv[b], "PI") for i, b in enumerate(p.bits)]
        for g in self.nl.gates:
            out.append((po.get(g.out, g.name), self.lv[g.out], "PO" if g.out in po else "gate"))
        return out

    def matches(self, t, key=None):
        """Nets equal to t or ~t for every input (and every key unless `key` is given)."""
        fix = [(v if (key >> i) & 1 else -v) for i, v in enumerate(self.kvars)] if key is not None else []
        hits = []
        for label, v, kind in self.nets():
            d = self.xor(v, t)
            if not self.s.solve(assumptions=fix + [d]):
                hits.append((label, kind, "="))
            elif not self.s.solve(assumptions=fix + [-d]):
                hits.append((label, kind, "~"))
        return hits

    def support(self, t):
        """Block inputs t depends on (SAT: a second copy differing in one input changes t)."""
        sup = []
        for p in self.orig.ports:
            if p.direction != "input" or p.name == "key":
                continue
            for i, b in enumerate(p.bits):
                pool_cl = []
                sh = {x: self.ov[x] for x in self.orig.pi_bits if x != b}
                v2 = encode(self.orig, self.pool, pool_cl, sh)
                for c in pool_cl:
                    self.s.add_clause(c)
                # t over the copy: rebuild t's literals from the copy's PO/PI vars
                t2 = self._target_on(v2)
                if self.s.solve(assumptions=[self.ov[b], -v2[b], self.xor(t, t2)]):
                    sup.append((p.name, i))
        return sup

    def _target_on(self, var):
        lits = [(var[self.orig.port(pn).bits[bit]] if pol else -var[self.orig.port(pn).bits[bit]])
                for pn, bit, pol, _ in self._cur]
        y = self.pool.new()
        self.s.add_clause([y] + [-x for x in lits])
        for x in lits:
            self.s.add_clause([-y, x])
        return y

    def comparator_ok(self, t, sup):
        """Truth table of t over its support (other inputs 0), as a sum of minterms over the
        raw inputs, proven equal to t for every input: the attacker's own comparator."""
        idx = {nb: k for k, nb in enumerate(sup)}
        sv = [self.ov[self.orig.port(pn).bits[i]] for pn, i in sup]
        terms = []
        for m in range(1 << len(sup)):
            vec = 0
            pidx = self.orig.pi_index()
            for (pn, i), k in idx.items():
                if (m >> k) & 1:
                    vec |= 1 << pidx[(pn, i)]
            out = self.orig.eval_ints([vec])[0]
            val = self._eval_target(out, vec)
            if val:
                terms.append(m)
        y = self.pool.new()
        ms = []
        for m in terms:
            z = self.pool.new()
            lits = [(v if (m >> k) & 1 else -v) for k, v in enumerate(sv)]
            self.s.add_clause([z] + [-l for l in lits])
            for l in lits:
                self.s.add_clause([-z, l])
            ms.append(z)
        self.s.add_clause([-y] + ms)
        for z in ms:
            self.s.add_clause([y, -z])
        return not self.s.solve(assumptions=[self.xor(y, t)])

    def _eval_target(self, out, vec):
        names = self.orig.po_names()
        pidx = self.orig.pi_index()
        for pn, bit, pol, kind in self._cur:
            if kind == "po":
                v = (out >> names.index((pn, bit))) & 1
            else:
                v = (vec >> pidx[(pn, bit)]) & 1
            if v != pol:
                return False
        return True


def probe_block(name, orig, lk, rnd_key):
    rows = []
    unl = Probe(orig)
    loc = Probe(orig, lk.netlist, lk.key_bits)
    for tname, lits in _targets(orig):
        unl._cur = loc._cur = lits
        tu, tl = unl.target(lits), loc.target(lits)
        u = unl.matches(tu)
        ki = loc.matches(tl)
        ck = loc.matches(tl, lk.key)
        rk = loc.matches(tl, rnd_key)
        tro = TROJAN_USE.get((name, tname), "")
        sup = loc.support(tl) if tro else []
        comp = loc.comparator_ok(tl, sup) if tro else None
        rows.append(dict(block=name, target=tname, trojan=tro, unlocked=u, key_indep=ki,
                         correct_key=ck, random_key=rk, support=sup, comparator=comp))
    return rows


def _fmt(hits, kinds=("gate", "PO", "PI")):
    hs = [h for h in hits if h[1] in kinds]
    if not hs:
        return "0"
    return f"{len(hs)}: " + ", ".join(f"`{'~' if p == '~' else ''}{l}`" for l, _, p in hs[:4]) + (" ..." if len(hs) > 4 else "")


def _sup(sup):
    by = {}
    for pn, i in sup:
        by.setdefault(pn, []).append(i)
    return ", ".join(f"{pn}[{','.join(map(str, v))}]" for pn, v in by.items())


def _inside(hits):
    return [h for h in hits if h[1] in ("gate", "PO")]


def report(rows) -> str:
    L = ["### Netlist probe: can the net a Trojan needs be located in the locked netlist?", "",
         "For each output of the original block (the decoder/control signal a Trojan would tap), "
         "the number of nets of each netlist that compute it (or its complement, `~`) for every input, "
         "decided by SAT per net. *Every key* = the match holds whatever key is loaded: the only kind "
         "of match a foundry without the key can rely on. A match for the correct or for one random "
         "key is shown for contrast.", "",
         "**Signals the Phase 5 Trojans use:**", "",
         "| block | signal | Trojan | unlocked netlist | locked, correct key | locked, one random key | "
         "**locked, every key** |",
         "|---|---|---|---|---|---|---|"]
    for r in rows:
        if r["trojan"]:
            L.append(f"| {r['block']} | `{r['target']}` | {r['trojan']} | {_fmt(r['unlocked'])} | "
                     f"{_fmt(r['correct_key'])} | {_fmt(r['random_key'])} | "
                     f"**{_fmt(r['key_indep'], ('gate', 'PO'))}** |")
    L += ["", "**All block outputs:**", "",
          "| block | outputs | locatable for every key | hidden (no net matches for every key) |",
          "|---|---|---|---|"]
    for b in dict.fromkeys(r["block"] for r in rows):
        rs = [r for r in rows if r["block"] == b]
        hid = [r["target"] for r in rs if not _inside(r["key_indep"])]
        L.append(f"| {b} | {len(rs)} | {len(rs) - len(hid)} | {len(hid)}: "
                 + ", ".join(f"`{t}`" for t in hid) + " |")
    L += ["", "### The bypass: support of each Trojan signal, and a comparator of the attacker's own", "",
          "The support is the set of block inputs the signal depends on (SAT). None of them is a key "
          "bit. The comparator is the signal's truth table over its support, built from the public ISA "
          "/ the original function; SAT proves it equal to the signal for every input.", "",
          "| block | signal | support | own comparator == signal |",
          "|---|---|---|---|"]
    for r in rows:
        if r["trojan"]:
            L.append(f"| {r['block']} | `{r['target']}` | {_sup(r['support'])} | "
                     f"{'yes (miter UNSAT)' if r['comparator'] else 'NO'} |")
    return "\n".join(L) + "\n"


def _hidden_outputs(name, orig, lk):
    """Outputs of the original block with no net matching for every key, plus Trojan signals hidden."""
    pr = Probe(orig, lk.netlist, lk.key_bits)
    hid = []
    for tname, lits in _targets(orig):
        pr._cur = lits
        if not _inside(pr.matches(pr.target(lits))):
            hid.append(tname)
    return hid


def coverage(sizes, strategies=("lutlock_wide", "lutlock", "lutlock_fill", "random"), seed=1,
             synth_dir="synth", trace_dir="output_trace"):
    """How many block outputs each placement hides (no net computes them for every key).
    Locks are built in memory (nothing under build/lock changes)."""
    import contextlib
    import io
    import os
    from .lock import lock_block
    rows = []
    for name, ns in sizes.items():
        path = os.path.join(synth_dir, f"{name}.json")
        for n in ns:
            for st in strategies:
                with contextlib.redirect_stdout(io.StringIO()):
                    lk, info = lock_block(name, path, n, st, seed, trace_dir, None)
                orig = __import__("lutlock.netlist", fromlist=["Netlist"]).Netlist.from_yosys_json(path)
                hid = _hidden_outputs(name, orig, lk)
                tro = [t for t in hid if (name, t) in TROJAN_USE]
                rows.append(dict(block=name, n=n, placed=info["placed"], strategy=st,
                                 outputs=len(_targets(orig)), hidden=hid, trojan_hidden=tro))
    return rows


def coverage_md(rows) -> str:
    L = ["### Placement vs what stays locatable (locks built in memory, same seed and traces as `make lock`)", "",
         "| block | LUTs | strategy | outputs hidden for every key | Trojan signals hidden |",
         "|---|---|---|---|---|"]
    for r in rows:
        tro = [t for (b, t) in TROJAN_USE if b == r["block"]]
        L.append(f"| {r['block']} | {r['placed']} | {r['strategy']} | {len(r['hidden'])} / {r['outputs']} | "
                 f"{len(r['trojan_hidden'])} / {len(tro)}"
                 + (": " + ", ".join(f"`{t}`" for t in r["trojan_hidden"]) if r["trojan_hidden"] else "") + " |")
    return "\n".join(L) + "\n"


def run(lock_dir="build/lock", seed=5):
    lock = Lock(lock_dir)
    rng = random.Random(seed)
    rows = []
    for b, (orig, lk) in lock.blocks.items():
        rows += probe_block(b, orig, lk, rng.getrandbits(lk.key_bits))
    return rows


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--lock-dir", default="build/lock")
    ap.add_argument("--md")
    ap.add_argument("--coverage", action="store_true",
                    help="also sweep placements (ctrl_id 8/34 LUTs, ctrl_com 4/13 LUTs) for output coverage")
    a = ap.parse_args(argv)
    md = report(run(a.lock_dir))
    if a.coverage:
        md += "\n" + coverage_md(coverage({"ctrl_id": [8, 34], "ctrl_com": [4, 13]}))
    print(md)
    if a.md:
        with open(a.md, "w") as f:
            f.write(md)


if __name__ == "__main__":
    main()
