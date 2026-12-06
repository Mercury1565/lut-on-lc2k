"""Run LC2K programs on a compiled CPU simulator and compare the results with golden/."""

from __future__ import annotations

import glob
import os
import subprocess
import tempfile

OUTPUT_EXTENSIONS = ("wb", "fmem", "cpi", "ppln", "out")
# How a run can end. Same classes as scripts/failure_classes.sh.
RESULT_CLASSES = (
    "PASS",
    "halt-wrong",
    "illegal",
    "mem-fault",
    "timeout",
    "aborted",
    "no-output",
)


def run_program(
    simv: str,
    mem: str,
    out_prefix: str,
    key_file: str | None = None,
    timeout: float = 120,
) -> bool:
    """Run one program. Outputs go to <out_prefix>.<ext>. Returns False if the simulator
    crashed or timed out. key_file is loaded as the blob of a chip whose OTP is blank, so
    it is the key the LUTs get; without it the chip is unprogrammed."""
    simv = os.path.abspath(simv)
    command = [
        simv,
        "+NOVCD",
        f"+MEMORY={os.path.abspath(mem)}",
        f"+OUTPUT={os.path.abspath(out_prefix)}",
    ]
    if key_file:
        command.append(f"+BLOB={os.path.abspath(key_file)}")
    try:
        result = subprocess.run(
            command, capture_output=True, timeout=timeout, cwd=os.path.dirname(simv)
        )
    except subprocess.TimeoutExpired:
        return False
    return result.returncode == 0


def read_outputs(out_prefix: str) -> dict:
    """{extension: file contents}, None for a missing file."""
    outputs = {}
    for ext in OUTPUT_EXTENSIONS:
        try:
            with open(f"{out_prefix}.{ext}", "rb") as f:
                outputs[ext] = f.read()
        except FileNotFoundError:
            outputs[ext] = None
    return outputs


def halt_line(outputs: dict) -> str:
    """The '@@@ System halted ...' line of a run, or '' if there is none."""
    text = (outputs["fmem"] or b"").decode(errors="replace")
    return next(
        (line.strip() for line in text.splitlines() if "@@@ System halted" in line), ""
    )


class ProgramRunner:
    """Runs every program that has golden outputs, on one simulator, with a chosen key."""

    def __init__(
        self,
        simv: str,
        mem_dir: str,
        golden_dir: str,
        tmp_dir: str,
        timeout: float = 120,
    ):
        self.simv = simv
        self.tmp_dir = os.path.abspath(tmp_dir)
        self.timeout = timeout
        os.makedirs(self.tmp_dir, exist_ok=True)
        self.programs = sorted(
            os.path.basename(p)[: -len(".fmem")]
            for p in glob.glob(os.path.join(golden_dir, "*.fmem"))
        )
        self.mem = {p: os.path.join(mem_dir, f"{p}.mem") for p in self.programs}
        missing = [p for p, m in self.mem.items() if not os.path.exists(m)]
        if missing:
            raise SystemExit(
                f"missing .mem files (run make assemble_all): {missing[:3]}"
            )
        self.golden = {
            p: read_outputs(os.path.join(golden_dir, p)) for p in self.programs
        }

    def run_all(self, key: int | None, key_bits: int) -> dict:
        """{program: result class}. key=None runs an unprogrammed chip."""
        with tempfile.TemporaryDirectory(prefix="run", dir=self.tmp_dir) as workdir:
            key_file = None
            if key is not None:
                key_file = os.path.join(workdir, "key.hex")
                with open(key_file, "w") as f:
                    f.write(f"{key:0{(key_bits + 3) // 4}x}\n")
            results = {}
            for p in self.programs:
                out_prefix = os.path.join(workdir, p)
                finished = run_program(
                    self.simv, self.mem[p], out_prefix, key_file, self.timeout
                )
                results[p] = self.classify(p, read_outputs(out_prefix), finished)
                for ext in OUTPUT_EXTENSIONS + (
                    "vcd",
                ):  # free disk now: a looping run's .ppln is ~30 MB
                    if os.path.exists(f"{out_prefix}.{ext}"):
                        os.remove(f"{out_prefix}.{ext}")
            return results

    def classify(self, program: str, outputs: dict, finished: bool) -> str:
        if not finished:
            return "aborted"
        if outputs == self.golden[program]:
            return "PASS"
        halt = halt_line(outputs)
        for text, result in (
            ("after", "halt-wrong"),
            ("illegal", "illegal"),
            ("memory error", "mem-fault"),
            ("timeout", "timeout"),
        ):
            if text in halt:
                return result
        return "no-output"
