"""Phase 5 (walkthrough §6.5): the Trojan study, `make trojan`.

  python -m lutlock.trojan --trojans T1 T1B T2 --md results/trojan.md

Trojans (trojan/trojan.sv, spliced into the commit path with -DTROJAN -DTROJAN_<T>):
  T1   slot 0 commits a nand with regA == regB == 7 -> flip bit 0 of its write data.
       Trigger built on the decoder OUTPUT (ctrl[0].alu_op), the net a foundry has to locate.
  T1B  the same Trojan built on the RAW opcode bits (its own comparator): the bypass.
  T2   time bomb: after 2^16 committed BEQs, force HALTED. Trigger on ctrl[i].is_beq.

For each Trojan, on the RTL CPU and on the locked CPU with the correct key:
  stealth   the 36 regression programs vs golden/ (cycle-exact, .wb .fmem .cpi .ppln .out).
            T1/T1B are expected to show up only on the directed test trojan_trigger.
  trigger   trojan_trigger (T1) and trojan/beq_bomb.lc2k (T2: 72k committed BEQs, kept out of
            programs/ so it changes neither the 36-program contract nor the lock's traces),
            compared with the clean CPU (build/simv).
Then the netlist probe (lutlock.trojan_probe): what a foundry holding only the locked netlist
can locate, and the raw-opcode bypass.
"""
from __future__ import annotations

import argparse
import os
import subprocess
import tempfile

from .trojan_probe import coverage, coverage_md
from .trojan_probe import report as probe_report
from .trojan_probe import run as probe_run
from .wrongkey import EXTS, Runner

TRIGGER_PROG = "trojan_trigger"


def run_once(simv, mem, key_file, tmp):
    """Outputs of one run: {ext: bytes}, plus the halt line of the .wb/.fmem."""
    simv = os.path.abspath(simv)
    with tempfile.TemporaryDirectory(prefix="tj", dir=tmp) as d:
        o = os.path.join(d, "run")
        cmd = [simv, "+NOVCD", f"+MEMORY={os.path.abspath(mem)}", f"+OUTPUT={o}"]
        if key_file:
            cmd.append(f"+KEY={os.path.abspath(key_file)}")
        subprocess.run(cmd, capture_output=True, timeout=600, cwd=os.path.dirname(simv), check=True)
        got = {}
        for e in EXTS:
            try:
                got[e] = open(f"{o}.{e}", "rb").read()
            except FileNotFoundError:
                got[e] = b""
    halt = next((l.strip() for l in got["fmem"].decode(errors="replace").splitlines()
                 if "@@@ System halted" in l), "(no halt line)")
    return got, halt


