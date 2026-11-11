# LUT-Lock on LC2K: progress log

This is the running record of what has been done, how it was checked, and how each step serves the goal in `lut-lock.pdf`.
- **New to the project? Start with [`LUT_LOCK_EXPLAINED.md`](LUT_LOCK_EXPLAINED.md)**: a plain-language guide to the whole project, its experiments and results.
- The plan is in `docs/LUT_LOCK_WALKTHROUGH.md` (§5 lists the phases and their exit gates).
- Newest phase first.

| Phase | What | Status | Commit / tag |
|---|---|---|---|
| 0 | Environment, golden baseline | ✅ done (2026-11-01, Linux) | `phase0` (c138b26) |
| 0b | Port the flow to macOS (arm64) | ✅ done (2026-11-09) | dd88f33 |
| 1 | Control refactor, no locking | ✅ done (2026-11-09) | c58d43f (branch `phase1-ctrl-refactor`) |
| 2 | Gate-level drop-in of the ctrl blocks | ✅ done (2026-11-09) | e4dc162 (branch `phase2-gate-dropin`) |
| 3 | LUT/key hardware + locking tool | ✅ done (2026-11-09) | branch `phase3-locking` |
| 4 | SAT-attack security evaluation | ✅ done (2026-11-10) | branch `phase4-sat-attack` |
| 5 | Wrong-key study + Trojans + `make demo` | ✅ done (2026-11-10) | branch `phase4-sat-attack` |

Git tags:
- `baseline` = 1f02519, the pristine course starter.
- `phase0` = c138b26, the same RTL plus the working toolchain. All golden outputs come from the `phase0` RTL.

---

## Phase 5: wrong-key study, Trojan study, `make demo` (2026-11-10)

### Goal, and how it serves the PDF
PDF step 3 (second half): **wrong keys fail**. Measured on all 36 programs, with the corruption also measured at block level, and not just asserted. PDF step 5: **Trojans** on the unlocked CPU, and what an attacker holding only the locked netlist can and cannot do. Walkthrough §6.3–6.5 and §6.7.

### What was built
| File | What |
|---|---|
| `tools/lutlock/wrongkey.py` (`make wrongkey`) | The unprogrammed chip, N random keys (all 36 programs plus block output Hamming distance on 2^16 uniform vectors and on the workload traces), and every single-LUT-wrong key, classified as equivalent (SAT miter), caught or silent. It rebuilds each block from `lock.json` and refuses to run if the rebuild does not reproduce `key.hex`. → `results/wrongkey.{md,csv}` |
| `trojan/trojan.sv`, `trojan/beq_bomb.lc2k` | Trojans T1, T1B and T2, plus a time-bomb trigger program (80k instructions, 72k committed BEQs). Both live **outside `verilog/` and `programs/`**, so synthesis, lint, `check-ctrl`, the 36-program contract and the lock's workload traces never see them. |
| `verilog/cpu.sv` | With `-DTROJAN` only, `trojan` sits between `stage_com` and the rest of the CPU. Without it the elaborated design is unchanged (all regressions below). |
| `test/cpu_test.sv` | `+NOVCD` skips the waveform dump (bulk runs: a looping wrong-key run wrote ~600 MB of VCD). Default behaviour unchanged. |
| `tools/lutlock/trojan_probe.py` | The netlist probe: for every block output (the signal a Trojan would tap) and every net, SAT decides whether the net computes it **for every key**; also under the correct key and one random key, on the unlocked netlist, the support of each signal, and an attacker-built comparator proven equal to it. `--coverage` sweeps placements. |
| `tools/lutlock/trojan.py` (`make trojan`) | Stealth (36 programs vs golden) and triggering (`trojan_trigger`, `beq_bomb` vs the clean CPU) for T1/T1B/T2, on the RTL CPU and on the locked CPU with the correct key, plus the probe. → `results/trojan.md` |
| `tools/lutlock/demo.py` (`make demo`) | §6.7 one-command demo (≈ 20 s). → `results/demo.md` |
| `Makefile` | `wrongkey`, `trojan`, `demo`, and the `build/trojan_<T>.simv` / `build/trojan_locked_<T>.simv` rules (Verilator only). |
| `tools/lutlock/tests/test_trojan_probe.py` | 3 tests on c17: every output is located in the unlocked netlist; a single LUT hides only outputs inside its cone, and fixing the correct key brings them back; support and comparator. |

