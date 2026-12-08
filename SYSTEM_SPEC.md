# LUT-Lock on LC2K: system specification and findings

This document explains what the system is, why it exists, how it was built and tested, and what the results mean.
For build commands see [README.md](README.md).

---

## 1. The problem

Most chip designers do not own a fabrication plant. They send the finished design (a gate-level netlist and its layout) to an outside foundry, and that foundry sees every gate. A foundry that cannot be trusted can:

- **overproduce** the chip and sell the extra copies,
- **clone** the design or **reverse-engineer** it,
- **plant a hardware Trojan**: a small hidden circuit that misbehaves on a rare trigger.

**Logic locking** defends against this. The designer changes the netlist so that it only works after a secret **key** is loaded, and loads that key in a trusted lab after fabrication. The foundry builds a chip it cannot use, copy or understand without the key.

### Threat model

| The attacker (foundry) has | The attacker does not have |
|---|---|
| The complete locked gate-level netlist | The key |
| Public knowledge, e.g. the LC2K instruction set | The designer's RTL or the original netlist |
| In the strongest model, one working (key-loaded) chip bought on the open market, used as an **oracle**: apply any input, read the correct output | |

### Why older locking schemes are not enough

- **XOR/XNOR key gates** (insert `x ^ k` on chosen wires) fall to the **oracle-guided SAT attack** (Subramanyan et al., 2015), usually in seconds.
- **Point-function locks** (SARLock, Anti-SAT) force the SAT attack to need exponentially many queries, but they add a separate, recognisable block. That block falls to **approximate attacks** and **removal attacks**: find the block and cut it out.

**LUT-Lock** takes a different approach. It replaces a few real gates with blank **look-up tables (LUTs)**, and the LUT contents are the key. There is no extra block to remove, because the LUTs *are* the logic. Its strength comes from **where** the LUTs go. The four placement rules:

1. **Few outputs:** put LUTs in logic that feeds as few outputs as possible.
2. **Skewed signals:** prefer gates whose output is almost always 0 or almost always 1.
3. **No neighbours:** never put a LUT directly next to another LUT (keep at least one plain gate between them).
4. **Off the critical path:** the circuit must not get slower.

### Project goal

Apply LUT-Lock to a real processor and measure honestly how well it works. These are the five steps:

1. Verilog: a blank LUT module and a key register loaded at start-up.
2. A locking tool: read the netlist, apply the rules, swap gates for LUTs, emit the correct key.
3. Correctness: the correct key runs every program exactly like the original, and wrong keys fail.
4. Security: SAT-attack time, LUT-Lock vs random placement, on ISCAS-85 benchmarks and on the processor.
5. Trojans: what an attacker holding only the locked netlist can and cannot do.

All five are done.

---

## 2. The system

### 2.1 The processor

The design under protection is **LC2K**, a small teaching ISA (10 opcodes, 8 registers), implemented as a **2-way superscalar, 3-stage (IF → ID → COM) pipeline** in SystemVerilog (`verilog/`).

These are the processor's lock targets: the **instruction decoder, ALU control and branch logic**.

| Block | Role | Inputs → outputs | Gates | Logic depth |
|---|---|---|---|---|
| `decoder` | opcode → control bundle (ALU op, register reads/writes, branch, memory) | 4 → 12 | 23 | 6 |
| `ctrl_id` | two decoders plus issue logic: hazards (RAW/WAW), stall, slot swizzle, dispatch count | 39 → 38 | 109 | 14 |
| `ctrl_com` | branch resolution, redirect, memory command, commit valids, write enables, exceptions | 33 → 16 | 40 | 10 |

`decoder.sv` is the only file allowed to interpret opcodes (`make check-ctrl` enforces this). `ctrl_id` and `ctrl_com` are the blocks that get locked. Together they are about 2 % of the CPU's ~7,300 gates.

### 2.2 Lock hardware

| Part | File | Behaviour |
|---|---|---|
| Blank LUT | `verilog/lut.sv` | `out = cfg[{c,b,a}]`. A LUT2 has 4 configuration bits, a LUT3 has 8. |
| Key store | `verilog/key_store.sv`, `verilog/otp.sv` | key = board blob XOR a device share held in a write-once OTP (§2.4). The key register resets to **0**, never to the key. |
| CPU ports | `verilog/cpu.sv` | Four new ports, `key_shift_en`, `key_si`, `otp_burn` and `key_load`. This is the only change to the processor's interface. |

The key bit order `cfg[{c,b,a}]` is identical in the Verilog, the Python simulator, the `.bench` export and the key file, and tests check this.

### 2.3 Locking flow

