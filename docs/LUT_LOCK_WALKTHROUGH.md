# LUT-Lock on VeriSimple2K (LC2K): strict analysis and implementation walkthrough

> Analysis performed 2026-10-31 against the unmodified VeriSimple2K sources in this directory.

---

## 0. Context

`lut-lock.pdf` proposes **LUT-Lock**: replace a small set of carefully chosen logic gates with
blank 2- or 3-input look-up tables (LUTs). The LUT contents are the secret key, loaded after
fabrication in a trusted lab. Placement rules make SAT attacks slow:
1. stay in logic that feeds few outputs,
2. prefer gates whose output rarely changes (signal probability near 0 or 1),
3. never put a LUT right next to another LUT,
4. stay off timing-critical paths.

The PDF's 5-step plan:
1. write a LUT module and a key register,
2. write a locking tool that works on the gate-level netlist (Yosys),
3. check correctness with Verilator (right key passes, wrong keys fail),
4. measure SAT-attack time against random placement, on ISCAS circuits and on the processor's decoder and ALU,
5. run a Trojan study.

The starting point is the EECS 470 **VeriSimple2K** processor in this directory. This document
covers six things:
- what that machine is and how it behaves today,
- what is broken or missing in the environment,
- exactly what must change,
- the order to do the work in,
- how each claim is demonstrated,
- the risks that could make the results look better than they really are.

---

## 1. Current state of the machine (strict audit)

### 1.1 Microarchitecture

The machine is a 2-wide, in-order, **3-stage** LC2K pipeline (IF → ID → COM). It has no forwarding network. Hazards are handled by issue logic in ID, and the register file forwards internally.

| Stage | File | What it really does |
|---|---|---|
| IF | `verilog/stage_if.sv` (79 lines) | Fetches a 4-word line on memory bus 1 into a line buffer (`if2id_pipe.insts`). It advances `pc` by `insts_dispatched`. It requests the next line only after the current line is fully dispatched (`fully_dispatched`). It redirects on `mispredict`. **`pred_taken` is never set to anything but 0**, so prediction is static not-taken. |
| ID | `verilog/stage_id.sv` (133) | Picks 2 instructions from the line buffer at `line_buf_offset`. **Decode is inline** in a `generate` loop (lines 41–70): `regB_is_dest`, `reads_2_regs`, `accs_mem`, `reads_regA`, `dest_is_dest`, `destReg`. Issue logic (lines 73–98) covers in-pair RAW and WAW, HALT/BEQ/JALR ordering, one memory op per pair, the end-of-line check, and the load stall (`insts_dispatched == 0` while an LW in slot 1 waits). A memory op is always **swizzled** into slot 1 (`swizzle = accs_mem[0]`). The regfile is instantiated here. |
| COM | `verilog/stage_com.sv` (162) | EX, MEM and WB are **all combinational, with no pipeline register**. Contents: the `alu` module (lines 13–31, opcode `case`), branch target and mispredict (56–73), load/store command and address (82–96), commit valids (98–102), exception priority (104–117), write enables (122–135), write-data mux (138–147), redirect select (149–160). |
| RF | `verilog/regfile.sv` | 16×32 registers, 4 read ports, 2 write ports. Same-cycle write→read bypass (this is why no forwarding is needed). Uses `unique if`. |
| Top | `verilog/cpu.sv` | Wires the stages together. The **port list is declared frozen by the course** ("You may modify anything ... except the above interface"). |
| Types | `verilog/sys_defs.svh`, `test/ISA.svh`, `test/mem.svh` | `IF_PACKET`, `ID_PACKET` (carries the raw `opcode` per slot), and `COM_PACKET`. ISA headers are marked "may not modify". |

**Opcode knowledge is spread across both stages.** It is not in one decoder.
- `stage_id.sv` compares opcodes on lines 52–67, 89–90, 97, 116 and 120.
- `stage_com.sv` compares opcodes on lines 24–27, 58, 69, 76–77, 91–95, 100–101, 108–118, 132–137 and 143–147.

