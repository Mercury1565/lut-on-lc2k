"""Cross-check the Python netlist simulator against Verilator running the .vg netlist.

Random PI vectors go through both, and the PO vectors must match exactly. This ties
the Python model (used by the locking tool, the SAT-attack oracle and the wrong-key
study) to the same netlist the CPU simulates, so a JSON-parsing or gate-semantics
bug can't hide.

Usage: python -m lutlock.vcheck synth/ctrl_id.json synth/ctrl_id.vg [-n 4096]
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile

from .netlist import Netlist


def make_tb(nl: Netlist, n: int, module: str | None = None) -> str:
    ins, outs = nl.port_slices("input"), nl.port_slices("output")
    conns = [f".{p}(in_vec[{o + w - 1}:{o}])" for p, o, w in ins]
    conns += [f".{p}(out_vec[{o + w - 1}:{o}])" for p, o, w in outs]
    return f"""
module vcheck_tb;
  logic [{nl.n_pi - 1}:0] in_vec;
  wire  [{nl.n_po - 1}:0] out_vec;
  logic [{nl.n_pi - 1}:0] mem [0:{n - 1}];
  integer f, i;
  {module or nl.top} dut ({", ".join(conns)});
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


def vcheck(json_path: str, vg_path: str, n: int = 4096, seed: int = 1, workdir: str | None = None) -> int:
    """Returns the number of mismatching vectors (0 = agree). Raises if Verilator fails."""
    return vcheck_netlist(Netlist.from_yosys_json(json_path), [vg_path], n=n, seed=seed, workdir=workdir)


def vcheck_netlist(nl: Netlist, sources: list[str], module: str | None = None, n: int = 4096,
                   seed: int = 1, workdir: str | None = None) -> int:
    """Python model `nl` vs Verilator on `sources` (top `module`, default nl.top), on n
    random vectors over all PIs (including any key port). Returns #mismatches."""
    import random
    rng = random.Random(seed)
    vecs = [rng.getrandbits(nl.n_pi) for _ in range(n)]
    py_out = nl.eval_ints(vecs)

    tmp = workdir or tempfile.mkdtemp(prefix="vcheck_")
    try:
        with open(os.path.join(tmp, "tb.sv"), "w") as f:
            f.write(make_tb(nl, n, module))
        hexw = (nl.n_pi + 3) // 4
        with open(os.path.join(tmp, "in.hex"), "w") as f:
            f.writelines(f"{v:0{hexw}x}\n" for v in vecs)
        cmd = ["verilator", "--binary", "-Wno-fatal", "-Wno-lint", "-Wno-style", "--timing",
               "--top-module", "vcheck_tb", "--Mdir", "obj", "-o", "../sim", "tb.sv"] + \
              [os.path.abspath(x) for x in sources]
        r = subprocess.run(cmd, cwd=tmp, capture_output=True, text=True)
        if r.returncode != 0:
            raise RuntimeError(f"verilator failed:\n{r.stdout}\n{r.stderr}")
        r = subprocess.run(["./sim"], cwd=tmp, capture_output=True, text=True)
        if r.returncode != 0:
            raise RuntimeError(f"simulation failed:\n{r.stdout}\n{r.stderr}")
        with open(os.path.join(tmp, "out.hex")) as f:
            v_out = [int(line, 16) for line in f if line.strip()]
    finally:
        if workdir is None:
            shutil.rmtree(tmp, ignore_errors=True)
    if len(v_out) != n:
        raise RuntimeError(f"expected {n} output vectors, got {len(v_out)}")
    return sum(1 for a, b in zip(py_out, v_out) if a != b)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("json")
    ap.add_argument("vg")
    ap.add_argument("-n", type=int, default=4096)
    a = ap.parse_args(argv)
    bad = vcheck(a.json, a.vg, a.n)
    print(f"vcheck {a.json}: {a.n - bad}/{a.n} vectors agree with Verilator on {a.vg}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