```
 RTL ──Yosys──▶ gate netlist (.json) ──┐
                                       ├──▶ placement (rules 1–4) ──▶ swap gates for LUTs ──▶ verify ──▶ write
 36 programs ──Verilator──▶ traces ────┘        tools/lutlock/locking/                          (sim + SAT)
```

1. **Synthesize** each control block with Yosys into simple 2/3-input gates (`yosys/synth.sh` writes `synth/<block>.json`).
2. **Measure:** for every gate, the output cones it belongs to (rule 1) and its signal probability p1 (rule 2). p1 comes from **workload traces**: the blocks' inputs recorded on every cycle of all 36 programs (100,815 cycles). Uniform random inputs were useless here, since they find 0 skewed gates in `ctrl_com`, while the real workload finds 22 of 37.
3. **Place:** choose N gates following rules 1–4 (see §3).
4. **Lock:** replace each chosen gate with a LUT whose configuration bits come from a new `key` input. The correct key is simply each replaced gate's truth table.
5. **Verify before writing anything:** simulation on random vectors and on all traced cycles, a SAT proof that the locked block with the correct key equals the original, a check that the all-zero key differs, and a `.bench` round trip.
6. **Write** `build/lock/`: the locked netlists, drop-in wrappers, `key.hex`, `key_layout.svh`, `lock.json` and `.bench` files, plus one provisioned chip for simulation (`chip_otp.hex`, `chip_blob.hex`; §2.4).

The netlist the foundry receives contains LUTs named `lut_0`, `lut_1`, … with no comments and no original cell names.

**Deployed lock:** `ctrl_id` gets 8 LUT2s and `ctrl_com` gets 4 LUT2s, for **48 key bits**. Logic depth is unchanged (14 → 14, 10 → 10), there are 0 adjacent LUT pairs, and the area cost is +15 % / +20 % of these blocks counting LUT cells only (+31 % / +21 % after synthesis, +0.5 % of the CPU; §5.6). The rules would allow up to about 31 and 13 LUTs.

### 2.4 Key storage

The LUTs are only as secret as the key that configures them. The simplest key storage, a 48-bit shift register that loads the key through two pins at every power-up, leaks the key in three ways:

- **Pins.** A chip forgets its key at power-off, so the key would sit next to every chip (in board flash) and cross the pins in plain form at every boot. A logic analyser reads all 48 bits.
- **Power.** Shifting the key in bit by bit makes each clock's switching activity reveal one key bit (Hamming-weight model) or whether two neighbouring key bits differ (Hamming-distance model). One clean power trace gives the whole key.
- **Overwrite.** A shift port that works at any time lets the running key be replaced.

The key store avoids all three by splitting the key into two **shares**, each of which alone is uniformly random:

**Step 1: in the trusted lab, once per chip.**

```
 lab computer                                  chip
┌───────────────────────────┐                ┌──────────────────────────────────────────┐
│ D = new random value      │── D, 1 bit ───▶│ share register ── otp_burn ──▶ OTP (= D) │
│ B = key XOR D             │   per clock    │                    (burned once)         │
└─────────────┬─────────────┘  (pin key_si)  └──────────────────────────────────────────┘
              │ B
              ▼
 board flash (= B; D and the key are not kept on the board)
```

**Step 2: at every power-up, in the field.**

```
 board                                         chip (reset held)
┌───────────────────┐                        ┌──────────────────────────────────────────┐
│ board flash (= B) │── B, 1 bit per clock ─▶│ share register (= B) ──┐                 │
└───────────────────┘      (pin key_si)      │                        XOR ◀── OTP (= D) │
                                             │                         │                │
                                             │                key_load │ one cycle      │
                                             │                         ▼                │
                                             │ key register (= B XOR D = key) ──▶ LUTs  │
                                             └──────────────────────────────────────────┘
```

Arrows are labelled with the value they carry; `key_si` is the pin the value travels on, and `otp_burn` and `key_load` are control pins that trigger a step.

| Port | Use |
|---|---|
| `key_shift_en`, `key_si` | shift a share in, MSB first (the lab shifts D, the boot sequence shifts B) |
| `otp_burn` | burn the shifted-in share into the OTP; works once per chip |
| `key_load` | while reset is held, the key register takes B XOR OTP; otherwise reset clears it to 0 |

Properties, each checked by `make test-key-store` (8 checks, which fail on a rewritable-OTP or a load-outside-reset mutant) or by the regression:

- The key never crosses a pin. Only D (in the trusted lab) and B (at boot) do.
- The key register reads 0 while a share shifts in, then takes the whole key in **one cycle**. In the Hamming-weight or Hamming-distance model that load reveals only how many key bits are 1: about 4 bits of information on average (4.6 for the deployed key), not the 48-bit key.
- The OTP can be burned once. The key register changes only during reset.
- A blob copied onto a fresh chip (blank OTP) does not work: `make regress.locked KEY=build/lock/chip_blob.hex` fails 36/36.

