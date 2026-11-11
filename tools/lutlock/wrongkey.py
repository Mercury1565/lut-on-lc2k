"""Phase 5 (walkthrough §6.3/§6.4): what a wrong key does to the locked CPU, quantified.

  python -m lutlock.wrongkey --random 1000 --jobs 8 --md results/wrongkey.md --csv results/wrongkey.csv

Three experiments on the deployed lock (build/lock, from `make lock`):
  1. Unprogrammed chip (all-zero key): every program's failure class.
  2. N uniformly random keys: per key, how many of the 36 programs fail and how
     (failure-class histogram), plus the block-level output corruption: the fraction of
     output bits that differ from the original (Hamming distance) on 2^16 uniform random
     input vectors and on the traced workload vectors.
  3. Every single-LUT-wrong key (each LUT, each of its 15 (LUT2) / 255 (LUT3) wrong
     configurations, all other LUTs correct):
       equivalent  SAT miter proves the block still equals the original (not a failure)
       caught      >= 1 of the 36 programs differs from golden
       silent      functionally wrong, yet all 36 programs pass: the corruptibility vs
                   SAT-resistance tension the PDF names (rare-pattern gates = low corruption)
Program runs use build/locked.simv with +KEY=<file>, cycle-exact against golden/
(.wb .fmem .cpi .ppln .out), classes as in scripts/failure_classes.sh.
"""
from __future__ import annotations

import argparse
import csv
import glob
import json
import os
import random
import subprocess
import tempfile
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

import numpy as np

from .cnf import equivalent
from .emit import lock_netlist
from .lock import KEY_ORDER
from .netlist import Netlist, random_pi_words
from .trace import load_vectors, trace_files

EXTS = ("wb", "fmem", "cpi", "ppln", "out")
CLASSES = ("PASS", "halt-wrong", "illegal", "mem-fault", "timeout", "aborted", "no-output")


# ---------------------------------------------------------------- the deployed lock
class Lock:
    """Reconstructs each block's locked netlist from lock.json and checks it reproduces
    the deployed key, so experiments run on exactly what `make lock` emitted."""

    def __init__(self, lock_dir: str, synth_dir: str = "synth"):
        with open(os.path.join(lock_dir, "lock.json")) as f:
            self.meta = json.load(f)
        assert self.meta["key_order"] == KEY_ORDER
        self.blocks = {}
        full, self.bits = 0, 0
        for b in KEY_ORDER:
            m = self.meta["blocks"][b]
            luts = sorted(m["luts"], key=lambda l: l["key_lo"])
            orig = Netlist.from_yosys_json(os.path.join(synth_dir, f"{b}.json"))
            lk = lock_netlist(orig, [l["gate"] for l in luts])
            if f"{lk.key:x}" != m["key_hex"] or lk.key_bits != m["key_bits"]:
                raise SystemExit(f"{b}: rebuilt lock does not match lock.json (re-run make lock)")
            self.blocks[b] = (orig, lk)
            full = (full << lk.key_bits) | lk.key
            self.bits += lk.key_bits
        self.key = full
        with open(os.path.join(lock_dir, "key.hex")) as f:
            if int(f.read().split()[0], 16) != self.key:
                raise SystemExit("key.hex does not match lock.json")

    def split(self, key: int) -> dict:
        """Full key -> {block: block key} (key.hex = {ctrl_id key, ctrl_com key})."""
        out, sh = {}, self.bits
        for b in KEY_ORDER:
            n = self.blocks[b][1].key_bits
            sh -= n
            out[b] = (key >> sh) & ((1 << n) - 1)
        return out

    def join(self, parts: dict) -> int:
        k = 0
        for b in KEY_ORDER:
            k = (k << self.blocks[b][1].key_bits) | parts[b]
        return k