This is the single most important structural fact for LUT-Lock. If only a "decoder" is locked
while COM still does `opcode == LC2K_LW` in plain gates, an attacker can read the meaning of each
instruction straight off the COM logic. The lock would protect nothing.

### 1.2 Behavioural facts worth knowing before touching it
- With `cpu.clock` = 40.0, `MEM_LATENCY_IN_CYCLES` = `$rtoi((35-40)/40+0.49999)` = **0**. Memory answers on the negedge, so in practice data arrives the same cycle.
- JALR always counts as a mispredict and always redirects. `regA==regB` → target `pc+1`.
- `ILLEGAL_INST` fires for opcodes > `NAND` (10–15). HALT is detected in COM.
- When `line_buf_offset=3`, `insts[i+line_buf_offset]` with `i=1` indexes past the end of the line (index 4). The result is masked by `valid[1]` (the `(line_buf_offset+1) < 4` term), but it is an X/out-of-range read. Verilator will warn about it. A refactor must keep this masking.
- `wb2rf_pipe.next_pc = 'x` when there is no redirect. This is fine for synthesis, but any equivalence check must treat it as a don't-care.
- The testbench (`test/cpu_test.sv`) stops on `error_status != NO_ERROR` or after 200 000 cycles. It writes `.out/.fmem/.wb/.cpi/.ppln`. The `.ppln` file prints `dbg_ex_opcd`, so the raw opcode must stay in the pipeline for debug.

### 1.3 Environment audit (verified on this machine)

| Item | Status | Consequence |
|---|---|---|
| VCS, Verdi, `dc_shell` | **Not installed** (CAEN-only). The `Makefile` and `LIB` paths point to `/usr/caen/...` | None of the existing `make` targets work locally. |
| Verilator | `verilator` 4.038 (apt). Broken by the env var `VERILATOR_ROOT=/home/sitotaem/Downloads/verilator-5.022`, which does not exist. Works with `env -u VERILATOR_ROOT`. Lint of the RTL passes with width warnings only. | 4.038 has **no `--timing`**, so it cannot run `cpu_test.sv` (`#` delays, the `always #` clock). We need Verilator ≥ 5.006. |
| Yosys / ABC | **Not installed** | Required by the PDF's flow. |
| Icarus 11 | Installed, but **fails** on packed-array port types (`parray_type_t not supported`) | Not usable as a fallback. |
| PySAT | Not installed | Needed for the SAT attack. |
| `programs/assembler-lc2k.exe` | x86-64 ELF that only needs libc, but has **no execute bit** (`Permission denied`) | Needs `chmod +x`. After that it should run locally. |
| Golden outputs | **None in the repo** (`correct_out/` is referenced in `.gitignore` but absent) | Golden outputs must be generated from the *unmodified* RTL before any edit. |
| Git | **Not a git repo** | `git init` and commit a baseline before any change, so "identical to original" can be proven. |
| `470synth.tcl` | **Broken as written**: (a) line 100 has `\ ` (backslash followed by a space), which breaks the `search_path` continuation; (b) `$reset_name` (190–191), `$ddc_file` and `$svsim_file` (218–219) are never defined | DC synthesis would fail even on CAEN. This matters only if CAEN timing numbers are wanted. Otherwise use Yosys. |
| Makefile quirk | A `test:` phony target echoes `SYNTH_STAGES`. The `synth/%.vg: verilog/%.sv` rule assumes file name == module name, but `alu` lives inside `stage_com.sv` | Move `alu` to its own file if it gets synthesized or locked separately. |

### 1.4 Test corpus
33 programs in `programs/*.lc2k`: the spec programs, the walkthroughs, and group submissions (fibonacci, factorial, gcd, combination, branch_storm, reg_coverage, ...). This is a reasonable functional regression. It does **not** exercise illegal opcodes or memory faults. Two directed tests should be added (§5.1).

