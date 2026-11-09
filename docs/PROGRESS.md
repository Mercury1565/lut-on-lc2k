# LUT-Lock on LC2K: progress log

This is the running record of what has been done, how it was checked, and how each step serves the goal in `lut-lock.pdf`.
- The plan is in `docs/LUT_LOCK_WALKTHROUGH.md` (§5 lists the phases and their exit gates).
- Newest phase first.

| Phase | What | Status | Commit / tag |
|---|---|---|---|
| 0 | Environment, golden baseline | ✅ done (2026-11-01, Linux) | `phase0` (c138b26) |
| 0b | Port the flow to macOS (arm64) | ✅ done (2026-11-09) | dd88f33 |
| 1 | Control refactor, no locking | ✅ done (2026-11-09) | branch `phase1-ctrl-refactor` |
| 2 | Gate-level drop-in of the ctrl blocks | ⏳ next | |
| 3 | LUT/key hardware + locking tool | not started | |
| 4 | SAT-attack security evaluation | not started | |
| 5 | Wrong-key study + Trojans + `make demo` | not started | |

Git tags:
- `baseline` = 1f02519, the pristine course starter.
- `phase0` = c138b26, the same RTL plus the working toolchain. All golden outputs come from the `phase0` RTL.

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

## Next: Phase 2 (gate-level drop-in)
- Synthesize `ctrl_id` and `ctrl_com` (and `decoder`) on their own. This mostly works already (`make synth/ctrl_id.vg`).
- Add a `vsim.gate`-style build that swaps those netlists into the RTL CPU, and require `regress.gate` 36/36.
- Record each block's gate count by type, depth, #PI and #PO (the table above is the first cut). These are the overhead denominators for Phase 3.