# ---------------------------------------------------------------- program runs
class Runner:
    def __init__(self, simv: str, mem_dir: str, golden: str, tmp: str, timeout: float = 120):
        self.simv = os.path.abspath(simv)
        self.tmp = tmp
        os.makedirs(tmp, exist_ok=True)
        self.golden = golden
        self.timeout = timeout
        self.progs = sorted(os.path.basename(g)[:-5] for g in glob.glob(os.path.join(golden, "*.fmem")))
        self.mem = {p: os.path.abspath(os.path.join(mem_dir, f"{p}.mem")) for p in self.progs}
        missing = [p for p, m in self.mem.items() if not os.path.exists(m)]
        if missing:
            raise SystemExit(f"missing .mem files (run make assemble_all): {missing[:3]}")
        self.gold = {p: {e: open(os.path.join(golden, f"{p}.{e}"), "rb").read() for e in EXTS}
                     for p in self.progs}

    def run_key(self, key: int | None, bits: int) -> dict:
        """{program: class} for one key (None = no +KEY = unprogrammed chip)."""
        with tempfile.TemporaryDirectory(prefix="wk", dir=self.tmp) as d:
            flag = []
            if key is not None:
                kf = os.path.join(d, "key.hex")
                with open(kf, "w") as f:
                    f.write(f"{key:0{(bits + 3) // 4}x}\n")
                flag = [f"+KEY={kf}"]
            res = {}
            for p in self.progs:
                o = os.path.join(d, p)
                try:
                    r = subprocess.run([self.simv, "+NOVCD", f"+MEMORY={self.mem[p]}", f"+OUTPUT={o}"] + flag,
                                       capture_output=True, timeout=self.timeout,
                                       cwd=os.path.dirname(self.simv))
                    aborted = r.returncode != 0
                except subprocess.TimeoutExpired:
                    aborted = True
                res[p] = self._classify(p, o, aborted)
                for e in EXTS + ("vcd",):   # a looping run's .ppln is ~30 MB: free it now
                    try:
                        os.remove(f"{o}.{e}")
                    except FileNotFoundError:
                        pass
            return res

    def _classify(self, p, o, aborted):
        if aborted:
            return "aborted"
        got = {}
        for e in EXTS:
            try:
                got[e] = open(f"{o}.{e}", "rb").read()
            except FileNotFoundError:
                got[e] = None
        if all(got[e] == self.gold[p][e] for e in EXTS):
            return "PASS"
        last = next((l for l in (got["fmem"] or b"").decode(errors="replace").splitlines()
                     if "@@@ System halted" in l), "")
        for pat, c in (("after", "halt-wrong"), ("illegal", "illegal"),
                       ("memory error", "mem-fault"), ("timeout", "timeout")):
            if pat in last:
                return c
        return "no-output"


# ---------------------------------------------------------------- block-level corruption
def _locked_words(orig: Netlist, lk, words: np.ndarray, key: int) -> np.ndarray:
    oidx, L = orig.pi_index(), lk.netlist
    lw = np.zeros((L.n_pi, words.shape[1]), np.uint64)
    for (name, i), k in L.pi_index().items():
        if name == "key":
            lw[k] = np.uint64(2**64 - 1) if (key >> i) & 1 else np.uint64(0)
        else:
            lw[k] = words[oidx[(name, i)]]
    return lw


def _popcount(a: np.ndarray) -> int:
    return int(np.unpackbits(a.view(np.uint8)).sum())


class Corruption:
    """Output Hamming distance (fraction of PO bits wrong) of a block under a key, on
    uniform random vectors and on the traced workload vectors."""

    def __init__(self, orig: Netlist, lk, trace_dir: str | None, n_random: int = 1 << 16):
        self.orig, self.lk = orig, lk
        self.sets = {}
        rw = random_pi_words(orig.n_pi, n_random, seed=11)
        self.sets["uniform"] = (rw, n_random)
        if trace_dir and trace_files(trace_dir, orig.top):
            tw, tn, _ = load_vectors(orig, trace_files(trace_dir, orig.top))
            self.sets["workload"] = (tw, tn)
        self.ref = {k: orig.simulate(w) for k, (w, _) in self.sets.items()}

    def hd(self, key: int) -> dict:
        out = {}
        names = self.orig.po_names()
        for k, (w, n) in self.sets.items():
            b = self.lk.netlist.simulate(_locked_words(self.orig, self.lk, w, key))
            bm = dict(zip(self.lk.netlist.po_names(), b))
            mask = np.full(w.shape[1], np.uint64(2**64 - 1), np.uint64)
            if n % 64:
                mask[-1] = np.uint64((1 << (n % 64)) - 1)
            wrong_bits = wrong_vecs = 0
            anyd = np.zeros(w.shape[1], np.uint64)
            for name, ref in zip(names, self.ref[k]):
                d = (ref ^ bm[name]) & mask
                wrong_bits += _popcount(d)
                anyd |= d
            wrong_vecs = _popcount(anyd)
            out[k] = (wrong_bits / (n * len(names)), wrong_vecs / n)
        return out


