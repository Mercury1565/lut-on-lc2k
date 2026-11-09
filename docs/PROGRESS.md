# LUT-Lock on LC2K: progress log

This is the running record of what has been done, how it was checked, and how each step serves the goal in `lut-lock.pdf`.
- The plan is in `docs/LUT_LOCK_WALKTHROUGH.md` (§5 lists the phases and their exit gates).
- Newest phase first.

| Phase | What | Status | Commit / tag |
|---|---|---|---|
| 0 | Environment, golden baseline | ✅ done (2026-11-01, Linux) | `phase0` (c138b26) |
| 0b | Port the flow to macOS (arm64) | ✅ done (2026-11-09) | dd88f33 |
| 1 | Control refactor, no locking | ✅ done (2026-11-09) | c58d43f (branch `phase1-ctrl-refactor`) |
| 2 | Gate-level drop-in of the ctrl blocks | ✅ done (2026-11-09) | e4dc162 (branch `phase2-gate-dropin`) |
| 3 | LUT/key hardware + locking tool | ✅ done (2026-11-09) | branch `phase3-locking` |
| 4 | SAT-attack security evaluation | 🔶 in progress (attack works; grid not yet run) | branch `phase4-sat-attack` |
| 5 | Wrong-key study + Trojans + `make demo` | not started | |

Git tags:
- `baseline` = 1f02519, the pristine course starter.
- `phase0` = c138b26, the same RTL plus the working toolchain. All golden outputs come from the `phase0` RTL.

---

## Phase 4 (in progress): SAT-attack security evaluation (2026-11-09)

### Goal, and how it serves the PDF
PDF step 4: measure SAT-attack time with LUT-Lock vs random placement, on ISCAS-85 (c6288, c7552) and on the processor's control logic. The PDF's §3.3 table is the target *shape*: random falls in seconds, LUT-Lock grows roughly exponentially.

### Done so far (committed WIP; work continues on the Linux desktop)
| File | What |
|---|---|
| `benchmarks/iscas85/{c17,c432,c880,c6288,c7552}.bench` | Standard ISCAS-85 netlists (downloaded from pld.ttu.ee/~maksim/benchmarks; text only, checked to contain only bench syntax). |
| `tools/lutlock/emit.py` `read_bench` | n-input gates fold into 2-input chains, with NAND/NOR/XNOR kept native on the last stage. c6288 parses to its published 32 PI / 32 PO / 2416 gates. c7552 parses to 4042 2-input gates (3512 in the original, because of multi-input gates). |
| `tools/lutlock/attack.py` | Oracle-guided SAT attack (Subramanyan et al. 2015): miter → DIP → oracle → constrain both keys → repeat; CaDiCaL 1.5.3 via PySAT. Each DIP copy is encoded with **constant propagation** (a LUT with known data inputs becomes one key literal) and **structural hashing** (the two miter copies share all key-independent logic). Success = recovered key **proven equivalent** by an independent miter, not bit-equality. CLI: `python -m lutlock.attack --circuit c6288 --strategy lutlock --n 24`. |
| `tools/lutlock/experiment.py` | Grid runner: one subprocess per attack (killable at timeout, own memory), parallel, resumable CSV; `summary` writes a markdown table. |
| `tools/lutlock/place.py` | New strategies `lutlock_fill` and `lutlock_wide` (see below). The rule-4 timing is now computed once per added LUT (was per candidate). `lutlock` itself is unchanged: `make relock` gives a byte-identical key. |
| `tools/lutlock/tests/test_attack.py` | 15 tests: encoder == simulation for random keys; recovered key correct by **exhaustive brute force** on c17 (independent of SAT); all strategies attacked to an equivalent key on c432/c880; dip-limit reporting; CPU blocks. `make pytest`: **80/80**. |

### Findings so far (pilot, not the final grid)
1. **Structural hashing matters a lot.** Without it, c6288 with 16 random LUTs did not finish in 180 s. With it, the attack takes about 0.15 s, which is consistent with the paper's random baseline (0.6 s at 1 %). The attack is now credible.
2. **The Phase 3 `lutlock` placement is not stronger than random.** Pilot, 180 s cap, before hashing: c880 16/32/64 LUTs: 15/37/55 DIPs vs random 28/57/67. c7552: 13/33/58 vs 28/45/81. It round-robins over the outputs, one LUT per output cone per round, so each LUT sits alone in its cone and is learned independently.
3. **Hypothesis under test:** PDF Fig. 5 concentrates LUTs in *the logic feeding one output (O1)*. New strategies:
   - `lutlock_fill`: fill the smallest output cone with every legal LUT, then the next cone.
   - `lutlock_wide`: same, but start with the output that depends on the most primary inputs. A cone with k inputs is learnable in ≤ 2^k DIPs, so wide cones should resist longer.