### Result 1: wrong keys (`make wrongkey WRONGKEY_JOBS=8`, 1000 keys, ≈ 10 min)
- **Correct key:** 36/36. **Unprogrammed chip (zero key):** 0/36, every program fails with a memory fault.
- **1000 random keys:** 1000/1000 fail **all 36** programs. Classes over 36,000 runs: mem-fault 61.2 %, illegal 21.2 %, timeout 10.1 %, halt-wrong 7.5 %, aborted 8 runs.
- **Block corruption under random keys** (bits wrong / vectors with ≥ 1 wrong output): ctrl_id 2.3 % / 57.5 % on uniform vectors, 3.8 % / 64.7 % on the workload; ctrl_com 6.1 % / 70.5 % uniform, 8.6 % / 81.5 % workload. A small fraction of output bits wrong is enough: a pipeline control error is fatal within a few cycles.
- **Single-LUT-wrong keys (180):** 167 caught (92.8 %), 2 equivalent (1.1 %, proven by the miter, not failures), **11 silent (6.1 %)**. Every silent configuration is wrong on 0.000 % of the traced workload cycles. Seven of them are on ctrl_com LUT 0 (an ANDNOT whose output is 1 on every traced cycle). That is the corruptibility vs SAT-resistance tension the PDF names: gates picked for skewed probability (rule 2) are the ones a near-miss key gets wrong unnoticed.

### Result 2: Trojans in simulation (`make trojan`)
| Trojan | CPU | stealth (36 programs vs golden) | trigger |
|---|---|---|---|
| T1 (decoder output) | RTL / locked + correct key | 35/36: only the directed test `trojan_trigger` differs | fires: the stored nand results read 0xffffa5a4 instead of 0xffffa5a5 |
| T1B (raw opcode bits) | RTL / locked + correct key | 35/36: same | fires, identically |
| T2 (2^16 BEQs → HALTED) | RTL / locked + correct key | **36/36** (no program reaches 65,536 BEQs) | `beq_bomb` halts after 72,822 instead of 80,005 instructions |

A Trojan built with knowledge of the design works on the locked chip too. Locking does not *disable* Trojans. What it can do is stop a foundry from **finding** the net a targeted trigger needs. That is what the probe measures.

### Result 3: what the foundry can locate (netlist probe)
- **Deployed lock (`lutlock_wide`, 8 + 4 LUTs): every signal the Trojans use is still locatable.** `ctrl[0].alu_op[1:0]`, `ctrl[0].is_beq` and `ctrl[1].is_beq` (ctrl_id) and `commit_valid[1:0]` (ctrl_com) are each computed by a block output net **for every key**. Overall, 34 of 38 ctrl_id outputs and 10 of 15 ctrl_com outputs are locatable. The LUTs hide only `valid[1]`, `stall`, `insts_dispatched[1:0]`, `wd0_jalr`, `wd1_jalr`, `wd1_load` and `error_status[1:0]`. The walkthrough expected "0 key-independent matches inside the control cone". For the deployed lock that is **false**, and it is reported as such.
- **Why:** `lutlock_wide` concentrates the LUTs in the widest output cone (the choice that made c6288 hard in Phase 4), so the decoder output bits lie outside every LUT's cone. Placement sweep (in-memory locks, same seed and traces):

