# LUT-Lock on LC2K: progress log

This is the running record of what has been done, how it was checked, and how each step serves the goal in `lut-lock.pdf`.
- The plan is in `docs/LUT_LOCK_WALKTHROUGH.md` (§5 lists the phases and their exit gates).
- Newest phase first.

| Phase | What | Status | Commit / tag |
|---|---|---|---|
| 0 | Environment, golden baseline | ✅ done (2026-11-01, Linux) | `phase0` (c138b26) |
| 0b | Port the flow to macOS (arm64) | ✅ done (2026-11-09) | dd88f33 |
| 1 | Control refactor, no locking | ✅ done (2026-11-09) | c58d43f (branch `phase1-ctrl-refactor`) |
| 2 | Gate-level drop-in of the ctrl blocks | ✅ done (2026-11-09) | branch `phase2-gate-dropin` |
| 3 | LUT/key hardware + locking tool | ⏳ next | |
| 4 | SAT-attack security evaluation | not started | |
| 5 | Wrong-key study + Trojans + `make demo` | not started | |

Git tags:
- `baseline` = 1f02519, the pristine course starter.
- `phase0` = c138b26, the same RTL plus the working toolchain. All golden outputs come from the `phase0` RTL.

---

## Phase 2: gate-level drop-in (2026-11-09)

### Goal, and how it serves the PDF
LUT-Lock works on a **gate-level netlist**: the tool swaps chosen gates for LUTs, and the PDF's correctness step requires that the locked chip with the correct key runs every program exactly like the original. Before locking anything, Phase 2 establishes three things:
1. **Synthesis is correct.** The CPU built with the *gate-level* `ctrl_id`/`ctrl_com` netlists in place of their RTL behaves identically on every program, and each netlist is *formally* equal to its RTL.
2. **The Python netlist model is trustworthy.** The locking tool, the SAT-attack oracle (Phase 4) and the wrong-key study (Phase 5) all simulate netlists in Python, so that model is checked against Yosys and Verilator.
3. **The baseline metrics are recorded.** The unlocked numbers are the denominators for Phase 3's overhead table, and the inputs to placement rules 1–4.

When Phase 3 adds LUTs, the only thing that changes is the netlist. The build, the regression, the proof and the simulator are already in place and already shown to work.

### What was built
| Item | What it does |
|---|---|
| `make regress.gate` (`build/gate.simv`, `output_gate/`, `make <prog>.gate`) | RTL CPU with `verilog/ctrl_id.sv`, `ctrl_com.sv` and `decoder.sv` **removed** and `synth/ctrl_id.vg` and `synth/ctrl_com.vg` compiled in. `GATE_BLOCKS` in the Makefile lists the swapped blocks. A VCS variant exists for CAEN but is untested here. |
| `yosys/equiv.sh` + `make equiv-gate` | Formal proof, per block (`decoder`, `ctrl_id`, `ctrl_com`): a miter of RTL vs netlist, proven UNSAT with Yosys `sat`. Phase 3 reuses it with the key tied to the correct value. |
| `tools/lutlock/netlist.py` | Yosys JSON → topologically sorted gate DAG. Bit-parallel numpy simulation, unit-delay levels, fanout, PI/PO bit order (LSB first, port order). `truth_table()` defines the project's LUT bit order `cfg[{c,b,a}]` with `a` as the first pin. |
| `tools/lutlock/metrics.py` + `make block-metrics` | Gate mix, LUT candidates, PI/PO, depth, PO-cone sizes, `po_reach`, random-vector signal probability. Writes `results/block_metrics.{md,csv}`. |
| `tools/lutlock/vcheck.py` | Runs the same random vectors through the Python model and Verilator on the `.vg`; every output must match. |
| `tools/lutlock/tests/test_netlist.py` + `make pytest` | 23 tests: gate semantics and LUT bit order, decoder netlist vs baseline truth table (all 16 opcodes), cell count and depth vs the Yosys report, cone/reach consistency, Python vs Verilator, loop/constant/flop handling. |

