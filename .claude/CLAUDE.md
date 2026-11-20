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

## Current status (as of 2026-11-10)
- **Phases 0–5 DONE** (all five PDF steps); optional §7 extensions remain. Work is on `phase4-sat-attack` (stacked: `phase1-ctrl-refactor` → `phase2-gate-dropin` → `phase3-locking` → `phase4-sat-attack`; none merged to `main`). Follow **`docs/LUT_LOCK_WALKTHROUGH.md`** phase by phase.
- Phase 4 results (`results/attack.csv` (the SVG plot was removed); `make attack-summary` prints the table; write-up in `docs/PROGRESS.md`): `lutlock_wide` (fill the widest output cone first) reproduces the PDF's shape on c6288 (random 69→581 s; wide 91 s → 485 s → >3 h at 3 %). On c7552 it pulls ahead only at 5 %. The Phase 3 round-robin `lutlock` and `lutlock_fill` are WEAKER than random. Every CPU block falls in < 0.3 s whatever the placement (report honestly). `make attack` / `make attack-summary` run the grid (resumable). Success = key proven equivalent by `attack/sat_attack.py: verify_key` (hashed miter; a plain miter on c6288 takes > 90 s).
- Phase 5 results (`results/wrongkey.csv`; `make wrongkey` / `make trojan` print their reports, write-up in `docs/PROGRESS.md`): 1000/1000 random keys fail all 36 programs; single-LUT-wrong keys 92.8 % caught / 1.1 % equivalent / 6.1 % silent. Trojans T1/T1B/T2 (`trojan/trojan.sv`, built only with `-DTROJAN`, outside `verilog/`) are stealthy and fire on RTL and on the locked CPU. Netlist probe (`studies/trojan_probe.py`): with the deployed `lutlock_wide` lock, every Trojan signal stays locatable for every key (34/38 ctrl_id outputs); hiding them needs LUTs at capacity, and the raw-opcode bypass (T1B) works whatever the placement. `make wrongkey` (~10 min at 8 jobs), `make trojan` (~2 min). `+NOVCD` skips the VCD in bulk runs.
- **Compute:** SAT-attack grids are heavy. Never run more than 2–4 parallel jobs on the user's Mac (12 jobs pinned it and the user had to kill the run); run long grids on the Linux desktop with `JOBS` ≤ cores − 2 (set at the top of `attack/attack_grid.py` / `studies/wrong_keys.py`). Ask before starting any long run.
- Phase 3: `make traces` → `make lock` (settings `BLOCKS = {"ctrl_id": 8, "ctrl_com": 4}`, `STRATEGY = "lutlock_wide"`, `SEED = 1` at the top of `tools/lutlock/locking/lock_cpu.py`; editing any `tools/lutlock/*/*.py` re-locks on the next make.; `make lock` runs the traces itself) writes `build/lock/` (locked netlists, wrappers, `_ck.v` for proofs only, `.bench`, `key.hex`, `key_layout.svh`, `lock.json`). The tool checks everything (sim + SAT) before writing. `make regress.locked` (36/36 with the correct key; `KEY=none` or `KEY=<file>` → 0/36, classes printed by `scripts/failure_classes.sh`). `make equiv-locked` proves RTL == locked netlist with the correct key. Default lock: 12 LUT2s and 48 key bits, with depth unchanged and 0 adjacent LUTs (even through inverters). The emitted netlists carry no gate-type comments and no cell names (that was a key leak, fixed after review).
- **Plain-language guide to the whole project: `docs/LUT_LOCK_EXPLAINED.md`** (start here; keep it in sync when results change).
- **Progress log: `docs/PROGRESS.md`.** Update it at the end of every phase: goal, how it serves the PDF, changes, verification commands and results, metrics, deviations, next step.
- Tags: `baseline` = 1f02519 (pristine starter), `phase0` = c138b26 (same RTL plus the working flow). Golden outputs only ever come from the `phase0` RTL, via `scripts/golden_from_ref.sh phase0 <prog...>`.
- `golden/` has 36 programs: 33 course programs plus the directed tests `illegal_op`, `trojan_trigger` and `ctrl_coverage`. RTL, hsyn, syn and gate (RTL cpu + gate-level ctrl_id/ctrl_com) all pass `make regress*` 36/36, cycle-exact. `make equiv-gate` formally proves each block netlist equals its RTL.
- RTL: all opcode interpretation is in `verilog/decoder.sv`. `ctrl_id.sv` (ID decode/issue) and `ctrl_com.sv` (commit/branch/memory control) are purely combinational and are the lock targets. `ID_PACKET` carries `CTRL [1:0] ctrl`; `opcode` is kept only for debug and `.ppln`. `alu.sv` takes `ALU_OP` (`ALU_ADD` must stay 0, see the reset note in PROGRESS.md).
- The flow runs on **macOS arm64** (the main machine) as well as Linux. On the Mac, the unmodified RTL reproduced the Linux golden byte-for-byte.

## Key facts to keep in mind
- Opcodes may only be interpreted in `decoder.sv`. `make check-ctrl` enforces this; `make test-decoder` checks the decoder truth table against the baseline lists.
- Every design change must keep `make regress`, `regress.hsyn`, `regress.syn` and `regress.gate` at 36/36 against `golden/` (`.wb .fmem .cpi .ppln .out` byte-identical).
- `next_pc` is `'x` when there is no redirect (as in the baseline). Treat it as don't-care in formal checks.
- Security caveats to report honestly, not hide:
  - A 4-input decoder is brute-forceable whatever the placement.
  - The LC2K ISA is public.
  - The raw instruction bits in the IF line buffer let a Trojan bypass the locked decoder.