| block | LUTs | lutlock_wide | lutlock | lutlock_fill | random |
|---|---|---|---|---|---|
| ctrl_id | 8 | 4/38 hidden, 0/4 Trojan signals | 13/38, 2/4 | 13/38, 2/4 | 21/38, 1/4 |
| ctrl_id | 34 (capacity) | 33/38, 4/4 | 35/38, 4/4 | 35/38, 4/4 | 32/38, 4/4 |
| ctrl_com | 4 | 5/15, 0/2 | 15/15, 2/2 | 15/15, 2/2 | 12/15, 1/2 |
| ctrl_com | 13 (capacity) | 15/15, 2/2 | 15/15, 2/2 | 15/15, 2/2 | 14/15, 2/2 |

  Hiding outputs from a structural search needs LUTs spread over many cones. Phase 4's SAT resistance on c6288 needed them concentrated. At these block sizes, hiding everything means filling the blocks to capacity.
- **Two limits that hold whatever the placement:**
  1. **Bypass (threat model §2.4, the PDF's "Mostly").** Each Trojan signal's support is key-free: `alu_op` and `is_beq` depend only on the 4 raw opcode bits of their slot, which `stage_id` takes straight from the IF line buffer (`insts[i+line_buf_offset].opcode`, ultimately `mem2proc_data`) and also registers into `id2ex_pipe.opcode`. LC2K is public, so a comparator of the attacker's own (SAT-proven equal to the signal for every input) rebuilds each condition. T1B is exactly that, and it fires on the locked CPU. **The raw-instruction-bit bypass is not prevented by LUT-Lock in this design.**
  2. **Oracle attack.** A foundry that also buys one working chip recovers a working key with the SAT attack in < 0.1 s (`make demo`; Phase 4: every CPU block falls in < 0.3 s). After that, nothing is hidden.
- The **decoder-only security numbers are not meaningful** (4 inputs per decoder: 16 patterns, brute-forceable). They are not presented as evidence of security anywhere in `results/`.

### Result 4: `make demo` (≈ 20 s; `results/demo.md`)
| step | result |
|---|---|
| correct key | 36/36 PASS |
| no key | 0/36 (mem-fault 36) |
| 3 random keys | 0/36 each (mem-fault 36; illegal 31 + halt-wrong 5; mem-fault 36) |
| formal check (`make equiv-locked`) | both blocks equivalent (miter UNSAT) |
| SAT attack, ctrl_id, 20 LUTs | lutlock 0.03 s, lutlock_wide 0.07 s, random 0.06 s; all keys proven equivalent |

### Verification (Linux desktop, after the `cpu.sv` / testbench edits)
| check | result |
|---|---|
| `make regress`, `regress.hsyn`, `regress.syn`, `regress.gate`, `regress.locked` | **36/36** each |
| `make check-ctrl` | PASS |
| `make equiv-locked` | both blocks proven (inside `make demo`) |
| `make pytest` | **87/87** (84 + 3 probe tests) |
| `make lint` | 20 warnings, **identical to HEAD before Phase 5** (pre-existing: unused bits, missing EOF newlines in course files). Not introduced here and not fixed here. |

### Deviations from the walkthrough
- **Probe targets.** The walkthrough asks for a net computing `is_nand` / `is_beq & commit`. No single net computes `is_nand` (= `alu_op == 2'b10`) even in the unlocked netlist, and `is_beq & commit` spans both blocks. The probe therefore asks, for every block output (each decoder/control bit a trigger taps), whether some net computes it for every key. A trigger on an AND of located bits is then trivial.
- **Locked-netlist result differs from the expectation** (see Result 3): 0 hidden Trojan signals with the deployed lock.
- **The probe works on the block netlists**, not a whole-CPU netlist. The link from the `opcode` block inputs to the line buffer is read from the RTL (`stage_id.sv`), not traced through a synthesized CPU netlist (that would be the §7 "scan-cut whole-core" extension).
- **T1B (raw-bit variant) added** to show the bypass by simulation, not only by the probe.
- `beq_bomb` lives in `trojan/`, not `programs/`. Adding it to `programs/` would change the 36-program golden set and the workload traces that drive placement.
- No VCS rules for the Trojan builds (Verilator only).
- §6.6 overhead was already reported in Phase 3 (`results/lock_report.md`) and is not repeated.

### Next
All five PDF steps are done. Optional (§7): a whole-core scan-cut netlist (the realistic processor-scale SAT number, and a probe that traces the bypass through gates), an `sld` cross-check, and a placement objective that trades SAT resistance against output coverage (Result 3).

---

## Phase 4: SAT-attack security evaluation (2026-11-09 → 2026-11-10)

### Goal, and how it serves the PDF
PDF step 4: measure SAT-attack time with LUT-Lock vs random placement, on ISCAS-85 (c6288, c7552) and on the processor's control logic. The PDF's §3.3 table is the target *shape*: random falls quickly, LUT-Lock grows roughly exponentially with the number of LUTs.

### What was built
| File | What |
|---|---|
| `benchmarks/iscas85/{c17,c432,c880,c6288,c7552}.bench` | Standard ISCAS-85 netlists (downloaded from pld.ttu.ee/~maksim/benchmarks; text only, checked to contain only bench syntax). |
| `tools/lutlock/emit.py` `read_bench` | n-input gates fold into 2-input chains, with NAND/NOR/XNOR kept native on the last stage. c6288 parses to its published 32 PI / 32 PO / 2416 gates. c7552 parses to 4042 2-input gates (3512 in the original, because of multi-input gates). |
| `tools/lutlock/attack.py` | Oracle-guided SAT attack (Subramanyan et al. 2015): miter → DIP → oracle → constrain both keys → repeat; CaDiCaL 1.5.3 via PySAT. Encoding: **constant propagation** (a LUT with known data inputs becomes one key literal) and **canonical structural hashing**. Every gate is hashed by its reduced truth table (constants folded, unused inputs dropped, inputs as sorted positive variables, output polarity normalized) with a complete prime-implicant CNF, so the two miter copies and all DIP copies share all key-independent logic. CLI: `python -m lutlock.attack --circuit c6288 --strategy lutlock_wide --n 24`. |
| `attack.py` `verify_key` | Success = the recovered key is **proven functionally equivalent** (SAT miter UNSAT), not bit-equal. It uses the hashed encoder with the key as constants, so a correctly recovered LUT merges with the gate it replaced. Cross-checked against the independent plain miter `cnf.equivalent` in tests. |
| `tools/lutlock/experiment.py` | Grid runner: one subprocess per attack (killable at timeout, own memory), parallel, resumable CSV. `summary` → markdown table. `plot` → dependency-free SVG, small multiples, log time vs LUTs (light/dark). |
| `tools/lutlock/place.py` | New strategies `lutlock_fill` (fill the smallest output cone with every legal LUT, then the next) and `lutlock_wide` (the same, but start with the cone that depends on the most PIs). The rule-4 timing is computed once per added LUT. `lutlock` itself is unchanged. |
| `Makefile` | `make attack` (full grid, resumable; knobs `ATTACK_TIMEOUT` (600), `ATTACK_JOBS` (4), `ATTACK_SEEDS` (5), `ATTACK_STRATEGIES`, `ATTACK_CSV`) and `make attack-summary` (→ `results/attack_summary.md` + `results/attack_times.svg`). `LOCK_STRATEGY` default is now **`lutlock_wide`**. |
| `tools/lutlock/tests/test_attack.py` | 19 tests: prime CNF defines every 2/3-input function; encoder == simulation (constant data inputs, and free data + key inputs); recovered key correct by **exhaustive brute force** on c17 (independent of SAT); `verify_key` == `cnf.equivalent` on correct, recovered and wrong keys (c432, c880); all strategies attacked to an equivalent key on c432/c880; dip-limit reporting; CPU blocks. |

### Result: the full grid (`make attack ATTACK_TIMEOUT=10800 ATTACK_JOBS=10`, Linux desktop, 12 cores)
`results/attack.csv` (136 attacks), `results/attack_summary.md` (full table: placed LUTs, key bits, DIPs, time), `results/attack_times.svg` (plot). **134 solved, every recovered key proven equivalent (0 wrong, 0 errors); 2 timeouts.** Median attack time in seconds (DIPs). Random = median of 5 seeds; `lutlock*` placement is deterministic (one run).

| circuit | LUTs | random | lutlock | lutlock_fill | **lutlock_wide** |
|---|---|---|---|---|---|
| c6288 | 24 (1 %) | 69 (18) | 0.32 (17) | 0.85 (14) | **91 (11)** |
| | 48 (2 %) | 79 (21) | 0.36 (17) | 1.6 (21) | **485 (24)** |
| | 72 (3 %) | 145 (22) | 7.1 (18) | 9.8 (25) | **> 10 800 (28 DIPs at the cap)** |
| | 120 (5 %) | 581 (30) | 302 (29) | 9 057 (38) | **> 10 800 (30 DIPs at the cap)** |
| c7552 | 35 | 1.4 (54) | 0.88 (32) | 1.1 (27) | 1.5 (56) |
| | 70 | 3.0 (94) | 2.2 (76) | 2.0 (52) | 2.6 (95) |
| | 105 | 5.6 (120) | 3.5 (104) | 3.4 (77) | 5.3 (163) |
| | 175 | 8.7 (163) | 4.0 (129) | 5.7 (71) | **1 456 (330)** |
| decoder | 2 / 4 / 8 | ≤ 0.02 (5 / 9 / 11) | ≤ 0.02 | ≤ 0.02 | ≤ 0.02 (5 / 9 / 12) |
| ctrl_com | 4 / 8 / 12 | ≤ 0.05 (7 / 18 / 23) | ≤ 0.05 | ≤ 0.02 | ≤ 0.03 (10 / 18 / 20) |
| ctrl_id | 8 / 16 / 30 | 0.03 / 0.06 / 0.15 (21 / 35 / 59) | ≤ 0.11 | ≤ 0.10 | 0.03 / 0.12 / 0.30 (31 / 65 / 72) |

### Findings
1. **The PDF's shape is reproduced on c6288 with `lutlock_wide`.** Random grows mildly, from 69 s to 581 s over 1 → 5 %. `lutlock_wide` goes 91 s → 485 s → not broken in 3 h at only 3 %. Even the slowest random seed at 5 % (3 134 s) fell within the cap. The PDF reports random at ~0.6 s; ours is ~70 s because each miter call on a multiplier is expensive however the LUTs are placed. The shape is the comparable quantity, not the absolute seconds.
2. **c7552 is much weaker for every placement.** Random is ≤ 9 s at 5 %. `lutlock_wide` only separates at 5 % (1 456 s vs 8.7 s, 167×). c7552's output cones are narrower and it has 207 PIs feeding many small cones. More LUTs (or a wider target cone) are needed there.
3. **Placement inside the *widest* cone is what matters.** The Phase 3 `lutlock` (round-robin over outputs, one LUT per cone per round) and `lutlock_fill` (smallest cone first) are **weaker than random**, up to 200× on c6288. They put the LUTs in small cones, which the attacker learns from a handful of DIPs over few inputs. This matches PDF Fig. 5 (all LUTs in the logic of one output) and the "≤ 2^k DIPs for a k-input cone" argument.
4. **The CPU control blocks fall in < 0.3 s under every strategy.** This is the honest processor result: decoder (4 PIs, ≤ 8 LUTs), ctrl_com (≤ 13 LUTs) and ctrl_id (≤ 34 LUTs) are too small for placement to matter. The deployed 48-bit lock (ctrl_id 8 + ctrl_com 4, `lutlock_wide`) falls in 31 + 10 DIPs, ≈ 0.04 s. Decoder numbers are reported for completeness only. A 4-input block is brute-forceable whatever the placement (walkthrough §2.2).
5. **Structural hashing is essential, in the success check too.** Bug found on Linux: the first pilot run recorded *every* c6288 job as a 300 s timeout. The DIP loop had finished (8 random LUTs: 10 DIPs, 11 s), but the success check was a plain `cnf.equivalent` miter of two c6288 multipliers (> 90 s even for 8 LUTs, the classic hard SAT case), and it runs inside the job timeout. Fixed with `verify_key` (3–17 s on c6288). The earlier note "16 random LUTs in about 0.15 s" could not be reproduced (8 random LUTs take 11 s) and is withdrawn. Reported attack time = DIP loop only; verification is not counted.
6. **Random placement isn't free.** It breaks rules 3/4: c6288 random locks have up to 18 adjacent LUT pairs and depth up to 124 → 139. All `lutlock*` locks keep depth unchanged and 0 adjacent pairs.

### CPU lock changed to `lutlock_wide` (Phase 3 artefacts regenerated)
`make relock LOCK_STRATEGY=lutlock_wide` (now the default): ctrl_id 8 LUTs (cap 34), ctrl_com 4 LUTs (cap 13), 48 key bits, depth 14 → 14 and 10 → 10, 0 adjacent LUTs, area +15 % / +20 %; `results/lock_report.md` regenerated. Trade-off: concentrating in the widest cone picks some ctrl_id gates with p1 0.69–0.83, less skewed than the round-robin lock (rule 2 is weaker so that rule 1 can concentrate). Since the CPU blocks fall in < 1 s either way, the choice follows the ISCAS evidence.

### Verification (Linux desktop)
| check | result |
|---|---|
| `make pytest` | **84/84** |
| `make relock LOCK_STRATEGY=lutlock_wide` | tool checks: sim ok, SAT equiv (correct key) PROVEN, zero key differs, bench ok (both blocks) |
| `make regress.locked` (correct key) | **36/36** |
| `make regress.locked KEY=none` | 0/36 (as intended) |
| `make regress.locked KEY=<random 48-bit key>` | 0/36 (as intended) |
| `make equiv-locked` | ctrl_id and ctrl_com: RTL == locked netlist with the correct key (miter UNSAT) |
| `make regress`, `make regress.gate` | 36/36, 36/36 (no RTL change; sanity) |
| attack grid | 134/134 solved keys proven equivalent; 0 errors |

### Deviations from the walkthrough
- **No cross-check against Subramanyan's `sld`.** Correctness of the attack rests on exhaustive brute force on c17, the encoder-vs-simulation tests, and two independent equivalence checkers (`verify_key` vs `cnf.equivalent`). An `sld` cross-check on the `.bench` files is still worth doing if the tool can be built.
- **CPU-block LUT counts** are 2/4/8, 4/8/12 and 8/16/30 instead of 1/2/3/5 % plus {10, 20, 40}. The blocks' capacity (decoder 8–9, ctrl_com 13, ctrl_id 30–34) makes 40 impossible.
- **Strategies:** four (`random`, `lutlock`, `lutlock_fill`, `lutlock_wide`) instead of two. The Phase 3 `lutlock` turned out weaker than random, which is reported, not hidden.
- **Output names:** `results/attack.csv` / `attack_summary.md` / `attack_times.svg` (the walkthrough says `attack_times.csv`). The plot is an SVG written without matplotlib, so there's no new dependency.
- Timings come from 10 parallel jobs on one machine (some noise). The gaps that drive the conclusions are ≥ 10×.

### Compute note
On the 12-core Linux desktop at 10 jobs the full grid took ≈ 3.5 h (it starts c7552 only after the slowest c6288 job, so the two 3 h caps dominate). Peak memory per attack ≤ 310 MB. On the Mac, keep `ATTACK_JOBS` at 2–4 with short timeouts (a 12-job run pinned it before).

### Next: Phase 5
Wrong-key sweep and corruptibility (§6.4), the Trojan study (§6.5) and `make demo`.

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