# ---------------------------------------------------------------- experiments
def single_lut_keys(lock: Lock):
    """Yield (block, lut index, lut info, wrong cfg, full key) for every single-LUT-wrong key."""
    for b in KEY_ORDER:
        orig, lk = lock.blocks[b]
        parts = lock.split(lock.key)
        for i, l in enumerate(lk.luts):
            width = 1 << l.n
            for cfg in range(1 << width):
                if cfg == l.cfg:
                    continue
                kb = parts[b] & ~(((1 << width) - 1) << l.lo) | (cfg << l.lo)
                yield b, i, l, cfg, lock.join({**parts, b: kb})


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--lock", default="build/lock")
    ap.add_argument("--simv", default="build/locked.simv")
    ap.add_argument("--mem", default="programs/build")
    ap.add_argument("--golden", default="golden")
    ap.add_argument("--traces", default="output_trace")
    ap.add_argument("--random", type=int, default=1000, help="number of uniformly random keys")
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--jobs", type=int, default=4)
    ap.add_argument("--tmp", default="build/wrongkey_tmp", help="per-key run directories (deleted after each key)")
    ap.add_argument("--md", default="results/wrongkey.md")
    ap.add_argument("--csv", default="results/wrongkey.csv")
    a = ap.parse_args(argv)

    lock = Lock(a.lock)
    run = Runner(a.simv, a.mem, a.golden, a.tmp)
    corr = {b: Corruption(o, lk, a.traces) for b, (o, lk) in lock.blocks.items()}
    rows = []

    def record(kind, key, res, extra=None):
        cls = Counter(res.values())
        r = {"kind": kind, "key": f"{key:x}" if key is not None else "none",
             "fail": sum(v != "PASS" for v in res.values()), "programs": len(res),
             **{c: cls.get(c, 0) for c in CLASSES}, **(extra or {})}
        rows.append(r)
        return r

    # sanity: the correct key passes everything, or nothing below means anything
    ok = run.run_key(lock.key, lock.bits)
    if any(v != "PASS" for v in ok.values()):
        raise SystemExit(f"correct key does not pass: {Counter(ok.values())}")
    record("correct", lock.key, ok)
    record("unprogrammed", None, run.run_key(None, lock.bits))

    # 2. random keys
    rng = random.Random(a.seed)
    keys = []
    while len(keys) < a.random:
        k = rng.getrandbits(lock.bits)
        if k != lock.key:
            keys.append(k)

    def go_random(k):
        hd = {}
        for b, part in lock.split(k).items():
            for s, (bits, vecs) in corr[b].hd(part).items():
                hd[f"{b}_{s}_hd"] = round(bits, 6)
                hd[f"{b}_{s}_vec"] = round(vecs, 6)
        return k, run.run_key(k, lock.bits), hd

    with ThreadPoolExecutor(a.jobs) as ex:
        for i, (k, res, hd) in enumerate(ex.map(go_random, keys), 1):
            record("random", k, res, hd)
            if i % 100 == 0:
                print(f"random keys: {i}/{len(keys)}", flush=True)

    # 3. single-LUT-wrong keys
    singles = list(single_lut_keys(lock))

    def go_single(t):
        b, i, l, cfg, full = t
        orig, lk = lock.blocks[b]
        part = lock.split(full)[b]
        eq = equivalent(orig, lk.netlist, {("key", j): (part >> j) & 1 for j in range(lk.key_bits)})[0]
        hd = corr[b].hd(part)
        return t, eq, hd, run.run_key(full, lock.bits)

    with ThreadPoolExecutor(a.jobs) as ex:
        for (b, i, l, cfg, full), eq, hd, res in ex.map(go_single, singles):
            fail = sum(v != "PASS" for v in res.values())
            verdict = "equivalent" if eq else ("caught" if fail else "silent")
            if eq and fail:   # an equivalent key must behave identically: tool bug if not
                raise SystemExit(f"{b} LUT {i} cfg {cfg:x}: equivalent but {fail} programs fail")
            record("single", full, res, {"block": b, "lut": i, "gate_was": l.orig_type.strip("$_"),
                                         "cfg_correct": f"{l.cfg:x}", "cfg": f"{cfg:x}", "verdict": verdict,
                                         **{f"{s}_hd": round(v[0], 6) for s, v in hd.items()},
                                         **{f"{s}_vec": round(v[1], 6) for s, v in hd.items()}})

    os.makedirs(os.path.dirname(a.csv) or ".", exist_ok=True)
    fields = list(dict.fromkeys(k for r in rows for k in r))
    with open(a.csv, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)
    md = report(lock, rows, a)
    with open(a.md, "w") as f:
        f.write(md)
    print(md)
    return 0


def _pct(x, n):
    return f"{100 * x / n:.1f} %" if n else "–"