**Cost.** At 48 bits the key store synthesizes to 194 cells: 48 key flops, 48 share flops, 48 XORs and the 49-bit OTP model (in silicon, an antifuse macro). A plain key register would be 48 flops.

**What it does not fix:**

| Threat | Why not |
|---|---|
| Scan chain | There is no scan insertion in this flow. A real flow must keep the key store and the OTP off the scan chain (or clear them in test mode). |
| Probing the running chip | The LUTs need a constant configuration, so the plain key sits in 48 flip-flops while the chip runs. Only physical hardening (an active shield) raises the cost. |
| A foundry Trojan on the key path | The foundry builds the key store too. |
| A foundry that has learned the key once | Every chip shares one mask set and one key, so masks with the key hard-wired would work. |
| The SAT attack | It needs a working chip, not the stored key. On this processor it still recovers a working key in about 0.04 s (§5.2). |

---

## 3. Methods attempted

### 3.1 Placement strategies

Four strategies were implemented and compared (`tools/lutlock/locking/placement.py`):

| Strategy | How it walks the outputs | Follows rules 1–4? |
|---|---|---|
| `random` | Picks N candidate gates uniformly. This is the paper's baseline. | No |
| `lutlock` | Round-robin: one LUT per output cone per round, smallest cone first. | Yes |
| `lutlock_fill` | Fills each cone completely, smallest cone first. | Yes |
| **`lutlock_wide`** | Fills each cone completely, starting with the cone that reads the **most inputs**. | Yes |

`lutlock` was the first design, a literal reading of rule 1. The SAT-attack results (§5.2) showed that it and `lutlock_fill` are **weaker than random**: they spread LUTs over small cones, and the attacker learns each one from a handful of queries. `lutlock_wide` concentrates all LUTs in the widest cone, and it is the only strategy that beats random. **The deployed CPU lock uses `lutlock_wide`.**

How the rules are implemented:
- **Rule 1:** outputs are visited in strategy order. Inside a cone, gates that feed fewer outputs are tried first.
- **Rule 2:** among those, gates whose workload p1 is farther from 0.5 win.
- **Rule 3:** a gate is rejected if it drives, or is driven by, a LUT. This check also looks **through inverters and buffers**, so LUT → NOT → LUT is rejected too: an inverter folds into a LUT for free.
- **Rule 4:** unit-delay timing, where a LUT2 costs 2 levels and a LUT3 costs 3. A gate is allowed only if the block's depth stays within budget (by default, unchanged).

### 3.2 Design choices that were rejected

- **Keeping the control logic spread over the pipeline stages.** There would be no small, self-contained block to lock, and a gate-level tool could not tell control gates from adder gates. Hence the Phase 1 refactor.
- **Signal probability from uniform random inputs.** It does not reflect real behaviour, so workload traces are used instead.
- **Treating "recovered key == real key" as attack success.** Many different keys implement the same function. Success is judged by **proven functional equivalence** instead (§4.3).

---

## 4. How it is tested

### 4.1 Functional correctness: one program set, many builds

There are 36 LC2K programs: 33 programs and 3 directed tests (`illegal_op`; `trojan_trigger`; `ctrl_coverage`, which hits swizzle, stalls, hazards, mispredicts and JALR corner cases). They run on every variant of the CPU. The outputs (`.wb` register writebacks, `.fmem` final memory, `.cpi`, `.ppln` per-cycle pipeline trace, `.out`) must match `golden/` **byte for byte**, so any change in architectural state *or* in timing is caught. The golden outputs come only from the untouched original RTL.

| Build | What it contains | Command | Expected |
|---|---|---|---|
| RTL | the source as written | `make regress` | 36/36 |
| Half-synthesized | RTL `cpu.sv` + synthesized pipeline stages | `make regress.hsyn` | 36/36 |
| Synthesized | the whole CPU as a Yosys gate netlist | `make regress.syn` | 36/36 |
| Gate drop-in | RTL CPU + gate-level `ctrl_id`/`ctrl_com` | `make regress.gate` | 36/36 |
| Locked, provisioned chip | RTL CPU + **locked** `ctrl_id`/`ctrl_com`; the OTP share is burned and the board blob loaded during reset | `make regress.locked` | 36/36 |
| Locked, no key | unprogrammed chip (key register = 0) | `make regress.locked KEY=none` | 0/36 |
| Locked, blob only | the board blob on a chip with a blank OTP | `make regress.locked KEY=build/lock/chip_blob.hex` | 0/36 |
| Locked, any key file | that key loaded on a blank-OTP chip (the correct `key.hex` passes, any other key fails) | `make regress.locked KEY=<file>` | 0/36 |