---

## 2. Threat model and honest limits

Read these before claiming results.

1. **Attacker:** a foundry with the full locked netlist, plus one working (unlocked) chip used as an oracle, with scan access. This is the standard SAT-attack model. Scan access turns flops into pseudo-primary inputs and outputs, so all attacks run on *combinational* blocks.
2. **Small-input blocks fall to brute force.** A per-slot decoder has 4 opcode inputs. An attacker settles it with ≤16 oracle queries regardless of where the LUTs sit. Placement rules **cannot** help a block with a tiny input space. Security numbers must therefore come from blocks with wide inputs: ISCAS c6288/c7552 (to reproduce the paper) and a **consolidated control block** with ~40–60 inputs (§3.2). Report the decoder result honestly as "trivially attackable".
3. **The LC2K ISA is public.** An attacker who wants a working chip can re-implement a decoder from the spec. LUT-Lock on the control logic mostly defeats *understanding and Trojan placement in the existing netlist*. It does much less against a well-resourced pirate. Say so in the write-up.
4. **The raw instruction bits stay visible.** The 128-bit line buffer (`if2id_pipe.insts`) is fed directly from the `mem2proc_data` port. An attacker can trace from the port and attach a Trojan comparator to the raw opcode bits, bypassing the locked decoder entirely. This is why the PDF says "**Mostly**" for targeted Trojans. Show it explicitly in the Trojan study (§6.5) instead of hiding it.
5. **The debug ports (`dbg_ex_opcd`, etc.) leak the opcode.** They are testbench-only and assumed absent in the real chip. Mention it.
6. **Key storage is out of scope.** It is modelled as a scan-loaded register. In a real chip it would be eFuse/OTP/PUF and tamper-proof.

---

## 3. Design decisions (recommended)

### 3.1 Toolchain: local open-source flow
Install **OSS CAD Suite** (bundles Yosys, ABC, Verilator 5.x, and a newer Icarus) under `~/tools/oss-cad-suite`. Remove or fix the stale `VERILATOR_ROOT` export in the shell rc. `pip install python-sat numpy` in a venv. This matches the PDF (Yosys + Verilator) and needs no CAEN. Keep the VCS targets untouched so the project still builds on CAEN.

### 3.2 What to lock: one control block per stage
Refactor so that **all** opcode interpretation lives in two purely combinational modules. These become the lock targets.

- **`ctrl_id`** (new, `verilog/ctrl_id.sv`)
  - *Inputs:* the two selected instructions (opcode, regA, regB, destReg field; 2 × 16 bits), `line_buf_offset`, `if2id_pipe.valid`, `mispredict`, `load_complete`, and the slot-1 `is_load`/`valid` of the instruction currently in EX.
  - *Outputs:* per-slot control bundle `CTRL` (see below), `next valid[1:0]`, `swizzle`, `insts_dispatched`, `stall`.
  - About 45 inputs. It contains the per-slot decoder (`decoder` submodule, which the PDF names as a target) and the issue logic.
- **`ctrl_com`** (new, `verilog/ctrl_com.sv`)
  - *Inputs:* the per-slot `CTRL` bundles, `valid[1:0]`, `pred_taken`, `eq[1:0]`, `regA==regB` for JALR, `mem2proc_valid[0]`, an address-match bit, and an address-fault bit.
  - *Outputs:* `ls2mem_command`, `load_complete`, commit `valid[2:0]`, `wr_en[1:0]`, write-data mux selects, mispredict and redirect-select, `error_status`.
- **Datapath stays plain:** adders, the regfile, the address and target arithmetic, and the line-buffer mux. The ALU's operation select comes from `CTRL.alu_op`, so `alu` no longer sees the opcode. ALU **bit-slices** are an optional later target (§7). The adder carry chain is the critical path, so the timing rule excludes it anyway.

