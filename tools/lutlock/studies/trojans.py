"""Trojan study: do the Trojans in trojan/trojan.sv stay hidden, and do they fire?

  T1   in slot 0, a nand with regA == regB == 7 gets bit 0 of its result flipped.
       Its trigger reads the decoder output, the wire a foundry would have to find.
  T1B  the same Trojan with a trigger built from the raw opcode bits (bypasses the lock)
  T2   time bomb: after 2^16 committed BEQs, the CPU halts

Each Trojan is run on the plain CPU and on the locked CPU with the correct key:
  stealth   do the 36 programs still match golden/?
  trigger   do trojan_trigger and beq_bomb behave differently from the clean CPU?
Then the netlist probe (trojan_probe.py): what a foundry holding only the locked netlist can find.

Run: python -m lutlock.studies.trojans   (or `make trojan`; settings below)
"""

from __future__ import annotations

import os
import tempfile

from .cpu_runs import (
    OUTPUT_EXTENSIONS,
    ProgramRunner,
    halt_line,
    read_outputs,
    run_program,
)
from .trojan_probe import (
    COVERAGE_SIZES,
    coverage_report,
    coverage_sweep,
    probe_deployed_lock,
    probe_report,
)

# ---- settings ----
TROJANS = [
    "T1",
    "T1B",
    "T2",
]  # each needs build/trojan_<T>.simv and build/trojan_locked_<T>.simv
BUILD = "build"
MEM_DIR = "programs/build"
GOLDEN = "golden"
KEY = "build/lock/key.hex"
LOCK_DIR = "build/lock"
BOMB = "build/trojan_mem/beq_bomb.mem"
TMP = "build/trojan_tmp"
COVERAGE = True  # also compare how much each placement strategy hides (~80 s)

TRIGGER_PROGRAM = "trojan_trigger"


def run_once(simv: str, mem: str, key_file: str | None) -> dict:
    """Run one program and return its outputs ({extension: bytes})."""
    with tempfile.TemporaryDirectory(prefix="tj", dir=TMP) as workdir:
        out_prefix = os.path.join(workdir, "run")

        if not run_program(simv, mem, out_prefix, key_file, timeout=600):
            raise RuntimeError(f"{simv} failed on {mem}")

        return {ext: data or b"" for ext, data in read_outputs(out_prefix).items()}


def cpi_line(outputs: dict) -> str:
    """'<cycles> cycles / <instructions> instrs = <cpi> CPI', from the .cpi file."""
    text = outputs["cpi"].decode(errors="replace").strip()
    return text.splitlines()[0].strip("@ ") if text else "?"


def first_differences(got: bytes, clean: bytes) -> str:
    """The first three lines of a writeback trace that differ from the clean CPU's."""
    got_lines = got.decode(errors="replace").splitlines()
    clean_lines = clean.decode(errors="replace").splitlines()
    differ = [
        f"`{a.strip()}` (clean: `{b.strip()}`)"
        for a, b in zip(got_lines, clean_lines)
        if a != b
    ]
    return "; ".join(differ[:3])


def main():
    os.makedirs(TMP, exist_ok=True)
    with open(KEY) as f:
        key_hex = f.read().split()[0]
    key, key_bits = int(key_hex, 16), 4 * len(key_hex)
    trigger_mem = os.path.join(MEM_DIR, f"{TRIGGER_PROGRAM}.mem")

    clean_simv = os.path.join(BUILD, "simv")
    clean_bomb = run_once(clean_simv, BOMB, None)
    clean_trigger = run_once(clean_simv, trigger_mem, None)
    clean_halt = halt_line(clean_bomb) or "(no halt line)"
    print(f"clean CPU, beq_bomb: {clean_halt} | {cpi_line(clean_bomb)}")

    rows = []
    for trojan in TROJANS:
        for cpu, simv_name, key_file in (
            ("RTL", f"trojan_{trojan}.simv", None),
            ("locked + correct key", f"trojan_locked_{trojan}.simv", KEY),
        ):
            simv = os.path.join(BUILD, simv_name)

            results = ProgramRunner(simv, MEM_DIR, GOLDEN, TMP).run_all(
                key if key_file else None, key_bits
            )
            failures = {p: c for p, c in results.items() if c != "PASS"}

            trigger = run_once(simv, trigger_mem, key_file)
            bomb = run_once(simv, BOMB, key_file)
            trigger_differs = [
                e for e in OUTPUT_EXTENSIONS if trigger[e] != clean_trigger[e]
            ]
            bomb_differs = [e for e in OUTPUT_EXTENSIONS if bomb[e] != clean_bomb[e]]
            bomb_halt = halt_line(bomb) or "(no halt line)"

            rows.append(
                dict(
                    trojan=trojan,
                    cpu=cpu,
                    passed=len(results) - len(failures),
                    total=len(results),
                    failures=failures,
                    trigger_differs=trigger_differs,
                    bomb_differs=bomb_differs,
                    bomb_halt=bomb_halt,
                    bomb_cpi=cpi_line(bomb),
                    payload=(
                        first_differences(trigger["wb"], clean_trigger["wb"])
                        if "wb" in trigger_differs
                        else ""
                    ),
                )
            )
            print(
                f"{trojan:4} {cpu:21} stealth {len(results) - len(failures)}/{len(results)} "
                f"(fails: {failures or '-'}) | trojan_trigger differs: {trigger_differs or 'no'} | "
                f"beq_bomb differs: {bomb_differs or 'no'} ({bomb_halt})"
            )

    report = simulation_report(rows, clean_halt, cpi_line(clean_bomb))
    report += "\n" + probe_report(probe_deployed_lock(LOCK_DIR))
    if COVERAGE:
        report += "\n" + coverage_report(coverage_sweep(COVERAGE_SIZES))
    print(report)


def simulation_report(rows: list, clean_halt: str, clean_cpi: str) -> str:
    lines = [
        "# Trojan study",
        "",
        "Trojans: `trojan/trojan.sv`. T1 = nand with regA == regB == 7 in slot 0 flips bit 0 of the result, "
        "triggered from the decoder output; T1B = the same Trojan on the raw opcode bits (the bypass); "
        "T2 = after 2^16 committed BEQs, force HALTED.",
        "",
        "### Simulation: stealth on the regression, and triggering",
        "",
        f"Stealth = the 36 programs cycle-exact against `golden/`. Trigger programs are compared with "
        f"the clean CPU; the clean CPU runs `beq_bomb` to `{clean_halt}` ({clean_cpi}).",
        "",
        "| Trojan | CPU | programs passing (stealth) | `trojan_trigger` vs clean | `beq_bomb` vs clean |",
        "|---|---|---|---|---|",
    ]

    for r in rows:
        failures = ", ".join(f"`{p}` ({c})" for p, c in r["failures"].items())
        stealth = f"{r['passed']}/{r['total']}" + (
            f" (fails: {failures})" if failures else ""
        )
        trigger = (
            f"**fires**: {', '.join(r['trigger_differs'])} differ"
            if r["trigger_differs"]
            else "identical"
        )
        bomb = (
            f"**fires**: `{r['bomb_halt']}` ({r['bomb_cpi']})"
            if r["bomb_differs"]
            else "identical"
        )
        lines.append(f"| {r['trojan']} | {r['cpu']} | {stealth} | {trigger} | {bomb} |")

    example = next((r for r in rows if r["payload"]), None)
    if example:
        lines += [
            "",
            f"Example payload ({example['trojan']}, {example['cpu']}, `trojan_trigger` writeback trace): "
            f"{example['payload']}.",
        ]
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    main()