### 4.2 Formal proofs

| Proof | Engine | Command |
|---|---|---|
| Each synthesized block equals its RTL | Yosys miter + SAT | `make equiv-gate` |
| Each locked block with the correct key equals the RTL | Yosys miter + SAT | `make equiv-locked` |
| Locked block with the correct key equals the original netlist; the zero key does not | PySAT/CaDiCaL miter | inside `make lock` |

These proofs were tested to make sure they can fail. Flipping one `&` to `|` in a netlist, or swapping two LUTs' key slices, makes the proof fail.

### 4.3 Trusting the Python model

The locking tool, the attack and the studies all simulate netlists in Python (`tools/lutlock/circuit/`), so that model is itself checked (`make pytest`, 87 tests):
- the Python simulation matches **Verilator** on the same netlist (4,096 random vectors per block),
- cell counts and depths match the **Yosys** reports,
- the netlist reproduces the traced CPU outputs on all 100,815 cycles,
- the LUT bit order is the same in Python, Verilog and `.bench`,
- the SAT attack recovers a correct key on `c17`, confirmed by **exhaustive brute force** (independent of SAT),
- two independent equivalence checkers agree on correct, recovered and wrong keys.

### 4.4 The attacks

| Attack | Attacker's resources | What it tries | Where |
|---|---|---|---|
| **Oracle-guided SAT attack** | locked netlist + a working chip | recover a key that makes the netlist behave like the chip | `tools/lutlock/attack/` |
| **Wrong / random / brute-force keys** | locked netlist, no oracle | run the chip with a guessed key | `tools/lutlock/studies/wrong_keys.py` |
| **Structural netlist probe** | locked netlist only | find the wire a Trojan trigger needs, without the key | `tools/lutlock/studies/trojan_probe.py` |
| **Hardware Trojans** | the ability to modify the design | insert a stealthy malicious circuit | `trojan/trojan.sv`, `tools/lutlock/studies/trojans.py` |
| **Bypass** | public ISA knowledge | rebuild a locked signal from unlocked raw bits | probe + Trojan T1B |

**The SAT attack** works in a loop. It builds two copies of the locked circuit with two different keys and asks a SAT solver for an input on which they disagree (a *distinguishing input pattern*, DIP). It asks the oracle for the correct output on that input, adds that as a constraint on both keys, and repeats until no DIP is left. Every key that remains is then correct. The implementation uses CaDiCaL through PySAT, with constant folding and structural hashing so the copies share all key-independent logic. Attack time is the DIP loop only. Success requires the recovered key to be **proven equivalent** to the original circuit.

**Benchmarks:** the ISCAS-85 circuits `c6288` (16×16 multiplier, 2,416 gates) and `c7552` (adder/comparator, ~4,000 gates), plus the three CPU blocks. Each circuit was locked at several LUT counts with all four strategies. `random` uses 5 seeds and reports the median. The `lutlock*` strategies are deterministic. Timeout: 3 hours. The grid ran on a 12-core Linux desktop (136 attacks).

**The scaling study** asks whether the advantage of placement over random grows with the amount of logic locked. It runs the same attack on three series of circuits, each locked at 1, 2, 3 and 5 % of its gates with all four strategies. Timeout: 1 hour. 328 attacks in total, 10 in parallel.

| Series | Circuits (gates) | What it tests |
|---|---|---|
| processor | `ctrl_com` (40), `ctrl_id` (108), `stage_com` (2,123), `cpu_scan` (9,811) | growing scope of the LC2K itself: control blocks, then the whole execute/memory/writeback stage, then the whole CPU |
| alu | `alu8`, `alu16`, `alu32` (123 / 254 / 511) | the LC2K ALU at three widths |
| multiplier | `mult4` … `mult16` (68 / 342 / 812 / 1,508) | the logic a full-scale core adds that LC2K lacks |

`cpu_scan` is the whole CPU with every flip-flop cut at the scan chain: each of its 939 flops becomes an input (its current state) and an output (its next state). That is the circuit an attacker sees who can read and write all state through scan, the strongest oracle a working chip offers. The ALU and multiplier benchmarks are in `benchmarks/scaling/`.

**The Trojans** (built only with `-DTROJAN`, kept outside `verilog/`):

| Trojan | Trigger | Payload |
|---|---|---|
| T1 | `nand` with regA = regB = 7 in slot 0, detected **from the decoder's output** | flips bit 0 of the result |
| T1B | the same trigger, detected **from the raw opcode bits** in the fetch buffer | the same |
| T2 | time bomb: after 2^16 committed BEQ instructions | forces the CPU to halt |

---

## 5. Results

### 5.1 Correctness

