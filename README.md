# LUT-Lock on VeriSimple2K (LC2K)

This repo applies **LUT-Lock** (see `lut-lock.pdf`) to the EECS 470 VeriSimple2K processor.
LUT-Lock hides chosen logic gates inside blank, key-programmed look-up tables.
- **Plan and analysis:** `docs/LUT_LOCK_WALKTHROUGH.md`
- **Progress log (what was done, how it was verified):** `docs/PROGRESS.md`
- **Project status for Claude:** `.claude/CLAUDE.md`

The processor is a 2-way, 3-stage (IF → ID → COM), synthesizable LC2K pipeline. Source is in `verilog/`.
The testbench, memory model and ISA headers are in `test/`. LC2K test programs are in `programs/`.

## Toolchains

The Makefile works with either toolchain and picks one automatically:

| Role | CAEN / proprietary | Open source (anywhere else) |
|---|---|---|
| Simulation (`SIM`) | VCS | Verilator 5 (`--timing`) |
| Synthesis (`SYNTH`) | Design Compiler (`470synth.tcl`) | Yosys + yosys-slang (`yosys/synth.sh`) |
| Waveforms (`WAVE`) | Verdi | GTKWave |

The proprietary tool is used if it's on `PATH`. Otherwise the open-source one is used.
- Force a choice with e.g. `make SIM=verilator ...` or `make SYNTH=yosys ...`.
- `make tools` prints what was detected.
- After switching simulators, run `make burn`, because `build/simv` is simulator-specific.

### One-time setup (open source)
```bash
scripts/install_oss_tools.sh     # pinned OSS CAD Suite (Linux or macOS build) into ~/tools + Python venv (.venv/, needs Python >= 3.11)
source env.sh                    # optional: puts the tools + venv on PATH in your shell
make tools
```
The Makefile finds `~/tools/oss-cad-suite` by itself (override with `OSS_CAD_SUITE=`), so sourcing `env.sh` is optional for `make`.
It also ignores a stale `VERILATOR_ROOT` in your environment.

### On CAEN
`source env.sh` (it tries `module load vcs verdi synopsys-synth`), then use the same `make` targets.

## Common commands
```bash
make walkthrough.out        # run one program: output/walkthrough.{out,fmem,wb,cpi,ppln,vcd}
make simulate_all           # all programs (add -j12)
make walkthrough.syn        # same, on the fully synthesized netlist (output_syn/)
make walkthrough.hsyn       # RTL cpu.sv + synthesized stages (output_hsyn/)
make walkthrough.verdi      # waveform (Verdi, or GTKWave on the VCD)
make regress                # cycle-exact compare of all programs vs golden/
make regress.syn regress.hsyn
make lint                   # verilator -Wall
make regress.gate           # RTL cpu with gate-level ctrl_id/ctrl_com netlists (output_gate/)
make equiv-gate             # formal proof: each control-block netlist == its RTL
make pytest                 # tools/lutlock tests (netlist model vs Yosys and Verilator)
make traces                 # per-cycle ctrl_id/ctrl_com traces (workload signal probability)
make lock                    # LUT-Lock the control blocks -> build/lock/, results/lock_report.md
make regress.locked          # locked CPU with the correct key (KEY=none or KEY=<file> to try others)
make equiv-locked            # formal proof: locked netlist with the correct key == RTL
make block-metrics          # results/block_metrics.{md,csv}
make check-ctrl             # opcodes may only be interpreted in verilog/decoder.sv
make test-decoder           # exhaustive decoder truth-table check
make clean | burn | nuke
```

## Golden reference
`golden/` holds the outputs (`.wb .fmem .cpi .ppln .out`) of the **unmodified baseline** design
for every program, produced with Verilator. It is committed. `make regress*` compares against it
byte-for-byte, so any change in architectural state *or* cycle timing is reported.
`make golden` refuses to overwrite it unless `FORCE=1`. Only regenerate it from the `baseline` git tag.

Current status: Phases 1–3 done (control refactor; gate-level control blocks; LUT-Lock of `ctrl_id`/`ctrl_com` with a 48-bit key). RTL, hsyn, syn, gate and locked-with-correct-key builds all pass 36/36 (33 course programs + 3 directed tests). With no key or a wrong key the locked CPU fails all 36. Control-block netlists and locked netlists (with the correct key) are formally proven equal to their RTL. Lock: `make traces lock regress.locked equiv-locked`; see `results/lock_report.md` and `docs/PROGRESS.md`.
Golden files for new programs come only from the baseline RTL: `scripts/golden_from_ref.sh phase0 <prog...>`.

## Files
| Path | Purpose |
|---|---|
| `verilog/` | Processor RTL (`cpu.sv`, `stage_{if,id,com}.sv`, `regfile.sv`, `alu.sv`, `sys_defs.svh`) |
| `verilog/decoder.sv`, `ctrl_id.sv`, `ctrl_com.sv` | All control logic, purely combinational: the LUT-Lock targets |
| `test/` | Testbench, memory model, `ISA.svh`/`mem.svh`, pipeline printer (`pipeline_print_dpi.cpp` wraps it for Verilator) |
| `programs/` | LC2K programs (incl. directed tests `illegal_op`, `trojan_trigger`, `ctrl_coverage`) + course assembler; style guide in `Mason_LC2K_Format.txt` |
| `golden/` | Baseline reference outputs |
| `470synth.tcl` / `yosys/synth.sh` | DC / Yosys synthesis scripts (same `MODULE`/`SOURCES`/`CLOCK_PERIOD` env interface) |
| `scripts/` | Toolchain installer, regression comparer, `golden_from_ref.sh`, Python requirements |
| `tools/lc2k_asm.py` | Portable LC2K assembler (the course `.exe` is Linux-only) |
| `verilog/lut.sv`, `key_reg.sv` | Blank LUT (`out = cfg[in]`) and the serial key register (resets to 0) |
| `tools/lutlock/` | LUT-Lock Python tooling: netlist model, metrics, Verilator cross-check, traces, placement (`place.py`), locking/emission (`emit.py`, `lock.py`), CNF/SAT equivalence (`cnf.py`) (+ tests) |
| `yosys/equiv.sh` | Formal RTL-vs-netlist equivalence (Yosys miter + SAT) |
| `results/` | Generated tables (block metrics; later attack results) |
| `env.sh` | Shell environment setup for either toolchain |

## Notes
- Yosys netlists are written as plain Verilog gates and flops, so they simulate without a cell library. DC netlists need the CAEN `lec25dscc25` library, so `SYNTH=dc` requires `SIM=vcs`.
- Yosys timing is reported only as unit-delay logic depth (`ltp`) in `synth/*.rep`. It isn't in ns, because there is no liberty file in this flow yet.
- The golden outputs were produced with Verilator. On CAEN, `make regress` with VCS doubles as a VCS-vs-Verilator cross-check.