`CTRL` bundle, added to `sys_defs.svh`:
```systemverilog
typedef enum logic [1:0] { ALU_ADD, ALU_NOR, ALU_NAND, ALU_ADDOFF } ALU_OP;
typedef struct packed {
  logic reads_regA, reads_regB, writes_reg, dest_is_regB;
  logic is_load, is_store, is_beq, is_jalr, is_halt, is_illegal;
  ALU_OP alu_op;
} CTRL;
```
`ID_PACKET` gains `CTRL [1:0] ctrl`. `opcode` stays in it **only** for the debug outputs and `.ppln`. A lint rule checks that no logic outside `ctrl_id`/`ctrl_com`/`decoder` compares against `LC2K_*` (§5.2).

### 3.3 Key delivery
- **`key_reg`** (new, `verilog/key_reg.sv`): a `KEY_BITS`-wide shift register with ports `key_shift_en` and `key_si`, clocked by `clock` and reset to all zeros (never to the key).
- **`cpu.sv` interface:** add 2 ports, `key_shift_en` and `key_si`. This knowingly breaks the course's frozen interface. It is a new project, not a lab submission, and it is the honest model of a post-fab programming port. An alternative that keeps `cpu` frozen is a `cpu_locked` wrapper, but the key still has to reach modules inside the stages, so the ports have to exist somewhere. Adding them to `cpu` is simplest.
- **Testbench:** `+KEY=<file>` (hex, `$readmemh`). During reset, shift the key in MSB-first, one bit per cycle, before deasserting reset. No `+KEY` gives an all-zero key, which models an unprogrammed chip.
- The key is sliced by `` `define``s generated by the locking tool (`build/lock/key_layout.svh`): `KEY_ID_LO/HI` and `KEY_COM_LO/HI`.

### 3.4 Which netlist is simulated (reuse the existing "hsyn" idea)
The Makefile already has a **half-synthesis** flow: RTL `cpu.sv` plus synthesized stage netlists. Mirror that pattern:
- `ctrl_id.sv` and `ctrl_com.sv` keep an `` `ifdef LOCKED`` branch that instantiates `ctrl_id_locked` / `ctrl_com_locked`, the netlists emitted by the tool. Otherwise they use the RTL body.
- Three simulation builds, all from the same testbench:
  - `vsim` (RTL),
  - `vsim.gate` (unlocked Yosys netlist of the two ctrl blocks; proves the synthesis step itself is correct),
  - `vsim.locked` (locked netlist plus key register).

### 3.5 LUT primitive
```systemverilog
module lut #(parameter N = 2) (input [N-1:0] in, input [(1<<N)-1:0] cfg, output out);
  assign out = cfg[in];
endmodule
```
Bit order: `cfg[{c,b,a}]`, where `a` is the gate's first input pin in the Yosys netlist. The same order **must** be used in the `.bench` mux encoding and in the key file. A unit test enforces this (§5.3).

The locked netlist must **never** be re-synthesized with the key as a constant. Constant propagation would collapse the LUTs back to gates. In the locked builds the key always comes from `key_reg`.

---

## 4. Exact change list