Every build in §4.1 passes 36/36 cycle-exact, both formal proofs succeed, and all 88 tests pass. With the correct key, the locked CPU cannot be told apart from the original.

### 5.2 SAT attack: median time in seconds (number of DIPs)

A DIP (distinguishing input pattern) is an input that the SAT solver chooses because the keys still in the running disagree on its output. The attacker applies it to a working chip, reads the correct output, and eliminates every key that gives a different result. The DIP count is how many such inputs the attack needed before every key left would unlock the LUTs correctly.


| Circuit | LUTs | random | lutlock | lutlock_fill | **lutlock_wide** |
|---|---|---|---|---|---|
| c6288 | 24 (1 %) | 69 (18) | 0.32 (17) | 0.85 (14) | **91 (11)** |
| | 48 (2 %) | 79 (21) | 0.36 (17) | 1.6 (21) | **485 (24)** |
| | 72 (3 %) | 145 (22) | 7.1 (18) | 9.8 (25) | **not broken in 3 h** |
| | 120 (5 %) | 581 (30) | 302 (29) | 9,057 (38) | **not broken in 3 h** |
| c7552 | 35 | 1.4 | 0.88 | 1.1 | 1.5 |
| | 70 | 3.0 | 2.2 | 2.0 | 2.6 |
| | 105 | 5.6 | 3.5 | 3.4 | 5.3 |
| | 175 | 8.7 | 4.0 | 5.7 | **1,456** |
| decoder | 2 / 4 / 8 | ≤ 0.02 | ≤ 0.02 | ≤ 0.02 | ≤ 0.02 |
| ctrl_com | 4 / 8 / 12 | ≤ 0.05 | ≤ 0.05 | ≤ 0.02 | ≤ 0.03 |
| ctrl_id | 8 / 16 / 30 | ≤ 0.15 | ≤ 0.11 | ≤ 0.10 | ≤ 0.30 |

134 of 136 attacks finished. Every recovered key was proven equivalent (0 wrong keys, 0 errors). Only 36 of those keys were bit-for-bit equal to the real key; the rest differ but compute the same function. The 2 unfinished attacks are the `lutlock_wide` c6288 locks at 3 % and 5 %.

Findings:
1. **Results are reproduced on c6288, but only with `lutlock_wide`.** Random placement grows slowly (69 s → 581 s from 1 % to 5 % LUTs). `lutlock_wide` grows steeply and survives the 3-hour cap at 3 %. Absolute times differ from initial expectation because every SAT call on a multiplier is expensive; the comparable quantity is the shape of the curve.
2. **Where in the circuit the LUTs go matters more than how many there are.** `lutlock` and `lutlock_fill`, which also follow all four rules, are up to 200× **weaker than random** on c6288, because LUTs in small cones are learned from a few DIPs over few inputs. Concentrating LUTs in one wide cone is what creates the hardness.
3. **c7552 is weak for every strategy.** It has many inputs feeding many small cones. `lutlock_wide` pulls ahead only at the largest LUT count (167× over random).
4. **Every CPU control block falls in under 0.3 s, whatever the placement.** The deployed 48-bit lock falls in about 41 DIPs, around 0.04 s. These blocks are simply too small: the decoder has 4 inputs (only 16 patterns), and the largest block has 39 inputs and about 100 gates.
5. **Random placement breaks the other rules.** Random locks on c6288 had up to 18 adjacent LUT pairs and increased depth from 124 to 139. Every `lutlock*` lock keeps depth unchanged and has 0 adjacent pairs.

### 5.3 Wrong keys (no oracle)

| Key | Result on the 36 programs |
|---|---|
| Correct key | 36/36 pass |
| No key (unprogrammed chip) | 0/36: every program hits a memory fault |
| 1,000 random keys | **1,000/1,000 fail all 36 programs** (36,000 runs: 61 % memory fault, 21 % illegal instruction, 10 % hang, 8 % wrong result) |
| Each single-LUT-wrong key (180) | 92.8 % caught, 1.1 % equivalent (proven harmless), **6.1 % silent** |

Random wrong keys corrupt only a few percent of output bits at block level (2–9 %), but a single wrong control bit wrecks the pipeline within a few cycles.

The 6.1 % "silent" keys get one LUT wrong in a way no program ever exercises, so they pass all 36 programs while still being wrong. Seven of the 11 sit on one `ctrl_com` gate whose output is 1 on every traced cycle. This is the tension: rule 2 picks rarely-changing gates because they resist attack, and those are exactly the gates where a near-miss key goes unnoticed.

### 5.4 Trojans and the netlist probe

| Trojan | RTL CPU | Locked CPU, correct key |
|---|---|---|
| T1 (decoder output) | fires on `trojan_trigger`; passes the other 35 programs | the same |
| T1B (raw opcode bits) | fires; passes the other 35 | the same |
| T2 (BEQ time bomb) | fires on `beq_bomb` (halts after 72,822 instead of 80,005 instructions); passes all 36 | the same |