The walkthrough planned a separate `yosys/synth_block.ys`. It wasn't needed: `make synth/<block>.vg` with `yosys/synth.sh` already produces exactly that (flat, same gate set, `.vg` + `.json` + `.rep`).

### Verification (exit gate: all must hold; clean build, macOS arm64)
| Check | Command | Result |
|---|---|---|
| Gate-level control in the CPU | `make -j12 regress.gate` | **36/36** byte-identical (`.wb .fmem .cpi .ppln .out`) |
| The gate build really uses the netlists | inspect `build/obj_gate` | 220 references to netlist-internal wires (`_NNN_`) in the compiled model, 0 in the RTL build. `GATE_FILES` contains no `ctrl_*`/`decoder` RTL. |
| Formal RTL ≡ netlist | `make equiv-gate` | decoder, ctrl_id, ctrl_com: **proof succeeded** (miter UNSAT) |
| Proof has teeth | one `&` → `\|` in a copy of `ctrl_com.vg` | `proof did fail`, exit 1 |
| Python model ≡ Verilator | `python -m lutlock.vcheck` | 4096/4096 random vectors agree, all 3 blocks |
| Python model ≡ Yosys | `make pytest` | cell counts and depths identical to `synth/*.rep`. **23/23 tests pass.** |
| Earlier gates still hold | `regress`, `regress.hsyn`, `regress.syn`, `check-ctrl`, `test-decoder` | 36/36 ×3, PASS, 16/16 |

### Baseline metrics (unlocked; `results/block_metrics.md`)
| block | cells | LUT candidates (LUT3) | PI→PO bits | depth | PO cone min/median/max | candidates with `po_reach`=1 | candidates with p1 ≤ .1 or ≥ .9 (uniform) |
|---|---|---|---|---|---|---|---|
| decoder | 23 | 23 (0) | 4→12 | 6 | 2 / 3 / 14 | 8 | 6 |
| ctrl_id | 109 | 107 (9) | 39→38 | 14 | 1 / 5 / 89 | 17 | 21 |
| ctrl_com | 40 | 37 (0) | 33→16 (1 constant) | 10 | 0 / 6 / 25 | 10 | 0 |

Gate mix: AND/ANDNOT/NAND/OR/ORNOT/NOR/XNOR/XOR/MUX, with 2–3 NOTs per block. In the whole CPU (7728 cells), the control logic is ~1.9 % of the gates.

### Findings that shape Phase 3 (stated now, so they aren't discovered late)
- **The blocks are small.** 107 + 37 candidates in total, so the walkthrough's "1–5 % of gates" means only about 1–7 LUTs. Rule 3 (no LUT next to a LUT) limits how many fit at all. The fixed-count grid {10, 20, 40} LUTs is plausible for `ctrl_id` but probably not for `ctrl_com`. Phase 3 must report how many LUTs each block can legally hold.
- **Uniform random vectors say almost nothing about rule 2 for `ctrl_com`.** No candidate is skewed (p1 ≤ 0.1 or ≥ 0.9) under uniform inputs, but real workloads are very skewed (e.g. `addr_fault`, `is_illegal` and `is_halt` are almost never 1). This confirms the walkthrough's plan to compute p1 from workload traces (#17) for the CPU blocks.
- **`ctrl_id` has one dominant cone** (`insts_dispatched` has 89 of the 109 gates in its cone and `valid[1]` has 85; every other output has ≤ 17). Rule 1 ("feeds as few outputs as possible") therefore picks mostly from the small decode cones, which are close to the 4-input decoder that is brute-forceable whatever the placement (walkthrough §2.2). This is the honest reason why processor-control SAT numbers will be modest. The whole-core scan-cut netlist (walkthrough §7) is the route to a processor-scale security result.
- `ctrl_com` has one constant output bit (`commit_valid[2]` = 0). The tool must skip constant POs.

