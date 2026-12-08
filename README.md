# LUT-Lock on LC2K

This repo applies **LUT-Lock** to the LC2K processor.
LUT-Lock hides chosen logic gates inside blank, key-programmed look-up tables.
- **System spec, methods, results and implications:** [`SYSTEM_SPEC.md`](SYSTEM_SPEC.md)

The processor is a 2-way, 3-stage (IF → ID → COM), synthesizable LC2K pipeline. Source is in `verilog/`.
The testbench, memory model and ISA headers are in `test/`. LC2K test programs are in `programs/`.

## Toolchain
Verilator 5 (simulation), Yosys + yosys-slang (synthesis, `yosys/synth.sh`), GTKWave (waveforms) and a Python venv.

```bash
scripts/install_oss_tools.sh     # pinned OSS CAD Suite into ~/tools + Python venv (.venv/, Python >= 3.11)
make tools                       # print tool versions
```
The Makefile finds `~/tools/oss-cad-suite` by itself (override with `OSS_CAD_SUITE=`) and ignores a stale `VERILATOR_ROOT`.
`source env.sh` is only needed for interactive shell use.

## Common commands
```bash
make walkthrough.out        # run one program: output/walkthrough.{out,fmem,wb,cpi,ppln,vcd}
make walkthrough.wave       # same, then open the VCD in GTKWave
make walkthrough.syn | .hsyn | .gate | .locked   # same program on the other builds
make regress                # all programs, cycle-exact vs golden/ (add -j4)
make regress.syn regress.hsyn regress.gate
make lint check-ctrl test-decoder test-key-store
make equiv-gate             # formal proof: each control-block netlist == its RTL
make traces lock            # per-cycle control traces, then LUT-Lock ctrl_id/ctrl_com -> build/lock/
make regress.locked         # locked CPU as a provisioned chip: OTP share burned, board blob loaded
                            #   KEY=none: unprogrammed chip; KEY=<file>: that key on a blank-OTP chip
make equiv-locked           # formal proof: locked netlist with the correct key == RTL
make pytest block-metrics
make attack attack-summary  # SAT-attack grid (heavy; settings in tools/lutlock/attack/attack_grid.py)
make scaling scaling-summary  # scaling study: whole CPU (scan-cut), ALU and multiplier sweeps (heavy; tools/lutlock/attack/scaling.py)
make scaling-plot            # slide figure of the scaling study -> results/scaling.png
make area area-plot          # area/depth of every attacked lock by synthesis -> results/area.csv, area.png
make wrongkey trojan        # Phase 5 studies
make clean | burn | nuke    # outputs | + build/ | + synth/ and assembled programs
```

## Golden reference
`golden/` holds the outputs (`.wb .fmem .cpi .ppln .out`) of the **unmodified baseline** design
for every program, produced with Verilator. It is committed. `make regress*` compares against it
byte-for-byte, so any change in architectural state *or* cycle timing is reported.

Current status: control refactor, gate-level control blocks, LUT-Lock of `ctrl_id`/`ctrl_com` with a 48-bit key, and key storage split into an on-chip OTP share and a board blob. RTL, hsyn, syn, gate and locked (provisioned chip) builds all pass 36/36 (33 course programs + 3 directed tests). With no key, a wrong key, or the board blob alone, the locked CPU fails all 36. Control-block netlists and locked netlists (with the correct key) are formally proven equal to their RTL. Lock: `make traces lock regress.locked equiv-locked`; the tool prints its placement summary and writes `build/lock/lock.json`.
Golden files for new programs come only from the baseline RTL: `scripts/golden_from_ref.sh phase0 <prog...>`.

## Files
| Path | Purpose |
|---|---|
| `verilog/` | Processor RTL (`cpu.sv`, `stage_{if,id,com}.sv`, `regfile.sv`, `alu.sv`, `sys_defs.svh`) |
| `verilog/decoder.sv`, `ctrl_id.sv`, `ctrl_com.sv` | All control logic, purely combinational: the LUT-Lock targets |
| `test/` | Testbench, memory model, `ISA.svh`/`mem.svh`, pipeline printer (`pipeline_print_dpi.cpp` wraps it for Verilator), unit testbenches `decoder_tb.sv` and `key_store_tb.sv` |
| `programs/` | LC2K programs (incl. directed tests `illegal_op`, `trojan_trigger`, `ctrl_coverage`) + course assembler; style guide in `Mason_LC2K_Format.txt` |
| `golden/` | Baseline reference outputs |
| `yosys/synth.sh` | Yosys synthesis (`MODULE`/`SOURCES`/`CLOCK_PERIOD` env interface; `PARAMS`, `NAME`, `SCAN_CUT` for the scaling netlists) |
| `benchmarks/` | ISCAS-85 circuits; `scaling/` W-bit ALU and W×W multiplier for the scaling study |
| `scripts/` | Toolchain installer, regression comparer, `golden_from_ref.sh`, Python requirements |
| `tools/lc2k_asm.py` | Portable LC2K assembler (the course `.exe` is Linux-only) |
| `verilog/lut.sv` | Blank LUT (`out = cfg[in]`) |
| `verilog/key_store.sv`, `otp.sv` | Key storage: key = board blob XOR a device share in a write-once OTP; the key register resets to 0 |
| `tools/lutlock/` | LUT-Lock Python tooling: `circuit/` (netlist, CNF, traces), `locking/` (metrics, placement, lock), `attack/` (SAT attack), `studies/` (wrong keys, Trojans), `tests/` |
| `yosys/equiv.sh` | Formal RTL-vs-netlist equivalence (Yosys miter + SAT) |
| `results/` | Generated tables: block metrics, SAT-attack grid, scaling study, area, wrong keys; slide figures `scaling.png`, `area.png` |
| `env.sh` | Interactive shell setup (tools + venv on PATH) |

## Notes
- Yosys netlists are written as plain Verilog gates and flops, so they simulate without a cell library.
- Yosys timing is reported only as unit-delay logic depth (`ltp`) in `synth/*.rep`. It isn't in ns, because there is no liberty file in this flow yet.