def report(lock: Lock, rows: list, a) -> str:
    rnd = [r for r in rows if r["kind"] == "random"]
    sng = [r for r in rows if r["kind"] == "single"]
    unp = next(r for r in rows if r["kind"] == "unprogrammed")
    m = lock.meta
    L = ["# Wrong-key study (walkthrough §6.3–6.4)", "",
         f"Lock: `{m['strategy']}`, {m['key_bits']} key bits "
         f"({', '.join(f'{b} {m['blocks'][b]['placed']} LUTs' for b in KEY_ORDER)}). "
         f"Programs: {rnd[0]['programs'] if rnd else '?'} (`golden/`, cycle-exact). "
         "Generated by `python -m lutlock.wrongkey` (`make wrongkey`).", "",
         "## Headline", ""]
    nfail = sum(r["fail"] > 0 for r in rnd)
    allfail = sum(r["fail"] == r["programs"] for r in rnd)
    n_eq = sum(r["verdict"] == "equivalent" for r in sng)
    n_c = sum(r["verdict"] == "caught" for r in sng)
    n_s = sum(r["verdict"] == "silent" for r in sng)
    L += [f"- **Correct key:** {rows[0]['programs'] - rows[0]['fail']}/{rows[0]['programs']} programs pass.",
          f"- **Unprogrammed chip (zero key):** {unp['fail']}/{unp['programs']} fail ("
          + ", ".join(f"{c} {unp[c]}" for c in CLASSES if c != "PASS" and unp[c]) + ").",
          f"- **Random keys:** {nfail}/{len(rnd)} fail ≥ 1 program; {allfail}/{len(rnd)} fail all of them.",
          f"- **Single-LUT-wrong keys ({len(sng)}):** {_pct(n_c, len(sng))} caught by the regression, "
          f"{_pct(n_eq, len(sng))} equivalent (not failures), **{_pct(n_s, len(sng))} silent** "
          f"({n_c} / {n_eq} / {n_s}).", ""]
    if rnd:
        L += ["## Random keys", "",
              "Failure classes over all key × program runs:", "",
              "| class | runs | share |", "|---|---|---|"]
        tot = sum(r["programs"] for r in rnd)
        for c in CLASSES:
            s = sum(r[c] for r in rnd)
            if s:
                L.append(f"| {c} | {s} | {_pct(s, tot)} |")
        dist = Counter(r["fail"] for r in rnd)
        L += ["", "Programs failed per key: " + ", ".join(f"{k}: {v} keys" for k, v in sorted(dist.items())), "",
              "Block output corruption under random keys (mean over keys; *bits* = fraction of output "
              "bits wrong, *vectors* = fraction of input vectors with ≥ 1 wrong output):", "",
              "| block | uniform: bits | uniform: vectors | workload: bits | workload: vectors |",
              "|---|---|---|---|---|"]
        for b in KEY_ORDER:
            def mean(col):
                v = [r[col] for r in rnd if col in r]
                return f"{100 * sum(v) / len(v):.1f} %" if v else "–"
            L.append(f"| {b} | {mean(f'{b}_uniform_hd')} | {mean(f'{b}_uniform_vec')} | "
                     f"{mean(f'{b}_workload_hd')} | {mean(f'{b}_workload_vec')} |")
        L.append("")
    if sng:
        L += ["## Single-LUT-wrong keys", "",
              "Each LUT, every wrong configuration, all other LUTs correct. *workload vectors* = "
              "fraction of traced cycles where the block output is wrong.", "",
              "| block | LUT | was | correct cfg | equivalent | caught | silent | silent cfgs: max workload vectors wrong |",
              "|---|---|---|---|---|---|---|---|"]
        for b in KEY_ORDER:
            for i in sorted({r["lut"] for r in sng if r["block"] == b}):
                rs = [r for r in sng if r["block"] == b and r["lut"] == i]
                v = Counter(r["verdict"] for r in rs)
                sil = [r.get("workload_vec", 0) for r in rs if r["verdict"] == "silent"]
                L.append(f"| {b} | {i} | {rs[0]['gate_was']} | {rs[0]['cfg_correct']} | {v['equivalent']} | "
                         f"{v['caught']} | {v['silent']} | {f'{100 * max(sil):.3f} %' if sil else '–'} |")
        L += ["", "*Silent* = functionally wrong (SAT miter SAT), yet all programs pass. These are the "
              "configurations that differ only on input patterns the workload rarely or never produces. "
              "That is exactly why LUT-Lock picks gates with skewed signal probability (rule 2), and it is the "
              "corruptibility vs SAT-resistance tension: a wrong key that rarely matters is also a key an "
              "approximate attack can settle for.", ""]
    return "\n".join(L)


if __name__ == "__main__":
    raise SystemExit(main())