### Deviations from the walkthrough
- `vsim.gate`/`%.gout`/`output_g` are named `build/gate.simv`, `make <prog>.gate` and `output_gate/`, to match the existing `simv`/`hsyn`/`syn` naming. The target is `regress.gate`, as planned.
- No separate `yosys/synth_block.ys` (see above).
- The Phase 3 module list (`tools/lutlock/` #16) is partly started early: `netlist.py`, the metrics part of `metrics.py`, and `vcheck.py`. `place`/`emit`/`equiv`/`attack` remain for Phases 3–4.

---

## Phase 1: control refactor, no locking (2026-11-09)

### Goal, and how it serves the PDF
LUT-Lock replaces chosen gates with key-programmed LUTs. The PDF names the processor targets as **the instruction decoder, ALU control and branch logic**. In the starter, that logic was spread across `stage_id.sv` and `stage_com.sv`, mixed in with the datapath. There was no small, self-contained block to lock, and a gate-level tool could not tell control gates from adder gates.

Phase 1 moves **all** opcode interpretation into three purely combinational modules. Behaviour stays cycle-for-cycle identical. These modules are what Phases 2–5 synthesize, lock, attack and study:

| Block | PDF target | Inputs → outputs | Yosys cells (macOS) | Depth |
|---|---|---|---|---|
| `decoder` | instruction decoder, ALU control | 4 → 12 | 23 | 6 |
| `ctrl_id` (2× decoder + issue) | decoder + hazard/issue control | 39 → 38 | 109 | 14 |
| `ctrl_com` | branch logic, commit/memory/exception control | 33 → 16 | 40 | 10 |

The gate mix is only AND/NAND/OR/NOR/ANDNOT/ORNOT/XOR/XNOR/MUX plus a few NOT. Every gate except NOT is a LUT2/LUT3 candidate for the Phase 3 tool.

The `decoder` row is the one the walkthrough warns about (§2.2). With only 4 inputs, it is brute-forceable whatever the placement. `ctrl_id`/`ctrl_com` are the meaningful processor targets.

### What changed
```
                          ┌──────────── stage_id ─────────────┐        ┌──────────── stage_com ────────────┐
 IF line buffer ──select──▶ opcode,regA,regB,dest ─▶ ctrl_id ─┼─ CTRL ─▶ ctrl_com ─▶ cmd, valids, wr_en, │
                          │      (2× decoder, RAW/WAW,        │  in    │   wd selects, redirect, status    │
                          │       valid, swizzle, stall)      │ID_PKT  │ datapath: alu(alu_op), targets,   │
                          │ regfile, ID/EX register           │        │   addresses, write-data muxes     │
                          └───────────────────────────────────┘        └───────────────────────────────────┘
```
| File | Change |
|---|---|
| `verilog/sys_defs.svh` | New `ALU_OP` enum and 12-bit `CTRL` bundle. `ID_PACKET` gains `CTRL [1:0] ctrl`. `opcode` stays, but only for debug and `.ppln`. |
| `verilog/decoder.sv` | **New.** opcode → `CTRL`. The only file that names LC2K opcodes. |
| `verilog/ctrl_id.sv` | **New.** 2× decoder, dest select, RAW/WAW, `valid[1:0]`, swizzle, `stall`, `insts_dispatched`. Moved from `stage_id.sv`. |
| `verilog/stage_id.sv` | Keeps the instruction select, regfile and ID/EX register. The register enable is now `!stall`, and the swizzle also swaps `ctrl`. |
| `verilog/alu.sv` | **New.** `alu` moved out of `stage_com.sv`. It takes `ALU_OP`, not the opcode. |
| `verilog/ctrl_com.sv` | **New.** Mispredict, redirect select, memory command, load-complete, commit valids, `wr_en`, write-data selects, `error_status`. Moved from `stage_com.sv`. |
| `verilog/stage_com.sv` | Datapath only. The JALR `regA==regB` target select, the address compare and the address-fault compare stay here as datapath. |
| `test/decoder_tb.sv` | **New.** Exhaustive 16-opcode check of `decoder` against the *original* per-opcode lists. |
| `Makefile` | New `make check-ctrl` and `make test-decoder`. `make lint` works with Make 3.81. Per-module synth no longer reads `$<` twice. |

The design has one subtle point: after reset, `id2ex_pipe` is all zeros, which means opcode `ADD` but `ctrl = 0`. That is not `decode(ADD)`. Every consumer is gated by `valid = 0` except two:
- The ALU function. `ALU_ADD` is deliberately encoded as 0, so it still adds.
- The `ls2mem_addr` low bits. `is_store = 0`, the same as before.

So even the debug outputs, such as `dbg_wb_data`, stay identical.

### Verification (exit gate: all must hold)
| Check | Command | Result |
|---|---|---|
| RTL, cycle-exact vs golden | `make -j12 regress` | **36/36** (`.wb .fmem .cpi .ppln .out` byte-identical) |
| Half-synthesized stages | `make -j12 regress.hsyn` | **36/36** |
| Fully synthesized cpu (Yosys) | `make -j12 regress.syn` | **36/36** |
| Opcode containment | `make check-ctrl` | PASS: opcodes appear only in `decoder.sv` |
| Decoder truth table | `make test-decoder` | 16/16. A deliberately broken decoder (LW without `writes_reg`) fails 3/16, so the test has teeth. |
| Lint | `make lint` vs `phase0` | 20 warnings in both. The differences are warnings that moved with the code; there are no new kinds. |
| Independent review | fresh-context agent, expression-by-expression equivalence vs `phase0` | see below |
| Regress has teeth | one byte appended to one `.ppln` | reported as `FAIL gcd_group8_f25: ppln`, exit 1 |

Whole-cpu synthesis (Yosys, macOS):

| | baseline (`phase0`) | Phase 1 |
|---|---|---|
| cells | 7588 | 7728 (+1.8 %) |
| depth | 85 | 82 |

The extra cells are mostly the 2×12 `CTRL` flops added to the ID/EX register, and their muxes. Linux Yosys gave 7546/85 for the baseline. ABC results differ slightly across builds; depth is identical.

### Directed tests added (walkthrough #19)
The golden files are generated from the `phase0` RTL by `scripts/golden_from_ref.sh phase0 <prog…>`, never from the design under test.
- `illegal_op`: opcode 0xA in the instruction stream. It halts with an illegal instruction, after committing the earlier `sw`.
- `trojan_trigger`: `nand 7 7 x` in several alignments. This is the T1 trigger from walkthrough §6.5, and its golden file is the clean behaviour.
- `ctrl_coverage`: the pipeline trace shows it hits all of these:
  - swizzle, load stall, RAW/WAW splits, LW/SW pairing
  - BEQ paired with a swizzled LW, JALR redirect, JALR with rA==rB
  - a slot-1 HALT squashed by a slot-0 mispredict
  - `line_buf_offset==3` single issue
- The corpus is now 36 programs (33 course + 3 directed). The walkthrough planned 35; `ctrl_coverage` is the extra one.

### Deviations from the walkthrough
- The `baseline` tag that `CLAUDE.md` described didn't exist. It was created as `baseline` → 1f02519, plus `phase0` → c138b26.
- `next_pc` is still `'x` when there is no redirect, exactly as in the baseline. Phase 3's formal check must treat it as don't-care.
- `ctrl_com`'s `load_complete` output is only used inside the block. `cpu.sv` still uses `wb2rf_pipe.valid[1]` as the ID-side `load_complete`, unchanged.

### Independent review
A fresh-context agent, with none of the implementer's reasoning, compared `git diff phase0 -- verilog/` against the original expressions. **Verdict: equivalent for every reachable (2-state) state, debug outputs included. No counterexample.** It covered:
- every moved signal: decode lists, dest mux, RAW, WAW, `valid[1]` (including the 32-bit `(line_buf_offset+1) < 4`), stall and enable, `insts_dispatched`, swizzle of `ctrl`, ALU op on all 16 opcodes, `alus[1:0]` port order, targets, mispredict, memory command and address, `load_complete`, commit valids, `error_status` priority, `wr_en`, write-data selects, redirect priority and the `'x` default
- the reset state. `ctrl ≠ decode(opcode)` there only in `reads_regA/B` and `writes_reg`. The first two are never consumed after the register, and `writes_reg` is gated by `valid = 0`.
- invalid slots

Caveat to remember: in a **4-state** simulator (VCS on CAEN), an X opcode in a *valid* slot now resolves through the decoder's `default` to `is_illegal = 1`, where the old `opcode > NAND` took the else branch. This can't happen in Verilator (2-state) or in synthesis. On CAEN it only matters if an uninitialised instruction word is ever issued as valid. If a VCS regress ever differs only on such a program, this is why.

---

## Phase 0b: macOS port of the flow (2026-11-09)
**Why:** Phase 0 was done on the Linux desktop. The Mac is the machine that's always available, so the flow had to run there, and produce identical results, before any RTL change could be trusted.

| Problem on macOS (arm64) | Fix |
|---|---|
| OSS CAD Suite installer hard-coded `linux-x64` | `install_oss_tools.sh` picks the build for the host (`darwin-arm64` here), same pinned date 2026-10-14 |
| `/usr/bin/python3` is 3.9; numpy 2.3.5 needs ≥ 3.11 | installer picks the first of python3.13/3.12/3.11 (Homebrew 3.12 here) |
| `programs/assembler-lc2k.exe` is a Linux x86-64 ELF | `tools/lc2k_asm.py`: a Python port, encoding read from the binary's disassembly. `make ASM=…` selects it, and the default is the `.exe` on Linux x86-64 and the port elsewhere. |
| `$(file < cpu.clock)` needs GNU Make ≥ 4.2 (macOS has 3.81) | `CLOCK_PERIOD := $(shell cat cpu.clock)` |
| macOS Yosys build has no Tcl (`-c` unsupported) | `yosys/synth.sh` passes the same commands via `-p`. It replaces `yosys/synth.tcl`, keeps the same env interface and works on every build. |
| bash 3.2: empty array under `set -u` | `regress.sh` uses `${a[@]+…}` |
| Make 3.81 runs simple recipes without the exported PATH | `make lint` passes `PATH` explicitly |

**Acceptance:** with the *unmodified* RTL on macOS, `regress`, `regress.hsyn` and `regress.syn` were all **33/33 byte-identical** to the Linux golden. This validates Verilator-on-arm64, the Python assembler and the Yosys flow together.

Housekeeping: Make 3.81 ignores `.SHELLFLAGS`, so `pipefail` is only active with a newer make. No current recipe depends on it.

---

## Phase 0: environment and golden baseline (2026-11-01, Linux)
- Dual toolchain (VCS/DC/Verdi or Verilator/Yosys/GTKWave), auto-detected by the Makefile.
- `golden/`: reference outputs of the unmodified design for the 33 course programs. All of them halt normally.
- RTL, hsyn and syn all 33/33. Linux Yosys cpu: 7546 cells, depth 85.

---

## Next: Phase 3 (LUT/key hardware + locking tool)
- Verilog: `verilog/lut.sv` (`out = cfg[in]`, `cfg[{c,b,a}]`), `verilog/key_reg.sv` (shift register, resets to 0), plus the `key_shift_en`/`key_si` ports on `cpu` and the testbench `+KEY=` loader.
- Workload traces (#17) for signal probability on the CPU blocks.
- `tools/lutlock` `place.py` (rules 1–4 and a random strategy), `emit.py` (locked `.vg`, `key.hex`, `key_layout.svh`, `.bench`).
- Exit gates: `regress.locked` 36/36 with the correct key, `equiv` of locked(correct key) vs the original netlist, plus unit tests for bit order and rule 3.
