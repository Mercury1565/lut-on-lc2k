# Project: LUT-Lock on the VeriSimple2K (LC2K) processor

## Objective (from `lut-lock.pdf`)
Protect a chip design from an untrusted foundry. The foundry can overproduce, clone, reverse-engineer,
or plant hardware Trojans. **LUT-Lock** replaces a small number of carefully chosen gates with blank
2- or 3-input LUTs. The LUT contents are the secret key, loaded post-fabrication in a trusted lab.

Plain XOR key gates fall to the SAT attack, and point-function locks fall to approximate and removal attacks. LUT-Lock instead hides the real logic, so there is no add-on block to cut out. Its strength comes from **where the LUTs are placed**:
1. In logic that feeds as few outputs as possible.
2. On gates whose output is almost always 0 or almost always 1 (signal probability far from 0.5).
3. Never a LUT directly next to another LUT (keep ≥1 plain gate between them).
4. Off timing-critical paths.

For a processor, the targets are the **instruction decoder, ALU control, and branch logic**.

### Project steps (PDF §5)
1. Verilog: a blank LUT module and a key register loaded at start-up.
2. A locking tool: read the Yosys gate-level netlist, apply the placement rules, swap gates for LUTs, emit the correct key.
3. Correctness with Verilator: the correct key runs every LC2K program exactly like the original, and wrong keys fail.
4. Security: SAT-attack time, LUT-Lock vs random placement, on ISCAS-85 (c6288, c7552) and on the processor's control logic.
5. Trojan study: Trojans on the unlocked CPU, and what an attacker holding only the locked netlist can and cannot do.

## Current status (as of 2026-11-01)
- **Phase 0 (environment + baseline) DONE.** Phases 1+ (control refactor, locking) NOT started. Follow **`docs/LUT_LOCK_WALKTHROUGH.md`** phase by phase.
- Git repo on `main`. Tag `baseline` = the pristine course starter. Course-only files (`submit`, `tcl_reference.tcl`) were removed after that tag.
- `golden/` holds the reference outputs of the baseline RTL (33 programs, all halt normally). RTL, hsyn and syn (Yosys) builds all pass `make regress*` 33/33, cycle-exact.
- Source RTL in `verilog/` is still the **unmodified** VeriSimple2K starter: 2-wide, 3-stage IF→ID→COM.

## Key facts to keep in mind
- **Opcode decoding is scattered** across `stage_id.sv` and `stage_com.sv`. Before locking, refactor so that all opcode interpretation lives in `decoder`/`ctrl_id`/`ctrl_com` and a `CTRL` bundle is carried in `ID_PACKET`. The refactor must be **cycle-exact**: `.wb`, `.fmem`, `.cpi` and `.ppln` must all be identical to golden.
- Every design change must keep `make regress` (and later `regress.syn`) at 33/33 against `golden/`.
- Security caveats to report honestly, not hide:
  - A 4-input decoder is brute-forceable whatever the placement.
  - The LC2K ISA is public.
  - The raw instruction bits in the IF line buffer let a Trojan bypass the locked decoder.
- The locked netlist must never be synthesized with the key as a constant. `key_reg` resets to 0.
- LUT config bit order `cfg[{c,b,a}]` must match across the Verilog, Python simulator, `.bench` file and key file.

## Environment / how to run
- One Makefile, two toolchains, auto-detected: `SIM=vcs|verilator`, `SYNTH=dc|yosys`, `WAVE=verdi|gtkwave`. Proprietary tools win if they are on PATH (CAEN). `make tools` shows the choice. Run `make burn` after switching SIM.
- Open-source tools: OSS CAD Suite (pinned 2026-10-14) at `~/tools/oss-cad-suite` (Verilator 5.053, Yosys 0.70 + yosys-slang plugin, GTKWave). Python venv at `.venv/` (python-sat, numpy, pytest). Reinstall with `scripts/install_oss_tools.sh`.
- The Makefile puts OSS on PATH and unexports the stale `VERILATOR_ROOT` itself. `source env.sh` is only needed for interactive shell use (it also activates the venv).
- Key commands: `make <prog>.out|.syn|.hsyn`, `make -j12 regress|regress.syn|regress.hsyn`, `make <prog>.verdi` (GTKWave fallback), `make lint`, `make synth/<module>.vg`.
- Yosys flow: `yosys/synth.tcl` (same env interface as `470synth.tcl`). Gate set AND/NAND/OR/NOR/XOR/XNOR/ANDNOT/ORNOT/MUX. Writes `synth/<m>.vg` (plain Verilog, no cell lib needed), `synth/<m>.json` (input for the lutlock tool), and `synth/<m>.rep` (stat + unit-delay depth). Baseline cpu: 7546 cells, depth 85.
- Verilator builds use `test/pipeline_print_dpi.cpp`, which wraps `pipeline_print.c` in extern "C". VCS still uses the `.c` file directly.
- `470synth.tcl` bugs are fixed (continuation; `reset_name`/`ddc_file`/`svsim_file` defined). It is untested since there is no DC here.
- `make golden` refuses to overwrite `golden/` without `FORCE=1`. Only regenerate it from the `baseline` tag.

## Conventions
- `test/ISA.svh` and `test/mem.svh` are course headers. Avoid modifying them.
- Adding the key-load ports (`key_shift_en`, `key_si`) to `cpu` is an intentional, documented change to the frozen interface.
- New tooling goes in `tools/lutlock/` (Python), `yosys/` (scripts), `benchmarks/iscas85/`, and `results/`.
