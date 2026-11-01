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
- **Analysis done, implementation NOT started.** The full audit, design decisions, exact change list, phased plan with exit gates, and demo plan are in **`docs/LUT_LOCK_WALKTHROUGH.md`**. Read it before making changes and follow its phases in order.
- Source tree is still the **unmodified** EECS 470 VeriSimple2K starter: 2-wide, 3-stage IF→ID→COM. Files: `verilog/stage_{if,id,com}.sv`, `regfile.sv`, `cpu.sv`, `sys_defs.svh`. Testbench and headers are in `test/`. 33 programs are in `programs/*.lc2k`.
- Not a git repo yet. There are no golden outputs yet.

## Key facts to keep in mind
- **Opcode decoding is scattered** across `stage_id.sv` and `stage_com.sv`. Before locking, refactor so that all opcode interpretation lives in `decoder`/`ctrl_id`/`ctrl_com` and a `CTRL` bundle is carried in `ID_PACKET`. The refactor must be **cycle-exact**: `.wb`, `.fmem`, `.cpi` and `.ppln` must all be identical to golden.
- Generate **golden outputs from the unmodified RTL first** (Phase 0), and commit a `baseline` tag.
- Security caveats to report honestly, not hide:
  - A 4-input decoder is brute-forceable whatever the placement.
  - The LC2K ISA is public.
  - The raw instruction bits in the IF line buffer let a Trojan bypass the locked decoder.
- The locked netlist must never be synthesized with the key as a constant. `key_reg` resets to 0.
- LUT config bit order `cfg[{c,b,a}]` must match across the Verilog, Python simulator, `.bench` file and key file.

## Environment (this machine)
- VCS, Verdi and `dc_shell` are CAEN-only, so the existing VCS `make` targets don't work here. Leave them intact.
- Planned local flow: **OSS CAD Suite** (Yosys, ABC, Verilator ≥5 with `--timing`), plus a Python venv with `python-sat` and `numpy`. Not installed yet.
- The installed `verilator` 4.038 is broken by a stale `VERILATOR_ROOT` (use `env -u VERILATOR_ROOT`). It is also too old to run `cpu_test.sv`. Icarus 11 can't parse the code.
- `programs/assembler-lc2k.exe` needs `chmod +x`.
- `470synth.tcl` has known bugs (line 100 continuation; undefined `$reset_name`, `$ddc_file`, `$svsim_file`).

## Conventions
- `test/ISA.svh` and `test/mem.svh` are course headers. Avoid modifying them.
- Adding the key-load ports (`key_shift_en`, `key_si`) to `cpu` is an intentional, documented change to the frozen interface.
- New tooling goes in `tools/lutlock/` (Python), `yosys/` (scripts), `benchmarks/iscas85/`, and `results/`.