| # | File | Change |
|---|---|---|
| 1 | `docs/LUT_LOCK_WALKTHROUGH.md` | **New.** This document. |
| 2 | `programs/assembler-lc2k.exe` | `chmod +x`. |
| 3 | repo | `git init`. Commit the pristine baseline and tag it `baseline`. |
| 4 | `Makefile` | Add a Verilator 5 section that leaves the VCS section alone: `VERILATOR = verilator --binary --timing -j 0 -Wno-WIDTH... +incdir+verilog +incdir+test -DCLOCK_PERIOD=$(file < cpu.clock)`. Targets: `build/vsim`, `build/vsim.gate`, `build/vsim.locked`; `%.vout` / `%.gout` / `%.lout` run targets writing to `output_v/`, `output_g/`, `output_l/`; `golden` (runs the baseline over all programs into `golden/`, **committed**); `regress[.gate/.locked]` (diffs `.wb .fmem .cpi .ppln` against `golden/`); `lock`, `wrongkey`, `attack`, `demo`. |
| 5 | `test/cpu_test.sv` | Verilator compatibility: make `$dumpvars` conditional on `+VCD`. Clock uses `#(\`CLOCK_PERIOD/2.0)`, which `--timing` handles. Add the `+KEY` load loop. Drive `key_shift_en`/`key_si` into `cpu`. Allow the DPI print in Verilator (`pipeline_print.c` compiles as-is). |
| 6 | `verilog/sys_defs.svh` | Add `ALU_OP` and `CTRL`. `ID_PACKET` gets `CTRL [1:0] ctrl`. |
| 7 | `verilog/decoder.sv` | **New.** opcode → `CTRL` (the logic currently in `stage_id.sv:49–69` plus COM's `wr_en` list, illegal-opcode, and HALT tests). |
| 8 | `verilog/ctrl_id.sv` | **New.** 2× `decoder` plus the issue logic moved from `stage_id.sv:72–98` (RAW, WAW, valid[1] conditions, swizzle, insts_dispatched, EX load-stall), using `CTRL` bits instead of opcodes. Has an `` `ifdef LOCKED`` body. |
| 9 | `verilog/stage_id.sv` | Keep the instruction select, regfile, and pipeline register. Call `ctrl_id`. The pipeline-register enable uses `ctrl_id`'s `stall`. The swizzle also swaps `ctrl`. |
| 10 | `verilog/ctrl_com.sv` | **New.** Logic moved from `stage_com.sv:66–72` (mispredict), 82–85 (command), 89–102 (load_complete, commit valids), 104–117 (exceptions), 122–135 (wr_en), and 138–160 (write-data select, redirect select), driven by `CTRL`. |
| 11 | `verilog/alu.sv` | **New.** `alu` moved out of `stage_com.sv`. Takes `ALU_OP` instead of `LC2K_OPCODE`. |
| 12 | `verilog/stage_com.sv` | Datapath only: ALUs, branch-target adders, address, `load_data`, write-data muxes. Control comes from `ctrl_com`. |
| 13 | `verilog/lut.sv`, `verilog/key_reg.sv` | **New.** See §3.3 and §3.5. |
| 14 | `verilog/cpu.sv` | Instantiate `key_reg` and route the key slices into `id_stage`/`com_stage`. Add the 2 key ports. |
| 15 | `yosys/synth_block.ys` | **New.** `read_verilog -sv -D...`; `hierarchy -top $TOP`; `synth -flatten -top $TOP`; `abc -g AND,NAND,OR,NOR,XOR,XNOR,ANDNOT,ORNOT,MUX`; `opt_clean`; `write_json`; `write_verilog -noattr`. Run per block (`ctrl_id`, `ctrl_com`, `decoder`). |
| 16 | `tools/lutlock/` | **New Python package** (§5.4): `netlist.py` (Yosys-JSON → gate DAG), `metrics.py` (PO-cone size, signal probability, depth/slack), `place.py` (`lutlock` and `random` strategies), `emit.py` (locked Verilog, `.bench` with LUT-as-mux, `key.hex`, `key_layout.svh`), `sim.py` (bit-parallel numpy evaluator), `equiv.py` (PySAT miter), `attack.py` (SAT attack, Subramanyan et al. 2015), `cli.py`. |
| 17 | `tools/traces/` | Script that runs Verilator with `+VCD` over all 33 programs, samples the `ctrl_id`/`ctrl_com` input vectors, and writes `.npz` files. This drives workload-based signal probability. |
| 18 | `benchmarks/iscas85/` | `c6288.bench`, `c7552.bench` (public ISCAS-85; also c432/c880 for quick tests). |
| 19 | `programs/` | Add `illegal_op.lc2k` (hand-assembled `.mem` with opcode 0xA) and `trojan_trigger.lc2k` (§6.5). |
| 20 | `trojans/` | RTL Trojan variants under `` `ifdef TROJAN_T1/T2`` (patches to copies of the stage files, built by `make vsim.trojanN`). |

---

## 5. Implementation order (each phase has a hard exit gate)

### Phase 0: Environment and baseline (exit: golden/ committed, 33/33 programs halt)
1. Install OSS CAD Suite and fix `VERILATOR_ROOT`. Install PySAT and numpy in a venv. Run `chmod +x` on the assembler. Run `git init` and commit.
2. Add the Verilator targets (change #4) and the minimal testbench compatibility edits (change #5 without the key part).
3. `make golden`. Every program must end in `HALTED` (not timeout). Inspect any timeout by hand. Commit `golden/`.
4. If CAEN is available, cross-check 3 programs' `.wb/.fmem` against VCS. This proves Verilator gives the same results as the official simulator.

### Phase 1: Control refactor, no locking (exit: `make regress` bit-identical, including `.ppln` and `.cpi`)
**Done 2026-11-09** (see `docs/PROGRESS.md`).
5. Changes #6–#12. The refactor must be **cycle-exact**: same CPI and identical `.ppln`.
6. **Lint gate:** `grep -nE 'LC2K_(ADD|NOR|LW|SW|BEQ|JALR|HALT|NOOP|ADDI|NAND)' verilog/*.sv` must match only `decoder.sv` (plus the debug-only opcode passthrough). Make it a `make check-ctrl` target.
7. Add the 2 directed tests (#19). Regenerate their golden outputs from the **baseline tag** (`git worktree` on `baseline`), not from the refactored design.

### Phase 2: Gate-level drop-in (exit: `make regress.gate` bit-identical)
**Done 2026-11-09** (see `docs/PROGRESS.md`). The build is `build/gate.simv`. `yosys/synth.sh` replaced `synth_block.ys`. Formal `make equiv-gate` was added.
8. `yosys/synth_block.ys` for `ctrl_id` and `ctrl_com`. The `vsim.gate` build swaps in the netlists.
9. Record baseline metrics for each block: gate count by type, logic depth, #PI, #PO. These become the overhead denominators.

### Phase 3: LUT/key hardware and locking tool (exit: correct key → regress.locked bit-identical; formal equivalence proven)
10. Changes #13–#14 and the testbench key loader.
11. `tools/lutlock`:
    - **Candidates:** 2-input gates (AND/NAND/OR/NOR/XOR/XNOR/ANDNOT/ORNOT) → LUT2. MUX → LUT3. Skip NOT/BUF.
    - **Rule 1 (few outputs):** for each PO, compute its transitive fan-in cone. Pick POs in ascending order of cone size (matching the paper). For each gate, `po_reach` = number of POs it reaches. Prefer small `po_reach`.
    - **Rule 2 (rarely changing):** `p1` = signal probability.
      - Processor blocks: from **workload traces** (#17).
      - ISCAS: from 2¹⁶ random vectors.
      - Score `|p1-0.5|`; higher is better. Random vectors make `is_halt` look like p=1/16, while the real rate is near 0. That is exactly why traces are used for the CPU.
    - **Rule 3 (no LUT next to LUT):** forbid any candidate whose immediate fan-in or fan-out gate is already a LUT. This guarantees at least one plain gate between LUTs.
    - **Rule 4 (timing):** unit-delay STA, with a LUT2 costed as 2 levels and a LUT3 as 3. Reject a gate if `slack < Δ`, where Δ is a CLI parameter (default: keep the block's max depth unchanged). Report the depth before and after.
    - **Selection:** greedy over POs in ascending cone size, taking the top-scored legal gates in each cone, until N LUTs are placed. `random` strategy = same N, uniform over candidates. It ignores rules 1, 2 and 4 but keeps rule 3 off, as in the paper's comparison.
    - **Emit:** locked Verilog (`lut` instances with `cfg = key[hi:lo]`), `key.hex` (the correct truth tables), `key_layout.svh`, and `.bench`, where each LUT2 is 3 `MUX` lines over key inputs `keyinput<k>` (the format used by Subramanyan's tool and NEOS).
12. **Formal gate:** a PySAT miter of locked(correct key) vs the original block netlist must be UNSAT. Use Yosys `equiv_*` as a second opinion. Treat `next_pc='x` as don't-care (masked by `mispredict`).
13. **Unit tests (pytest):** LUT bit-order round trip (Verilog sim == numpy sim == bench); every LUT's correct cfg equals the replaced gate's truth table; placement never violates rule 3.

### Phase 4: Security evaluation (exit: tables and plots in `results/`)
14. **SAT attack (`attack.py`):** the standard DIP loop. Solver: CaDiCaL via PySAT. Oracle: simulate the original netlist. Log DIP count, wall time and memory. Verify the recovered key with the miter (it must be functionally equivalent, not bit-equal; equivalent keys are expected, see rule 3's rationale). Cross-check a few runs against Subramanyan's public `sld` tool on the `.bench` files.
15. **Experiment grid:** circuits {c6288, c7552, ctrl_id, ctrl_com, decoder} × LUT share {1%, 2%, 3%, 5%} plus a fixed {10, 20, 40} LUTs × strategy {random, lutlock} × 5 seeds. Timeout 3 h (10 800 s, matching the paper's ~11 000 s). Run in parallel over the 12 cores.
16. **Expected outcome to state up front:**
    - c6288/c7552 should reproduce the *shape* of the paper's table: LUT-Lock ≫ random, with roughly exponential growth.
    - `decoder` falls in ≤16 DIPs whatever the placement (§2.2).
    - `ctrl_id`/`ctrl_com` sit in between. Their numbers are the honest processor result.

### Phase 5: Wrong-key behaviour and Trojan study (exit: §6 demos run from `make demo`)
17. Wrong-key sweep, corruptibility measurement, and the Trojan experiments (§6.4, §6.5).

---

## 6. How it is demonstrated

### 6.1 Correctness ladder (each rung bit-identical to `golden/` on all 36 programs (33 + `illegal_op`, `trojan_trigger`, `ctrl_coverage`): `.wb`, `.fmem`, `.cpi`, `.ppln`)
`baseline RTL` → `refactored RTL` → `gate-level ctrl blocks` → `locked + correct key`.

Because the comparison is cycle-exact, any accidental behaviour change shows up. Locking adds no cycles, only combinational delay.

### 6.2 Formal proof
A miter UNSAT result for locked(correct key) ≡ original, per block. This is stronger than simulation and costs seconds.

### 6.3 Unprogrammed chip
No `+KEY` (all-zero key) → expect immediate failure: every LUT outputs 0. Record the failure class (timeout / illegal / wrong memory).

### 6.4 Wrong keys: quantify, don't just assert
- **1000 uniformly random keys:** % of programs failing, failure class histogram, and output Hamming distance on the block from 64k random vectors.
- **Single-LUT-wrong keys** (for each LUT, each of its 15 or 255 wrong configs): which ones still pass all programs?
  - Some will be **functionally equivalent**. Confirm with the miter. Those are not failures.
  - Others pass because the test programs never excite them. This is the **corruptibility vs SAT-resistance tension** the PDF itself names under "approximate attack". Report the fraction of wrong single-LUT keys that survive the whole regression.
- **Present as:** a table plus `make wrongkey` output, e.g. `random keys: 1000/1000 fail ≥1 program; single-LUT wrong: X% caught by regression, Y% equivalent, Z% silent`.

### 6.5 Trojan study
- **T1 (targeted, rare trigger):** when slot 0 is `nand` with `regA==regB==7`, flip bit 0 of `write_data[0]`.
- **T2 (time bomb):** after 2¹⁶ committed BEQs, force `HALTED`.
- **On the unlocked design:** all 33 regression programs still pass (stealth). `trojan_trigger.lc2k` exposes T1, and a long loop exposes T2.
- **Attacker with only the locked netlist:** script `tools/lutlock/trojan_probe.py` searches the netlist for a net computing `is_nand` (or `is_beq & commit`) **for every key**, using SAT. A net matching for one random key is not enough. Report:
  - unlocked netlist: ≥1 matching net (the decoder output),
  - locked netlist: 0 key-independent matches inside the control cone.
- **The bypass, shown honestly:** the same script finds `insts[*][31:28]` (the line-buffer opcode bits traced from `mem2proc_data`) as key-independent. A Trojan built on its own comparator there still works. This is the "Mostly" in the PDF, demonstrated with evidence.

### 6.6 Overhead
Per block, before and after: cell count (with LUT2 ≈ 3 MUX2-equivalents and LUT3 ≈ 7 for area), unit-delay depth, key bits. Optional: Yosys `sta` with a liberty file (e.g. the open sky130 library from OSS CAD Suite) for ns figures.

### 6.7 One-command demo
`make demo` runs:
- the regression with the correct key (PASS 36/36),
- no key (FAIL),
- 3 random keys (FAIL plus the failure class),
- the formal check (UNSAT),
- one SAT attack on `ctrl_id` (lutlock vs random, 20 LUTs, 10-min cap).

It prints a summary table. The full grid is `make attack` (hours).

---

## 7. Optional extensions (only after Phase 5)
- **ALU logic-op slices / alu_op mux as a third lock target:** the PDF names "ALU control"; with this refactor it is already inside `decoder`.
- **Scan-cut whole-core netlist:** Yosys on the full `cpu`, with flops replaced by PI/PO pairs. Then rule 1 ("few outputs") matters most, and the attack is much bigger. This is the most realistic processor-scale security number.
- **FPGA angle:** map the locked netlist to an FPGA LUT fabric (the PDF's bitstream threat). Out of scope for now.

---

## 8. Risks and gotchas checklist
(Ticked items are done; the evidence is in `docs/PROGRESS.md`.)
- [x] Golden outputs generated **before** any edit, from the tagged baseline.
- [x] Refactor is cycle-exact (`.ppln` diff empty), not just architecturally equal.
- [x] No opcode compare outside `decoder` (`make check-ctrl`).
- [ ] LUT bit order identical across Verilog, numpy and `.bench` (unit test).
- [ ] Locked netlist is never synthesized with a constant key.
- [ ] `key_reg` resets to 0, never to the key.
- [ ] Signal probability for the CPU comes from workload traces, not uniform vectors.
- [ ] A SAT attack "success" is checked by equivalence, not key equality.
- [ ] Decoder-only security numbers are not presented as meaningful (4 inputs).
- [ ] The raw instruction-bit bypass is reported, not omitted.
- [ ] Timeouts (200k cycles) in wrong-key runs are classified as failures, not crashes.
- [ ] `470synth.tcl` defects are fixed (or noted) if CAEN DC numbers are ever wanted.

## 9. Verification summary (what "done" means)
1. `make golden && make regress && make regress.gate && make regress.locked KEY=build/lock/key.hex`: all pass with empty diffs.
2. `make check-ctrl` passes. `pytest tools/` passes.
3. `python -m lutlock.equiv` → UNSAT for each locked block.
4. `make wrongkey` produces the §6.4 table. `make attack` produces `results/attack_times.csv` and a plot comparing random vs lutlock per circuit.
5. `make trojan` shows T1/T2 stealth on the regression, triggering on the directed tests, and the probe results on the locked netlist.
