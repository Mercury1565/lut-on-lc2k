# LUT-Lock on VeriSimple2K (LC2K)

This repo applies **LUT-Lock** (see `lut-lock.pdf`) to the EECS 470 VeriSimple2K processor.
LUT-Lock hides chosen logic gates inside blank, key-programmed look-up tables.
- **Plan and analysis:** `docs/LUT_LOCK_WALKTHROUGH.md`
- **Project status for Claude:** `.claude/CLAUDE.md`

The processor is a 2-way, 3-stage (IF → ID → COM), synthesizable LC2K pipeline. Source is in `verilog/`.
The testbench, memory model and ISA headers are in `test/`. LC2K test programs are in `programs/`.

## Toolchains

The Makefile works with either toolchain and picks one automatically:

| Role | CAEN / proprietary | Open source (anywhere else) |
|---|---|---|
| Simulation (`SIM`) | VCS | Verilator 5 (`--timing`) |
| Synthesis (`SYNTH`) | Design Compiler (`470synth.tcl`) | Yosys + yosys-slang (`yosys/synth.tcl`) |
| Waveforms (`WAVE`) | Verdi | GTKWave |

The proprietary tool is used if it's on `PATH`. Otherwise the open-source one is used.
- Force a choice with e.g. `make SIM=verilator ...` or `make SYNTH=yosys ...`.
- `make tools` prints what was detected.
- After switching simulators, run `make burn`, because `build/simv` is simulator-specific.

### One-time setup (open source)
```bash
scripts/install_oss_tools.sh     # pinned OSS CAD Suite into ~/tools + Python venv (.venv/)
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
make clean | burn | nuke
```

## Golden reference
`golden/` holds the outputs (`.wb .fmem .cpi .ppln .out`) of the **unmodified baseline** design
for every program, produced with Verilator. It is committed. `make regress*` compares against it
byte-for-byte, so any change in architectural state *or* cycle timing is reported.
`make golden` refuses to overwrite it unless `FORCE=1`. Only regenerate it from the `baseline` git tag.

Current status: RTL, half-synthesized (hsyn) and fully synthesized (syn, Yosys) builds all pass 33/33.

## Files
| Path | Purpose |
|---|---|
| `verilog/` | Processor RTL (`cpu.sv`, `stage_{if,id,com}.sv`, `regfile.sv`, `sys_defs.svh`) |
| `test/` | Testbench, memory model, `ISA.svh`/`mem.svh`, pipeline printer (`pipeline_print_dpi.cpp` wraps it for Verilator) |
| `programs/` | LC2K programs + assembler (`assembler-lc2k.exe`); style guide in `Mason_LC2K_Format.txt` |
| `golden/` | Baseline reference outputs |
| `470synth.tcl` / `yosys/synth.tcl` | DC / Yosys synthesis scripts (same `MODULE`/`SOURCES`/`CLOCK_PERIOD` env interface) |
| `scripts/` | Toolchain installer, regression comparer, Python requirements |
| `env.sh` | Shell environment setup for either toolchain |

## Notes
- Yosys netlists are written as plain Verilog gates and flops, so they simulate without a cell library. DC netlists need the CAEN `lec25dscc25` library, so `SYNTH=dc` requires `SIM=vcs`.
- Yosys timing is reported only as unit-delay logic depth (`ltp`) in `synth/*.rep`. It isn't in ns, because there is no liberty file in this flow yet.
- The golden outputs were produced with Verilator. On CAEN, `make regress` with VCS doubles as a VCS-vs-Verilator cross-check.