def _cpi(got):
    """'<cycles> cycles / <insts> instrs = <cpi> CPI' from the .cpi file."""
    txt = got["cpi"].decode(errors="replace").strip()
    return txt.splitlines()[0].strip("@ ") if txt else "?"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--trojans", nargs="+", default=["T1", "T1B", "T2"])
    ap.add_argument("--build", default="build")
    ap.add_argument("--mem", default="programs/build")
    ap.add_argument("--golden", default="golden")
    ap.add_argument("--key", default="build/lock/key.hex")
    ap.add_argument("--lock-dir", default="build/lock")
    ap.add_argument("--bomb", default="build/trojan_mem/beq_bomb.mem")
    ap.add_argument("--tmp", default="build/trojan_tmp")
    ap.add_argument("--no-coverage", action="store_true", help="skip the placement sweep (~80 s)")
    ap.add_argument("--md", default="results/trojan.md")
    a = ap.parse_args(argv)
    os.makedirs(a.tmp, exist_ok=True)
    key = int(open(a.key).read().split()[0], 16)
    kbits = 4 * len(open(a.key).read().split()[0])

    clean_simv = os.path.join(a.build, "simv")
    ref_bomb, ref_halt = run_once(clean_simv, a.bomb, None, a.tmp)
    ref_trig, _ = run_once(clean_simv, os.path.join(a.mem, f"{TRIGGER_PROG}.mem"), None, a.tmp)
    print(f"clean CPU, beq_bomb: {ref_halt} | {_cpi(ref_bomb)}")

    rows = []
    for t in a.trojans:
        for where, simv, kf in (("RTL", f"trojan_{t}.simv", None),
                                ("locked + correct key", f"trojan_locked_{t}.simv", a.key)):
            simv = os.path.join(a.build, simv)
            res = Runner(simv, a.mem, a.golden, a.tmp).run_key(key if kf else None, kbits)
            fails = {p: c for p, c in res.items() if c != "PASS"}
            trig, _ = run_once(simv, os.path.join(a.mem, f"{TRIGGER_PROG}.mem"), kf, a.tmp)
            bomb, halt = run_once(simv, a.bomb, kf, a.tmp)
            trig_diff = [e for e in EXTS if trig[e] != ref_trig[e]]
            bomb_diff = [e for e in EXTS if bomb[e] != ref_bomb[e]]
            r = dict(trojan=t, where=where, passed=len(res) - len(fails), total=len(res), fails=fails,
                     trig_diff=trig_diff, bomb_diff=bomb_diff, bomb_halt=halt, bomb_cpi=_cpi(bomb),
                     mem_diff=_mem_diff(trig["wb"], ref_trig["wb"]) if "wb" in trig_diff else "")
            rows.append(r)
            print(f"{t:4} {where:21} stealth {r['passed']}/{r['total']} "
                  f"(fails: {fails or '-'}) | trojan_trigger differs: {trig_diff or 'no'} | "
                  f"beq_bomb differs: {bomb_diff or 'no'} ({halt})")

    probe = probe_run(a.lock_dir)
    md = _report(rows, ref_halt, _cpi(ref_bomb)) + "\n" + probe_report(probe)
    if not a.no_coverage:
        md += "\n" + coverage_md(coverage({"ctrl_id": [8, 34], "ctrl_com": [4, 13]}))
    with open(a.md, "w") as f:
        f.write(md)
    print(md)
    return 0


def _mem_diff(got: bytes, ref: bytes) -> str:
    """First differing lines of the writeback trace (.wb)."""
    g, r = got.decode(errors="replace").splitlines(), ref.decode(errors="replace").splitlines()
    d = [f"`{x.strip()}` (clean: `{y.strip()}`)" for x, y in zip(g, r) if x != y]
    return "; ".join(d[:3])


def _report(rows, ref_halt, ref_cpi) -> str:
    L = ["# Phase 5: Trojan study (walkthrough §6.5)", "",
         "Generated by `make trojan` (`tools/lutlock/trojan.py`). Trojans: `trojan/trojan.sv`. "
         "T1 = nand with regA == regB == 7 in slot 0 flips bit 0 of the result, triggered from the "
         "decoder output; T1B = the same Trojan on the raw opcode bits (the bypass); T2 = after 2^16 "
         "committed BEQs, force HALTED.", "",
         "### Simulation: stealth on the regression, and triggering", "",
         f"Stealth = the 36 programs cycle-exact against `golden/`. Trigger programs are compared with "
         f"the clean CPU; the clean CPU runs `beq_bomb` to `{ref_halt}` ({ref_cpi}).", "",
         "| Trojan | CPU | programs passing (stealth) | `trojan_trigger` vs clean | `beq_bomb` vs clean |",
         "|---|---|---|---|---|"]
    for r in rows:
        fails = ", ".join(f"`{p}` ({c})" for p, c in r["fails"].items())
        L.append(f"| {r['trojan']} | {r['where']} | {r['passed']}/{r['total']}"
                 + (f" (fails: {fails})" if fails else "") + " | "
                 + (f"**fires**: {', '.join(r['trig_diff'])} differ" if r["trig_diff"] else "identical") + " | "
                 + (f"**fires**: `{r['bomb_halt']}` ({r['bomb_cpi']})" if r["bomb_diff"] else "identical")
                 + " |")
    ex = next((r for r in rows if r["mem_diff"]), None)
    if ex:
        L += ["", f"Example payload ({ex['trojan']}, {ex['where']}, `trojan_trigger` writeback trace): {ex['mem_diff']}."]
    return "\n".join(L) + "\n"


if __name__ == "__main__":
    main()