**Locking does not disable a Trojan.** A Trojan designed with full knowledge of the design works on the locked chip too. What locking *can* do is stop a foundry from **finding** the wire a trigger needs. The probe measures this. For every block output, it asks the SAT solver whether some wire in the locked netlist computes that signal **for every possible key**:

| Block (LUTs) | Outputs still locatable | Trojan signals still locatable |
|---|---|---|
| `ctrl_id` (8, deployed) | 34 / 38 | 4 / 4 |
| `ctrl_com` (4, deployed) | 10 / 15 | 2 / 2 |
| `ctrl_id` (34, full capacity) | 5 / 38 | 0 / 4 |
| `ctrl_com` (13, full capacity) | 0 / 15 | 0 / 2 |

With the deployed lock, every signal the Trojans use can still be located. The cause is that `lutlock_wide` concentrates LUTs in one cone, which is good against the SAT attack but leaves the other outputs visible. Hiding outputs from a structural search requires LUTs spread over many cones, and at these block sizes that means filling the blocks to capacity.

Two limits apply whatever the placement:
- **Bypass.** The decoded signals depend only on the 4 raw opcode bits, which also sit unlocked in the fetch buffer. The ISA is public, so an attacker can build their own comparator. T1B does exactly this and fires on the locked CPU.
- **Oracle.** An attacker who buys one working chip recovers a working key in under 0.1 s (§5.2), after which nothing is hidden.

### 5.5 Scaling study: does placement matter more as the locked logic grows?

Median seconds to a proven key, at 1 / 2 / 3 / 5 % of the gates as LUTs (random: median of 5 seeds). *TO* = not broken in 1 hour.

| Circuit (gates) | random | lutlock | lutlock_fill | **lutlock_wide** |
|---|---|---|---|---|
| `ctrl_com`, `ctrl_id` (40, 108) | ≤ 0.03 | ≤ 0.03 | ≤ 0.02 | ≤ 0.04 |
| `stage_com` (2,123) | 1.3 / 2.0 / 2.8 / 4.5 | 0.4 / 0.5 / 0.7 / 1.9 | 1.2 / 2.0 / 2.6 / 2.9 | 1.6 / 2.4 / 1.9 / **TO** |
| `cpu_scan` (9,811) | 23 / 36 / 51 / 84 | 11 / 14 / 16 / 31 | 14 / 20 / 25 / 48 | 9.5 / **TO** / **TO** / **TO** |
| `alu8` … `alu32` | ≤ 0.37 | ≤ 0.07 | ≤ 0.19 | ≤ 0.17 |
| `mult8` (342) | 0.15 / 0.31 / 0.57 / 0.92 | ≤ 0.15 | ≤ 0.15 | 0.08 / 0.07 / 0.17 / 0.37 |
| `mult12` (812) | 1.0 / 1.4 / 2.5 / 5.8 | ≤ 1.4 | 0.3 / 0.3 / 0.5 / 59 | 0.2 / 0.4 / 0.9 / 8.4 |
| `mult16` (1,508) | 2.0 / 6.9 / 7.9 / 21 | ≤ 2.3 | 0.4 / 1.2 / 46 / **TO** | 0.7 / 4.5 / 260 / **TO** |

All 322 finished attacks recovered a key proven equivalent; 0 errors. The full table, with time per DIP, is printed by `make scaling-summary`.

Findings:
1. **The same LUT share that is useless on a control block holds the whole core for an hour.** On `ctrl_*`, every strategy falls in milliseconds. On the whole CPU, `lutlock_wide` with 2 % of the gates (196 LUTs, 784 key bits) is not broken in 1 hour, while random placement of the same LUTs falls in 36 s. That is more than 99× (more than 43× at 5 %, where random takes longer). On `stage_com` the cutoff is 5 % (106 LUTs): random takes 4.5 s, `lutlock_wide` is unbroken (more than 799×).
2. **What matters is the absolute number of LUTs that can be concentrated in one wide cone, and that grows with the design.** On `stage_com`, all 106 LUTs sit in the logic of the write-back value: the ALU result, the memory address and the forwarding muxes, 232 inputs wide. On `cpu_scan`, they sit in the next-PC logic (the PC+1 and branch-target adders and their muxes). At 1 % (98 LUTs) the whole core still falls in 9.5 s; at 196 LUTs it holds. A full-scale core has 10–100× more gates, so even 1 % of it is thousands of LUTs.
3. **Two different kinds of hardness.** On the processor, each SAT query stays cheap (0.2–0.7 s), but the attack needs a huge number of them: 4,866 to 18,651 DIPs and still not finished, against 210–633 DIPs for random. Each DIP rules out only a few keys. On the multiplier, the attack needs few DIPs (27–43) but each SAT query takes minutes. This matches the c6288 result in §5.2.
4. **Width alone does not create hardness.** The ALU stays under 0.4 s at every width and share, because adders and bitwise logic are easy for SAT. The multiplier advantage appears only at 16×16 (33× at 3 %, more than 172× at 5 %); at 8×8 and 12×12, placement is *faster* than random.
5. **Only `lutlock_wide` scales.** `lutlock` and `lutlock_fill` follow the same four rules and are faster to break than random on every processor circuit. That is the same lesson as §5.2: the rules decide which gates are allowed, and concentration decides the strength.