- The locked netlist must never be synthesized with the key as a constant. `key_reg` resets to 0.
- LUT config bit order `cfg[{c,b,a}]` must match across the Verilog, Python simulator, `.bench` file and key file.

## Environment / how to run
- One tight Makefile, open-source tools only (Verilator, Yosys, GTKWave; VCS/DC/Verdi support and `470synth.tcl` were removed 2026-11-19). `make tools` prints versions. Make 3.81 picks the FIRST matching pattern rule (not the shortest stem), so `build/trojan_locked_%.simv` must stay above `build/trojan_%.simv` (before 2026-11-19 the Mac's locked Trojan builds were silently the plain RTL CPU).
- Open-source tools: OSS CAD Suite (pinned 2026-10-14) at `~/tools/oss-cad-suite` (Verilator 5.053, Yosys 0.70 + yosys-slang plugin, GTKWave). The installer picks the host build (darwin-arm64 on the Mac). Python venv at `.venv/` (Python ≥ 3.11 is required; the Mac uses Homebrew 3.12; python-sat, numpy, pytest). Reinstall with `scripts/install_oss_tools.sh`.
- Assembler: `ASM` = `programs/assembler-lc2k.exe` on Linux x86-64, otherwise `python3 tools/lc2k_asm.py` (a port that reproduces golden byte-for-byte).
- macOS quirks handled: GNU Make 3.81 (no `$(file <)`, ignores `.SHELLFLAGS`, runs simple recipes without the exported PATH), bash 3.2, Yosys without Tcl.
- The Makefile puts OSS on PATH and unexports the stale `VERILATOR_ROOT` itself. `source env.sh` is only needed for interactive shell use (it also activates the venv).
- Key commands: `make <prog>.out|.syn|.hsyn|.gate|.locked`, `make -j4 regress|regress.syn|regress.hsyn`, `make <prog>.wave` (GTKWave), `make lint`, `make synth/<module>.vg` (e.g. `ctrl_id`, `ctrl_com`, `decoder`), `make check-ctrl`, `make test-decoder`, `make regress.gate` / `<prog>.gate`, `make equiv-gate`, `make pytest`, `make block-metrics` (→ `results/block_metrics.csv`).
- Yosys flow: `yosys/synth.sh` (env interface `MODULE`/`SOURCES`/`CLOCK_PERIOD`; shell, because macOS Yosys has no Tcl). Gate set AND/NAND/OR/NOR/XOR/XNOR/ANDNOT/ORNOT/MUX. Writes `synth/<m>.vg` (plain Verilog, no cell lib needed), `synth/<m>.json` (input for the lutlock tool), and `synth/<m>.rep` (stat + unit-delay depth). Baseline cpu: 7546 cells / depth 85 on Linux, 7588 / 85 on macOS. Phase 1 cpu: 7728 / 82 (macOS). Blocks: decoder 23 cells / depth 6, ctrl_id 109 / 14, ctrl_com 40 / 10.
- Verilator builds use `test/pipeline_print_dpi.cpp`, which wraps `pipeline_print.c` in extern "C".
- There is no `make golden`. Add golden files for new programs only via `scripts/golden_from_ref.sh phase0 <prog...>`.

## Conventions
- `test/ISA.svh` and `test/mem.svh` are course headers. Avoid modifying them.
- Adding the key-load ports (`key_shift_en`, `key_si`) to `cpu` is an intentional, documented change to the frozen interface.
- New tooling goes in `tools/lutlock/` (Python), `yosys/` (scripts), `benchmarks/iscas85/`, and `results/`.
- `tools/lutlock` layout (run a module with `PYTHONPATH=tools .venv/bin/python -m lutlock.<folder>.<module>`):
  - `circuit/`: `netlist.py` (Yosys JSON netlist, bit-parallel sim, `truth_table()` = LUT bit order), `bench.py` (.bench read/write), `cnf.py` (CNF + `equivalent`), `traces.py`, `verilator_check.py` (Python sim vs Verilator).
  - `locking/`: `metrics.py` (cones, reach, p1; `make block-metrics`), `placement.py` (the four rules), `locked_netlist.py` (gates -> LUTs, Verilog writers), `lock_cpu.py` (`make lock`).
  - `attack/`: `sat_attack.py` (one attack, `verify_key`), `attack_grid.py` (`make attack`, `make attack-summary`).
  - `studies/`: `wrong_keys.py` (`make wrongkey`), `trojans.py` (`make trojan`), `trojan_probe.py`, plus helpers `cpu_runs.py` and `deployed_lock.py`.
  - Style: clarity first (plain names, short functions, brief comments, blank lines between steps). No command-line flags: each runnable module has a `# ---- settings ----` block of constants at the top, and the Makefile calls it bare. Never write `.md` files from Python; print summaries to the terminal and keep data in CSV/JSON. PI/PO vectors are LSB-first in port order. Tests are in `tools/lutlock/tests/`.
- Phase 3 facts from the metrics: the blocks are small (ctrl_id 107, ctrl_com 37 LUT candidates); uniform-random p1 is useless for ctrl_com (use workload traces); `ctrl_com.commit_valid[2]` is a constant PO.
