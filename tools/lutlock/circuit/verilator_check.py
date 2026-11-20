"""Check the Python simulator against Verilator: same random inputs, outputs must match exactly.

Run: python -m lutlock.circuit.verilator_check   (settings below)
"""

from __future__ import annotations

import os
import random
import shutil
import subprocess
import tempfile

from .netlist import Netlist

# ---- settings ----
JSON = "synth/ctrl_id.json"  # netlist for the Python model
VERILOG = "synth/ctrl_id.vg"  # the same netlist as Verilog, for Verilator
N_VECTORS = 4096


def testbench(nl: Netlist, n: int, module: str) -> str:
    """A testbench that reads n input vectors from in.hex and writes the outputs to out.hex."""
    connections = []
    offset = 0
    for p in nl.ports:
        if p.direction == "input":
            connections.append(
                f".{p.name}(in_vec[{offset + len(p.bits) - 1}:{offset}])"
            )
            offset += len(p.bits)
    offset = 0
    for p in nl.ports:
        if p.direction == "output":
            connections.append(
                f".{p.name}(out_vec[{offset + len(p.bits) - 1}:{offset}])"
            )
            offset += len(p.bits)
    return f"""
module vcheck_tb;
  logic [{nl.n_inputs - 1}:0] in_vec;
  wire  [{nl.n_outputs - 1}:0] out_vec;
  logic [{nl.n_inputs - 1}:0] mem [0:{n - 1}];
  integer f, i;
  {module} dut ({", ".join(connections)});
  initial begin
    $readmemh("in.hex", mem);
    f = $fopen("out.hex", "w");
    for (i = 0; i < {n}; i++) begin
      in_vec = mem[i];
      #1;
      $fwrite(f, "%h\\n", out_vec);
    end
    $fclose(f);
    $finish;
  end
endmodule
"""


def count_mismatches(
    nl: Netlist,
    sources: list[str],
    module: str | None = None,
    n: int = 4096,
    seed: int = 1,
) -> int:
    """Simulate n random vectors in Python and in Verilator (on `sources`, top `module`).
    Returns how many vectors give different outputs."""
    rng = random.Random(seed)
    vectors = [rng.getrandbits(nl.n_inputs) for _ in range(n)]
    python_out = nl.eval_ints(vectors)

    workdir = tempfile.mkdtemp(prefix="vcheck_")
    try:
        with open(os.path.join(workdir, "tb.sv"), "w") as f:
            f.write(testbench(nl, n, module or nl.top))
        with open(os.path.join(workdir, "in.hex"), "w") as f:
            f.writelines(f"{v:0{(nl.n_inputs + 3) // 4}x}\n" for v in vectors)
        build = [
            "verilator",
            "--binary",
            "-Wno-fatal",
            "-Wno-lint",
            "-Wno-style",
            "--timing",
            "--top-module",
            "vcheck_tb",
            "--Mdir",
            "obj",
            "-o",
            "../sim",
            "tb.sv",
        ]
        build += [os.path.abspath(s) for s in sources]
        for command in (build, ["./sim"]):
            result = subprocess.run(
                command, cwd=workdir, capture_output=True, text=True
            )
            if result.returncode != 0:
                raise RuntimeError(
                    f"{command[0]} failed:\n{result.stdout}\n{result.stderr}"
                )
        with open(os.path.join(workdir, "out.hex")) as f:
            verilator_out = [int(line, 16) for line in f if line.strip()]
    finally:
        shutil.rmtree(workdir, ignore_errors=True)
    if len(verilator_out) != n:
        raise RuntimeError(f"expected {n} output vectors, got {len(verilator_out)}")
    return sum(a != b for a, b in zip(python_out, verilator_out))


def main():
    bad = count_mismatches(Netlist.from_yosys_json(JSON), [VERILOG], n=N_VECTORS)
    print(
        f"{N_VECTORS - bad}/{N_VECTORS} vectors agree between Python and Verilator ({JSON})"
    )
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