### 5.6 Area and logic depth of each placement

Every lock attacked in §5.2 and §5.5 (464 locks) was rebuilt exactly as the attack built it and synthesized with the `yosys/synth.sh` flow and gate set. The unlocked circuit went through the same flow. *Area* = extra cells after synthesis, as % of the unlocked cells; random = median of 5 seeds. A LUT2 synthesizes to 3 MUX cells and a LUT3 (replacing a MUX) to 7. On top of that, synthesis cannot simplify logic across a LUT. Key storage (about 4 cells per key bit, §2.4) is not included.

Extra area with up to 5 % of the gates as LUTs (figure: `results/area.png`):

| Circuit (unlocked cells) | LUTs | random (seed range) | lutlock | lutlock_fill | **lutlock_wide** |
|---|---|---|---|---|---|
| `cpu_scan` (10,096) | 491 | +21.8 % (18.9–23.7) | +10.8 % | +18.8 % | **+8.4 %** |
| `stage_com` (2,132) | 106 | +13.8 % | +14.7 % | +13.4 % | **+8.7 %** |
| c6288 (1,407) | 120 | +35.2 % | +26.4 % | +26.2 % | **+16.6 %** |
| c7552 (859) | 175 | +119.4 % | +106.4 % | +94.9 % | **+91.3 %** |
| `mult16` (1,510) | 75 | +11.1 % | +11.5 % | +10.4 % | +11.4 % |
| `alu32` (535) | 26 | +9.2 % | +4.7 % | +12.2 % | +8.4 % |
| deployed lock: `ctrl_id` (100) / `ctrl_com` (39) | 8 / 4 | +33.0 % / +25.6 % | +21.0 % / +23.1 % | +21.0 % / +23.1 % | +31.0 % / +20.5 % |

Every row, LUT count and the depth columns are printed by `make area-summary`.

Findings:
1. **Concentrated placement is also the cheapest on large circuits.** On the whole CPU, `lutlock_wide` costs +8.4 % against +21.8 % for random with the same 491 LUTs; it is the cheapest strategy on `cpu_scan`, `stage_com`, c6288 and c7552. Two reasons: random picks many multiplexers, which become LUT3s (162 of 491 on `cpu_scan` seed 1, against 0 for `lutlock_wide`), and LUTs scattered across the design block more of the synthesizer's optimizations. Over all 464 locks, the median cost per LUT is 2.1 extra cells for `lutlock_wide` and 2.5 for random (the LUT2 alone is 2).
2. **On the ALU and the multipliers, the strategies cost about the same** (within a few points, no consistent order).
3. **The deployed lock costs +39 cells, +0.5 % of the CPU (7,753 cells).** That is +31 % of `ctrl_id` and +21 % of `ctrl_com`, more than the +15 % / +20 % LUT-cell estimate of §2.3, because synthesis can no longer merge logic around the LUTs. The 194-cell key store (+2.5 %) costs more than the LUTs.
4. **Large-scale locking costs real area.** The 491-LUT lock that holds the whole CPU for an hour (§5.5) adds about 840 cells (+8.4 %), plus a key store for 1,964 key bits.
5. **Logic depth after synthesis.** On the circuits built by the project's Yosys flow (LC2K, ALU, multipliers), `lutlock_wide` never made the critical path longer (0 of 50 locks), `lutlock` once (+1), `lutlock_fill` 6 times (at most +2) and random 97 of 250 times (up to +9). On the ISCAS circuits, rule 4 is checked on the original `.bench` netlist, which synthesis restructures heavily (c6288: 2,416 gates and depth 124 become 1,407 cells and depth 73). There, locks deepen the synthesized circuit by up to +7 (`lutlock_wide`), +24 (`lutlock_fill`) and +25 (random). Rule 4 only holds if it is checked on the netlist that is actually built.

Caveats: cells are counts of simple gates, not µm², and depth is in gates, not ns. Re-synthesis adds a little noise (a few cells either way, sometimes a lower count with more LUTs), so differences of 1–2 points are not meaningful.