4. **CPU blocks:** capacity is small under every strategy: decoder 8–9, ctrl_id 30–31, ctrl_com 13 LUTs. The current 48-bit CPU lock falls in about 14 DIPs / 0.01 s. That's expected, and it is the honest processor result so far.

### Compute note
A 4-strategy pilot at 12 parallel jobs on the 12-core Mac pinned every core and was stopped. Long runs belong on the Linux desktop. Use `--jobs` ≤ cores − 2 there, and keep `--jobs 2`–`4` with short timeouts on the laptop.

### Next steps (on the Linux desktop)
```
git fetch && git checkout phase4-sat-attack
scripts/install_oss_tools.sh                 # if the venv/tools aren't there yet
make synth/ctrl_id.vg synth/ctrl_com.vg synth/decoder.vg && make -j traces && make pytest
# 1) pilot: do fill/wide beat random? (~10 min on 8 jobs)
PYTHONPATH=tools .venv/bin/python -m lutlock.experiment run --csv results/attack_pilot.csv \
    --timeout 300 --jobs 8 --circuits c6288 --luts 24 48 \
    --strategies lutlock lutlock_fill lutlock_wide random --random-seeds 3
PYTHONPATH=tools .venv/bin/python -m lutlock.experiment summary --csv results/attack_pilot.csv --md results/attack_pilot.md
# 2) then the full grid: c6288 at 24 48 72 120 LUTs and c7552 at 35 70 105 175 (the PDF's
#    1/2/3/5 %), the best lutlock variant vs random (5 seeds), plus ctrl_id/ctrl_com/decoder;
#    timeout 10800 s for the PDF comparison (run overnight, resumable), results/attack.csv + summary
```
Then: pick the default CPU strategy from the data (re-lock and re-run `regress.locked` / `equiv-locked` if it changes), add `make attack` / `make attack-summary` targets, tick the §8 item "SAT success checked by equivalence", and write up Phase 4.

---

## Phase 3: LUT/key hardware and the locking tool (2026-11-09)

### Goal, and how it serves the PDF
This phase does what the PDF's steps 1–3 describe:
1. **Verilog:** a blank LUT module, and a key register loaded at start-up.
2. **Locking tool:** read the Yosys netlist, apply the placement rules, swap gates for LUTs, emit the correct key.
3. **Correctness:** the correct key runs every program exactly like the original, and wrong keys fail.

After this phase the processor's control logic is **locked**. Without the key, the netlist a foundry receives shows 12 blank 2-input functions inside `ctrl_id`/`ctrl_com`, and the chip doesn't work.

### What was built
**Hardware (`verilog/`)**
| File | What |
|---|---|
| `lut.sv` | `out = cfg[in]`, `in = {c,b,a}`, so `cfg[{c,b,a}]` with `a` = the replaced gate's first pin. |
| `key_reg.sv` | Serial-in shift register (`key_shift_en`, `key_si`). Reset clears it to **0**, never to the key. Shifting has priority over reset, so the key loads while the core is held in reset. MSB first. |
| `cpu.sv` | **Two new ports**, `key_shift_en` and `key_si`. This is the intended, documented change to the course interface. `key_reg #(KEY_BITS)` feeds `{ctrl_id key, ctrl_com key}` through the stages. |
| `sys_defs.svh` | `KEY_ID_BITS`/`KEY_COM_BITS`/`KEY_BITS`. Locked builds take them from `build/lock/key_layout.svh`; unlocked builds use 1-bit placeholders that nothing reads. |
| `ctrl_id.sv`, `ctrl_com.sv`, `stage_*.sv` | A `key` port threaded through. The RTL ignores it; in locked builds the locked netlist replaces the module and uses it. |
| `test/cpu_test.sv` | `+KEY=<hex>` shifts the key in during reset, ending on the same posedge where the original flow released reset. Cycle counting starts at reset release, so all outputs stay cycle-exact. With no `+KEY`, the key stays 0 (an unprogrammed chip). `-DCTRL_TRACE` writes per-cycle traces of the blocks' inputs and outputs. |