---

## 6. Implications

1. **LUT-Lock can be strong, but only with the right placement.** On a large arithmetic circuit (c6288), concentrating LUTs in the widest output cone gives the steep growth in attack time the paper promises. A literal reading of rule 1 (spread LUTs across the smallest cones) is **worse than no rules at all**. Rule 1 should be read as "keep the LUTs in the logic of few outputs", not "visit many small outputs".
2. **Processor control logic is too small to protect this way on its own.** Decoders and control blocks have few inputs and small cones, so an oracle attack breaks them in milliseconds for any placement. The lock still stops overproduction by an attacker *without* a working chip: every random key fails every program. But it gives no SAT resistance against an attacker *with* one.
3. **Locking the whole core changes that, and the trend points to full-scale processors.** With the whole CPU as the target and full scan access for the attacker, 2 % of the gates placed by `lutlock_wide` resist the SAT attack for over an hour, where random placement falls in under a minute (§5.5). The strength comes from the number of LUTs packed into one wide datapath cone, which grows with design size. Multipliers, present in full-scale cores and absent in LC2K, add a second, per-query kind of hardness.
4. **The design goals pull against each other.** SAT resistance wants LUTs concentrated; hiding Trojan targets wants them spread out; corruptibility wants gates that are often exercised; rule 2 wants gates that rarely change. A real deployment must choose its threat and place for it, and no single placement serves all of these goals.
5. **Locking the decoder does not lock the instruction.** If the raw instruction bits are visible elsewhere in the netlist, an attacker can rebuild any decoded signal from them. A design that relies on locking its decoder must also hide or encode those raw bits.
6. **Verification is part of the security.** Every claim here rests on equivalence proofs and byte-exact regressions, not on spot checks. The project found real problems this way: a key leak through netlist comments, a rule-3 bypass through inverters, an attack-success check that timed out on multipliers, and a build rule that silently produced a Trojan-free "locked Trojan" CPU on macOS.

### Honest caveats
- The 4-input decoder can be brute-forced whatever the placement. Its security numbers are reported for completeness only.
- The LC2K ISA is public, which is what makes the bypass possible.
- The SAT attack was cross-checked by brute force on `c17` and by two independent equivalence checkers, but not against the reference `sld` tool.
- Attack timings come from parallel jobs on one machine. The gaps that drive the conclusions are at least 10×.
- A timeout is a lower bound on attack time, not a proof of security. The scaling study used a 1-hour cap and one placement per `lutlock*` strategy.
- On the processor, the hardness comes from a huge DIP count: each wrong key is wrong on only a few inputs. Locks with that behaviour are the ones that approximate attacks (AppSAT, which settles for a key that is almost always right) and removal attacks target. Those attacks were not run here.
- The scan-cut model gives the attacker every flop. Real scan chains are often locked or compressed, which only makes the attack harder.
- Key storage (§2.4) closes the pin, board-flash, serial-load power and overwrite leaks. It is modelled in simulation only (the OTP is a behavioural model), and it does not protect the key once it is loaded: scan, probing and a foundry Trojan remain open.

---

## 7. Reproducing

Run these on the Mac with at most 4 parallel jobs. Run the attack grid on a larger machine.

```bash
make -j4 regress regress.gate regress.hsyn regress.syn   # functional builds, 36/36 each
make lock && make -j4 regress.locked                     # lock the CPU, run with the correct key
make -j4 regress.locked KEY=none                         # unprogrammed chip: 0/36
make test-key-store                                      # key storage: OTP share + board blob
make equiv-gate equiv-locked pytest                      # formal proofs and model tests
make attack-summary                                      # SAT-attack table from results/attack.csv
make attack                                              # re-run the grid (hours; JOBS in attack_grid.py)
make scaling-summary                                     # scaling-study table from results/scaling.csv
make scaling-plot                                        # slide figure from results/scaling.csv -> results/scaling.png
make scaling                                             # re-run the scaling study (hours; JOBS in scaling.py)
make area-summary area-plot                              # area/depth table and figure from results/area.csv
make area                                                # re-measure area of every attacked lock (~10 min; JOBS in area.py)
make wrongkey                                            # wrong-key study (~10 min at 8 jobs)
make trojan                                              # Trojan simulation + netlist probe (~2 min)
```

| Data | File |
|---|---|
| SAT-attack grid | `results/attack.csv` |
| Scaling study | `results/scaling.csv`, figure `results/scaling.png` |
| Area and depth | `results/area.csv`, figure `results/area.png` |
| Wrong-key study | `results/wrongkey.csv` |
| Block metrics | `results/block_metrics.csv` |
| Deployed lock (contains the key and the simulated chip's shares) | `build/lock/` |