**Tool (`tools/lutlock/`)**
| Module | What |
|---|---|
| `trace.py` | Reads the workload traces (`make traces` → `output_trace/<prog>.ctrl_{id,com}.trace`), packs them as netlist PI vectors, gives workload signal probability p1 per gate, and checks the netlist against the traced outputs. |
| `place.py` | Placement. `lutlock` applies rules 1–4; `random` picks uniformly with no rules (the paper's baseline). Also `capacity()`, the most LUTs the rules allow. |
| `emit.py` | `lock_netlist()` turns a placement into a locked netlist plus the correct key (each LUT's cfg = the replaced gate's truth table). It writes `<b>_locked.v`, the drop-in `<b>.v`, `<b>_ck.v` (correct key tied on, **for proofs only**, never compiled into a CPU build), `<b>.bench` (LUTs as AND/OR/NOT over `keyinput<i>`) and `<b>.key`. It also has a `.bench` reader. |
| `cnf.py` | Tseitin CNF for every gate type, including LUTs; a miter; `equivalent()` via PySAT/CaDiCaL. This is the base the Phase 4 SAT attack builds on. |
| `lock.py` | The `make lock` CLI: place → lock → **verify before writing anything** (sim on 2^14 random vectors + all 100,815 traced cycles; SAT proof for the correct key; the zero key must differ; `.bench` round trip). Then writes `key.hex`, `key_layout.svh`, `lock.json` and `results/lock_report.md`. |

**Make targets:** `traces`, `lock` / `relock` (`LOCK_ID_N`, `LOCK_COM_N`, `LOCK_STRATEGY`, `LOCK_SEED`), `regress.locked` (`KEY=<file>|none`, prints failure classes via `scripts/failure_classes.sh`), `<prog>.locked`, `equiv-locked`.

### Placement rules as implemented (`place.py`)
1. **Few outputs:** PO bits are visited in ascending order of cone size. Inside a cone, gates are ranked by `po_reach`, the number of PO bits a gate feeds, lowest first.
2. **Rarely changing:** tie-break on |p1 − 0.5|, with p1 from **workload traces** (100,815 cycles over 36 programs), not uniform vectors. Uniform vectors find 0 skewed candidates in `ctrl_com`; the workload finds 22 of 37.
3. **No LUT next to a LUT:** a gate is illegal if a gate driving it, or a gate it drives, is already a LUT.
4. **Off the critical path:** unit delay, with LUT2 = 2 and LUT3 = 3. A gate is legal only if the block's depth stays within budget (default: unchanged).

Selection is round-robin over the POs: each visit takes the best legal gate of that PO's cone, until N are placed. Rule 1 ranks ahead of rule 2, which is why some chosen gates have p1 ≈ 0.7 while others are ≈ 0.0001.

### Result: the default lock (`make lock`: 8 LUTs in ctrl_id, 4 in ctrl_com, 48 key bits)
From `results/lock_report.md`:

| block | LUTs (rules allow up to) | key bits | area (MUX2-eq.) | depth | adjacent LUT pairs |
|---|---|---|---|---|---|
| ctrl_id | 8 (31) | 32 | 109 → 125 (+15 %) | 14 → 14 | 0 |
| ctrl_com | 4 (13) | 16 | 40 → 48 (+20 %) | 10 → 10 | 0 |

The random baseline (`make relock LOCK_STRATEGY=random LOCK_SEED=7`) also works end to end (36/36 with its key, both proofs pass), but shows what the rules prevent: one LUT3, one **adjacent LUT pair**, and depth **14 → 16** and **10 → 12**.

### Verification (exit gate; clean tree: `make nuke` + traces → lock → build)
| Check | Command | Result |
|---|---|---|
| Correct key, cycle-exact | `make regress.locked` | **36/36** byte-identical to golden; the log confirms "Loading 48-bit key" |
| Formal: RTL == locked(correct key) | `make equiv-locked` (Yosys) | ctrl_id, ctrl_com **proven**. A mutant with two LUTs' key slices swapped **fails**. |
| Formal, second engine | `lock.py` (PySAT/CaDiCaL miter) | UNSAT for the correct key; the zero key is SAT (differs) |
| Unprogrammed chip | `make regress.locked KEY=none` | **0/36**: 33 memory fault, 3 timeout |
| Random wrong keys | 3 random 48-bit keys | **0/36** each. Key 1: 35 timeout + 1 mem-fault. Key 2: 33 illegal + 2 mem-fault + 1 aborted. Key 3: 36 aborted. |
| Traces are faithful | `trace.check_against_trace` | netlist(traced inputs) == traced outputs on **100,815/100,815** cycles, both blocks |
| Unit tests | `make pytest` | **65/65** (42 new; see below) |
| Earlier gates | `regress` / `.hsyn` / `.syn` / `.gate`, `equiv-gate`, `check-ctrl`, `test-decoder` | all 36/36, 3/3 proven, PASS, 16/16 |
| Lint | `make lint` | 20 warnings, same as `phase0` (a `key_reg` width warning was fixed) |

"aborted" means a wrong key drove the hardware into an illegal state: both slots wrote one register in the same cycle, violating the regfile's `unique if` assertion. The run recipe records it and continues, and it counts as a failure. Each locked run first deletes its old outputs. Before that fix, one wrong-key run was misread as "33 illegal" from stale files.

New tests (`tools/lutlock/tests/test_lock.py`):
- the LUT bit order is identical in the Python model, Verilog `lut.sv` (Verilator) and `.bench`, for LUT2 and LUT3
- LUT(truth table) == gate, for all 9 gate types
- rules 3 and 4 hold for N = 1, 4, 8, 100 on both blocks; capacity is maximal; random placement is seeded
- each LUT's cfg is the replaced gate's truth table
- the correct key is sim- and SAT-equivalent; the zero key and 5 random keys are provably not
- single-bit key errors: some are caught (some are legitimately equivalent, which is why success is judged by equivalence, not key equality)
- the emitted locked Verilog matches the Python model for arbitrary keys (Verilator)
- the netlist reproduces the traced CPU outputs

### Notes and deviations
- **Whole-CPU synthesis (unlocked) moved 7728 → 7299 cells, depth 82 → 83.** The flip-flop count is identical (939). Only ABC's combinational mapping changed (≈ +220 MUX, ≈ −650 AND/NAND/OR/ORNOT), because the elaborated netlist's shape changed with the new ports. `regress.syn` is 36/36, so behaviour is unchanged. It's a synthesis artefact, not a design change.
- There's no VCS (CAEN) variant of `build/locked.simv` yet; Verilator only.
- `make relock` deletes only `build/lock/key.hex` (the tool overwrites the other files). A recursive delete of a Make variable was deliberately avoided.
- Wrong-key behaviour is only sampled here (no key + 3 keys). The systematic study (1000 keys, single-LUT errors, corruptibility) is Phase 5 (walkthrough §6.4).

### Independent review (fresh agent, read-only) and fixes
| Finding | Action |
|---|---|
| **Key leak:** each LUT in `*_locked.v` had a `// replaces a NAND gate` comment and a Yosys-cell-derived instance name. The gate type *is* the LUT's correct config, so the comments spelled out the whole key. | **Fixed.** LUTs are now `lut_<j>` with no comment. New test `test_locked_verilog_does_not_leak_key`. |
| **Rule 3 bypass via an inverter:** LUT → NOT → LUT was accepted (in ctrl_com), but an inverter folds into a LUT for free. | **Fixed.** `place.py` adjacency looks through NOT/BUF chains (`lut_drivers`/`lut_loads`). New test `test_rule3_holds_through_inverters`. ctrl_com capacity moved 12 → 13 because the greedy order changed. |
| **Stale build:** `build/locked.simv` did not depend on the RTL sources. | **Fixed.** It now depends on `$(LOCKED_FILES)`. |
| **Security weakness:** 11 of 12 LUTs drive a block output directly, and 2 read only block inputs. At block level (the SAT-attack model) such a LUT's function is easy to observe. This follows from rule 1 ("few outputs") with no minimum-depth constraint. | **Reported, not changed.** Phase 4 will measure it (SAT attack on the blocks). An "internal-only" variant (LUT not adjacent to a PI or PO) is a candidate experiment. |
| Wrong keys are proven non-equivalent only combinationally. A wrong LUT config that differs only on input combinations the programs never produce (e.g. a gate with workload p1 = 1.0) could still pass 36/36. | **Reported.** The systematic survival rate (§6.4, single-LUT-wrong keys) is part of Phase 5. "Wrong keys fail" above means the sampled keys. |
| OK: key constants appear only in `_ck.v` (proofs only, never in `LOCKED_FILES`); `key_reg` resets to 0; a missing/absent key cannot act as the correct one; bit order consistent on a concrete LUT; CNF clauses brute-force correct for all gate types, LUT2 and LUT3; all 48 single-bit key flips are non-equivalent. | — |

**Lab-side files contain the key:** `build/lock/{key.hex,*.key,*_ck.v,lock.json}` and `results/lock_report.md`, which lists each LUT's correct cfg. That is intended for this research repo; none of them is part of the netlist a foundry would receive (`*_locked.v` + wrappers + `lut.sv` + `key_reg.sv`).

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

## Next: Phase 4 (SAT-attack security evaluation)
- `tools/lutlock/attack.py`: the oracle-guided SAT attack (Subramanyan et al. 2015) on the `.bench`/netlist model. It reuses `cnf.py` (two key copies, DIP loop) and the original netlist as the oracle. A recovered key is judged by **equivalence** (`cnf.equivalent`), not key equality.
- ISCAS-85 benchmarks (c432/c880 for quick checks, c6288/c7552 for the paper's comparison) in `benchmarks/iscas85/`. The `.bench` reader needs n-input gates (already folded into 2-input gates).
- Grid: circuits × LUT count × {random, lutlock} × seeds, with a timeout. Record DIPs, time and memory into `results/attack_*.csv`.
- Expectation, stated up front: the processor blocks will fall quickly (small cones; the decoder has 4 inputs). ISCAS should show the LUT-Lock vs random gap.
