# Hiding Control Logic in Blank LUTs: An Experimental Study of LUT-Lock on a Pipelined Processor

*A study of logic locking with look-up tables. It covers LUT insertion on the gate netlist, placement,
correctness, functional corruption, the oracle-guided SAT attack, and hardware-Trojan
localisation.*

---

## Abstract

Logic locking tries to protect an integrated-circuit design from an untrusted foundry by making
the manufactured netlist useless without a secret key, which is loaded only after fabrication.
**LUT-Lock** does this by replacing a few carefully chosen logic gates with blank, programmable
look-up tables (LUTs). The LUT configuration bits are the key. Because the LUTs *are* the design's
gates, rather than extra key gates added to them, there is no separable locking block to remove.
The security of the method rests on *placement*: which gates become LUTs.

We apply LUT-Lock to the gate-level control logic of a 2-wide, 3-stage, in-order LC2K processor
and evaluate it on four fronts:

1. **Correctness.** We formally prove the locked design equivalent to the original under the
   correct key. With the 48-bit key loaded, all 36 test programs reproduce the reference outputs
   cycle-exactly.
2. **Functional corruption.** 1000 out of 1000 random keys fail every one of the 36 programs.
   Of the 180 keys that are wrong in exactly one LUT, 92.8 % are caught by the regression,
   1.1 % are provably equivalent, and 6.1 % are *silently wrong*: functionally different, yet
   they pass every test.
3. **SAT-attack resistance.** On the ISCAS-85 multiplier c6288 we reproduce the qualitative claim
   of the method. Placing every LUT in the *widest* output cone raises the attack time from
   minutes (random placement) to more than 3 hours (the time limit) at only 3 % of the gates.
   Two other strategies that also follow the placement rules turned out *weaker than random*.
   On the processor's control blocks, every lock falls in under 0.3 s whatever the placement,
   because the blocks are too small.
4. **Trojan localisation.** With the deployed lock, a foundry holding only the locked netlist
   can still locate every signal our Trojans need, for every possible key. Hiding them needs the
   LUTs spread over many cones, which conflicts with the concentration that defeats the SAT
   attack. Separately, a Trojan can bypass the locked logic altogether by decoding the raw
   instruction bits itself. We demonstrate such a Trojan on the locked chip.

The study shows two tensions in LUT-Lock. The first is between SAT resistance and corruptibility.
The second is between concentrating LUTs (against the SAT attack) and spreading them (against
Trojan localisation).

---

## 1. Introduction

### 1.1 The problem

Modern chips are rarely made by the people who design them. The design leaves the company as a
netlist, a complete list of gates and wires, and goes to a foundry that may sit in another
jurisdiction and serve many customers. Everything about the design is visible to that foundry.
A dishonest foundry, or a dishonest employee inside it, can:

- **overproduce**: fabricate more chips than ordered and sell the surplus;
- **clone**: reuse the design under another name;
- **reverse-engineer**: recover the design's function and intellectual property;
- **insert a hardware Trojan**: add a small, hidden circuit that misbehaves under a rare condition.

*Logic locking* answers all four with one idea: send the foundry a netlist that only works with a
secret the foundry never sees.

### 1.2 The idea of LUT-Lock

```mermaid
flowchart LR
    D["Design house<br/>(trusted)"] -->|"locked netlist<br/>(LUTs blank)"| F["Foundry<br/>(untrusted)"]
    F -->|"manufactured chips<br/>(do not work)"| L["Activation lab<br/>(trusted)"]
    L -->|"key loaded into<br/>each good chip"| M["Market:<br/>working chips"]
    D -. "key: never leaves<br/>trusted hands" .-> L
```

A LUT is a tiny memory that can implement *any* Boolean function of its inputs. If an AND gate is
replaced by a 2-input LUT, the foundry sees "some function of these two wires". It cannot tell
that the function is AND. The four configuration bits that make it an AND are part of the key.
They are written into the chip after manufacture, in a trusted facility.

Earlier locking schemes inserted extra XOR/XNOR "key gates". These are broken in seconds by the
oracle-guided SAT attack (Section 2.3). The point-function schemes that followed resist the SAT
attack, but they add a distinct block of logic that an attacker can find and cut out. LUT-Lock
claims a middle path:

- the hidden logic *is* the original logic, so there is nothing to remove;
- with good placement, the SAT attack becomes slow.

### 1.3 Questions studied

| | Question | Section |
|---|---|---|
| Q1 | Can a real processor be locked with LUTs **without changing its behaviour or speed**? | 4–5 |
| Q2 | How badly does a **wrong key** break it? Are there near-miss keys that still pass? | 6 |
| Q3 | Does **placement** slow the SAT attack, as the method claims, and by how much? | 7 |
| Q4 | Can a foundry with only the locked netlist still **plant a targeted Trojan**? | 8 |

### 1.4 Summary of findings

| Finding | Evidence |
|---|---|
| Locking is behaviour- and timing-neutral when done carefully | 36/36 programs cycle-exact; formal equivalence; logic depth unchanged |
| A wrong key is fatal, but near-miss keys can hide | 1000/1000 random keys fail all programs; 6.1 % of single-LUT errors are silent |
| *Where* the LUTs go matters more than following the rules | Widest-cone placement: > 3 h on c6288; rule-following round-robin placement: 0.3 s |
| Small blocks cannot be protected against the SAT attack | Every processor lock: < 0.3 s |
| The placement that resists the SAT attack leaves Trojan targets exposed | Deployed lock: 0 of 6 Trojan signals hidden |
| The raw instruction bits are a bypass the lock cannot close | Trojan T1B fires on the locked chip |

---

## 2. Background and threat model

### 2.1 Netlists and cones

After synthesis a design is a **netlist**, a directed acyclic graph of logic gates between
primary inputs (PIs) and primary outputs (POs). Flip-flops cut the graph into combinational
blocks. Two structural notions are used throughout:

- The **fan-in cone** of an output is every gate that can influence that output. Its **width**
  is the number of primary inputs it depends on.
- The **reach** of a gate is the number of outputs whose cones contain it.

```mermaid
flowchart LR
    subgraph PIs
      i1((x1)); i2((x2)); i3((x3)); i4((x4))
    end
    i1 --> g1[AND]; i2 --> g1
    i2 --> g2[OR]; i3 --> g2
    g1 --> g3[XOR]; g2 --> g3
    i3 --> g4[NAND]; i4 --> g4
    g3 --> o1((y1))
    g2 --> g5[AND]; g4 --> g5
    g5 --> o2((y2))
```

In this example the cone of `y1` is {AND, OR, XOR} and has width 3 (x1, x2, x3). The OR gate has
reach 2, since it feeds both `y1` and `y2`.

### 2.2 Signal probability

The **signal probability** *p1* of a wire is the fraction of the time it is 1. A wire with
*p1* ≈ 0.5 changes often. A wire with *p1* ≈ 0 or ≈ 1 almost never takes its "rare" value.
For a SAT attacker, a gate whose output is almost always the same is hard to probe: few inputs
show its true behaviour.

The value of *p1* depends on what the inputs look like. Uniformly random inputs are the textbook
choice. In a processor they are badly misleading: a control flag like "illegal instruction" or
"memory fault" is almost never set in real execution, but random inputs set it about half the
time. Section 4.3 shows how much this matters.

### 2.3 The oracle-guided SAT attack

The SAT attack (Subramanyan, Ray and Malik, 2015) is the reference attack on logic locking. It
assumes:

1. the attacker has the **locked netlist** (the foundry made it);
2. the attacker has **one working chip**, bought on the open market, to use as an *oracle*. Any
   input can be applied to it and the correct output read back;
3. the attacker can reach internal state through the **scan chain**. Each combinational block
   can therefore be attacked on its own, as a pure function.

The attack keeps a set of "still-possible" keys, represented implicitly by a SAT formula, and
repeatedly finds an input that splits that set. Section 7 describes it in detail. What matters
here is that its cost has two parts:

- the **number of iterations** (distinguishing inputs, DIPs), and
- the **cost of each SAT call**.

A locking scheme resists the attack only if it makes one of these large.

### 2.4 Hardware Trojans

A Trojan has a **trigger** (a rare condition) and a **payload** (the harm). To stay hidden from
testing, the trigger must be rare. To be useful to an attacker, it is usually *targeted*, for
example "when this instruction executes". A targeted trigger needs the attacker to **locate** the
wire that carries the condition. That is the step LUT-Lock tries to block: if the relevant logic
is hidden in LUTs, the attacker cannot know which wire means what.

### 2.5 Threat model used in this study

| Capability | Assumed? | Used in |
|---|---|---|
| Full locked netlist (gates, wires, LUT positions) | yes | all sections |
| Knowledge of the LUT configuration (key) | **no** | — |
| A working chip as an oracle | yes for the SAT attack, no for the Trojan probe | 7, 8 |
| Scan access (attack blocks one at a time) | yes | 7 |
| The public instruction-set specification (LC2K) | yes | 8.5 |

---

## 3. Experimental platform

### 3.1 The processor and its control logic

The target is VeriSimple2K, a 2-wide, in-order, 3-stage (fetch, decode/issue, commit) processor
for the LC2K instruction set: 32-bit instructions, a 4-bit opcode, 10 legal opcodes. The method
is meant for the logic that *decides*: the instruction decoder, ALU control and branch logic. We
first refactored the processor so that all such decisions live in two purely combinational
blocks, which are the lock targets:

| Block | Role | PIs → POs | Gates | Depth | Largest cone |
|---|---|---|---|---|---|
| `ctrl_id` | two instruction decoders, dual-issue, hazard and stall logic | 39 → 38 | 108 | 14 | 89 gates |
| `ctrl_com` | branch resolution, commit, memory command, exceptions | 33 → 16 | 40 | 10 | 25 gates |

Both blocks together are about 2 % of the processor's roughly 7,500 gates. As the results show,
this smallness is the most important fact about the processor experiments.

Two structural features are worth noting now:

- **`ctrl_id` has one dominant cone.** Its dispatch-count output depends on 89 of the 108 gates;
  `valid[1]` on 85. Every other output has a cone of 17 gates or fewer, and most of those are
  4-input opcode decoders.
- **The opcode decoder has only 4 inputs.** It has 16 possible input patterns, so an attacker
  with a working chip can simply try them all, however the LUTs are placed.

### 3.2 Benchmarks

To compare with the method's published results we also lock two standard ISCAS-85 circuits:

| Circuit | Function | Gates (2-input) | PIs | POs |
|---|---|---|---|---|
| c6288 | 16 × 16 multiplier | 2,416 | 32 | 32 |
| c7552 | 32-bit adder / comparator | 4,042 | 207 | 108 |

Multi-input gates in c7552 are split into chains of 2-input gates (3,512 gates become 4,042), so
that every candidate becomes a LUT2.

### 3.3 A trusted gate-level baseline

LUT-Lock operates on a gate netlist, not on readable source code. Before any LUT was inserted we
built a chain of checks so that every later change could be judged against something trusted.

```mermaid
flowchart LR
    R["Reference processor<br/>(source level)"] -->|"36 programs,<br/>byte-identical"| G["Processor with gate-level<br/>ctrl_id / ctrl_com"]
    R -->|"formal miter,<br/>all inputs"| G
    G -->|"36 programs,<br/>byte-identical"| L["Processor with locked<br/>blocks + correct key"]
    G -->|"formal miter,<br/>all inputs"| L
```

1. **Synthesis.** The two blocks were synthesized with Yosys to a small gate set (AND, NAND, OR,
   NOR, XOR, XNOR, ANDNOT, ORNOT, MUX, NOT).
2. **Drop-in.** The processor was rebuilt with these netlists in place of the source-level
   blocks. All 36 test programs produced byte-identical register writes, memory images, cycle
   counts, pipeline traces and outputs.
3. **Formal equivalence.** A *miter* (Figure 1) proved each netlist equal to its source for
   every input, not just the tested ones. A deliberately broken netlist (one AND changed to OR)
   made the proof fail, as it should.
4. **A trusted software model.** All later tools (placement, attack oracle, wrong-key study,
   Trojan probe) simulate netlists in Python. That model was checked against the Verilator
   simulator (4,096/4,096 random vectors) and against Yosys's own gate counts and depths.

**Figure 1: the miter.** A SAT solver searches for an input on which two circuits disagree. If
none exists (UNSAT), the circuits are equivalent. This construction is used for every proof in
this study and is also the core of the SAT attack.

```mermaid
flowchart LR
    X((inputs X)) --> A["circuit A"]
    X --> B["circuit B"]
    A --> C{{"XOR each<br/>output pair"}}
    B --> C
    C --> O{{"OR all"}}
    O --> S["SAT solver:<br/>can this be 1?"]
    S -->|"UNSAT"| E["A ≡ B"]
    S -->|"SAT"| D["counterexample X"]
```

---

## 4. Method: LUT-Lock as implemented

### 4.1 The LUT primitive

A *k*-input LUT holds 2^*k* configuration bits and outputs the one addressed by its inputs:
out = cfg[{c, b, a}]. Here *a* is the first input pin of the gate being replaced. Fixing this
bit order matters, because the hardware, the Python model, the attack netlists and the key file
must all agree on it.

```
                 cfg[3]  cfg[2]  cfg[1]  cfg[0]     ← key bits (4 per LUT2)
                    │       │       │       │
                 ┌──┴───────┴───────┴───────┴──┐
       b ───────►│         4 : 1 selector      │───► out = cfg[{b,a}]
       a ───────►│      address = (b, a)       │
                 └─────────────────────────────┘
```

| Configuration (cfg[3..0]) | Function | Configuration | Function |
|---|---|---|---|
| 1000 | AND | 0111 | NAND |
| 1110 | OR | 0001 | NOR |
| 0110 | XOR | 1001 | XNOR |
| 0010 | a AND NOT b | 1011 | a OR NOT b |
| 0000 | constant 0 (blank) | 1111 | constant 1 |

The **correct key** for a LUT is simply the truth table of the gate it replaced. A LUT2 has 16
possible configurations, so each one hides one of 16 functions; a LUT3 hides one of 256.

### 4.2 Key storage and delivery

The key sits in a 48-bit serial shift register, filled through two new processor pins
(shift-enable and serial data) while the core is held in reset. Two design rules protect it:

- **Reset clears the register to zero, never to the key.** An unprogrammed chip has every LUT
  at constant 0, and the key appears nowhere in the manufactured design.
- **The locked netlist is never synthesized with the key as constants.** If it were, synthesis
  would simplify each LUT back into the original gate and the lock would vanish.

Loading takes 48 cycles during reset. Our testbench ends the loading on the same clock edge on
which the original design released reset, so every timing-sensitive output stays cycle-exact.

### 4.3 Measuring signal probability on the real workload

Rule 2 (Section 4.4) needs *p1* for every gate. We recorded the inputs and outputs of both
control blocks on every cycle of all 36 test programs, **100,815 cycles** in total, and
simulated each gate on that trace. Before using the trace we checked that it is faithful: the
netlist, fed the traced inputs, reproduces the traced outputs on all 100,815 cycles.

The choice of input distribution makes a large difference:

| Input distribution | `ctrl_com` gates with *p1* ≤ 0.1 or ≥ 0.9 |
|---|---|
| uniform random | **0** of 37 |
| real workload | **22** of 37 |

Under uniform inputs, rule 2 would see nothing worth preferring. Under the real workload, more
than half of `ctrl_com` is strongly skewed, because exceptions, halts and memory faults almost
never happen.

### 4.4 The four placement rules

The method gives four rules for choosing which gates become LUTs. Each is a heuristic against
the SAT attack or a guard on cost.

| Rule | Statement | Rationale | Implementation |
|---|---|---|---|
| R1 | Prefer logic that feeds **few outputs** | A LUT observed through many outputs leaks its function faster | rank candidates by reach |
| R2 | Prefer gates with *p1* **far from 0.5** | Rare values are hard for the attacker to excite | tie-break on \|*p1* − 0.5\|, workload *p1* |
| R3 | **No LUT adjacent to a LUT** | Two adjacent LUTs can merge into one larger unknown, and the pair stands out structurally | reject a candidate that drives or is driven by a LUT, **looking through inverters and buffers** |
| R4 | Stay **off the critical path** | A LUT is slower than a gate; the chip must not slow down | unit-delay model (LUT2 = 2, LUT3 = 3); reject if block depth would grow |

Under R3 and R4 a block can only hold a limited number of LUTs: at most **34** in `ctrl_id` and
**13** in `ctrl_com`. We call this the *capacity*.

An early version of R3 only checked direct neighbours. A review found a lock with
LUT → inverter → LUT. An inverter can be absorbed into a LUT at no cost, so this pair is
effectively adjacent. The check now looks through inverter and buffer chains.

### 4.5 Placement strategies

The rules say what makes a gate a good candidate, but not **in what order to fill the cones**.
That turned out to be the decisive choice. We evaluated four strategies:

```mermaid
flowchart TB
    subgraph S1["lutlock (round-robin)"]
      direction LR
      a1["cone A<br/>(small)"]:::lut --- a2["cone B<br/>(small)"]:::lut --- a3["cone C<br/>(wide)"]:::lut
    end
    subgraph S2["lutlock_fill (smallest first)"]
      direction LR
      b1["cone A<br/>(small): full"]:::lut --- b2["cone B<br/>(small): full"]:::lut --- b3["cone C<br/>(wide)"]
    end
    subgraph S3["lutlock_wide (widest first)"]
      direction LR
      c1["cone A<br/>(small)"] --- c2["cone B<br/>(small)"] --- c3["cone C<br/>(wide): full"]:::lut
    end
    subgraph S4["random"]
      direction LR
      d1["anywhere,<br/>no rules"]:::lut
    end
    classDef lut fill:#f6d38b,stroke:#a8741a,color:#000
```

| Strategy | Order | Rules |
|---|---|---|
| `random` | *n* gates uniformly at random | none (the published baseline) |
| `lutlock` | visit outputs in order of cone size, smallest first; take the best legal gate of each cone; repeat round-robin | R1–R4 |
| `lutlock_fill` | fill the smallest cone with every legal LUT, then the next cone | R1–R4 |
| `lutlock_wide` | fill the cone that depends on the **most primary inputs** first, then the next widest | R2–R4 inside the cone |

`lutlock` is the most literal reading of the rules, and it was our first implementation.
Section 7 shows it is *weaker than random*. A closer reading of the method's own illustration
(all LUTs inside the logic of a single output) led to `lutlock_wide`, which is the strategy
deployed on the processor.

### 4.6 The locking tool

```mermaid
flowchart TD
    N["Gate netlist<br/>(from synthesis)"] --> P
    T["Workload traces<br/>(100,815 cycles)"] --> P
    P["Placement<br/>(strategy + rules R1–R4)"] --> E["Swap chosen gates for LUTs;<br/>key = their truth tables"]
    E --> V1{"Simulation:<br/>locked + key == original<br/>on 16,384 random vectors<br/>and all traced cycles?"}
    V1 -->|yes| V2{"SAT proof:<br/>locked + key ≡ original<br/>for every input?"}
    V2 -->|yes| V3{"Zero key provably<br/>different?"}
    V3 -->|yes| V4{"Attack-format netlist<br/>round-trips?"}
    V4 -->|yes| W["Write locked netlist,<br/>key, report"]
    V1 -->|no| X["Abort:<br/>write nothing"]
    V2 -->|no| X
    V3 -->|no| X
    V4 -->|no| X
```

The tool refuses to emit a lock it cannot verify. Two output-hygiene rules were added after an
internal security review:

- **No gate-type comments and no derived names on LUTs.** The first version annotated each LUT
  with the gate it replaced ("replaces a NAND"). Since the gate type *is* the correct
  configuration, those comments spelled out the whole key. LUTs are now anonymous, and a test
  checks that the emitted netlist does not leak the key.
- **Key material stays in the lab.** The correct key, the correct-key proof netlist and the
  report exist only on the design side. None of them is part of what the foundry receives.

### 4.7 The deployed lock

| Block | LUTs (capacity) | Key bits | Area before → after | Depth before → after | Adjacent LUT pairs |
|---|---|---|---|---|---|
| `ctrl_id` | 8 (34) | 32 | 108 → 124 (+15 %) | 14 → 14 | 0 |
| `ctrl_com` | 4 (13) | 16 | 40 → 48 (+20 %) | 10 → 10 | 0 |
| **total** | **12 LUT2** | **48** | | **unchanged** | **0** |

Area counts a gate as 1 and a LUT2 as 3 (roughly three 2-to-1 selectors); the 48 key flip-flops
come on top. Measured over the whole processor the overhead is negligible, because the locked
blocks are only about 2 % of it.

The gates replaced were:

| Block | Replaced gate types | Workload *p1* of the chosen gates |
|---|---|---|
| `ctrl_id` | OR, ANDNOT, OR, XNOR, XNOR, NAND, ORNOT, XNOR | 1.0, 0.10, 0.88, 0.83, 0.82, 0.80, 0.74, 0.69 |
| `ctrl_com` | ANDNOT, NAND, ORNOT, NAND | 1.0, 0.9997, 1.0, 1.0 |

The `ctrl_com` choices are extremely skewed, as R2 wants. The `ctrl_id` choices are less so,
because `lutlock_wide` is confined to the widest cone and must take the most skewed gates
*available there*. This is a deliberate trade, R1-style concentration over R2, motivated by
Section 7.

For contrast, a `random` lock of the same size also works with its own key, but it breaks the
rules it ignores: it included a LUT3, an adjacent LUT pair, and logic depth grew from 14 to 16
(`ctrl_id`) and from 10 to 12 (`ctrl_com`), so the chip would run slower.

---

## 5. Experiment 0: correctness of the locked processor

**Question.** With the correct key, is the locked processor *exactly* the original processor?

**Method.** Three independent checks, chosen so that none of them relies on another:

1. **Simulation:** all 36 programs on the locked processor with the key shifted in, compared
   byte-for-byte with the reference outputs (writes, final memory, cycle count, pipeline trace).
2. **Formal proof, engine 1:** a Yosys miter of the source-level block against the locked
   netlist with the key tied to its correct value.
3. **Formal proof, engine 2:** an independent CNF encoding solved by CaDiCaL, inside the
   locking tool.

**Results.**

| Check | Result |
|---|---|
| 36 programs, correct key | **36/36** cycle-exact |
| Formal proof (engine 1), both blocks | **equivalent** |
| Formal proof (engine 2), both blocks | **equivalent**; zero key proven different |
| Mutation test: swap two LUTs' key slices | proof **fails**, as it must |
| Unit tests: LUT bit order identical across hardware, model and attack format; each LUT's key = the replaced gate's truth table | pass |

**Answer to Q1.** Yes. LUTs can be inserted into the processor's control logic without changing
any observable behaviour, cycle timing or logic depth.

---

## 6. Experiment 1: what a wrong key does

**Question.** A lock is only useful if a wrong key yields a useless chip. How useless, and are
there "almost right" keys that pass?

**Why it matters.** Two goals pull against each other here. The owner wants **high
corruptibility**: any wrong key should break the chip visibly. The SAT-attack defence (R2)
deliberately picks gates that *rarely* show their behaviour. Those are exactly the gates where a
wrong configuration might go unnoticed.

### 6.1 Method

Each failing run is classified by how it failed:

| Class | Meaning |
|---|---|
| mem-fault | the processor accessed an invalid address and stopped |
| illegal | the processor believed it saw an illegal instruction |
| timeout | still running after 200,000 cycles |
| halt-wrong | halted, but with wrong results or at the wrong time |
| aborted | the simulation hit an impossible hardware state (e.g. two writes to one register in a cycle) |

We ran three key populations: the all-zero key (an unprogrammed chip), 1000 uniformly random
48-bit keys, and **every** key that is correct except for one LUT. The last population has
12 LUTs × 15 wrong configurations = 180 keys.

For single-LUT keys, a passing regression does not settle whether the key is wrong. We therefore
asked a SAT miter whether the block with that key is functionally identical to the original. This
splits single-LUT keys into three outcomes:

```mermaid
flowchart TD
    K["single-LUT-wrong key"] --> M{"SAT miter:<br/>block ≡ original?"}
    M -->|"yes"| EQ["equivalent<br/>(not really wrong)"]
    M -->|"no"| R{"all 36 programs<br/>pass?"}
    R -->|"no"| C["caught"]
    R -->|"yes"| S["silent<br/>(wrong, but undetected)"]
```

### 6.2 Results

**Unprogrammed chip:** 0/36 programs pass; every one stops with a memory fault.

**1000 random keys:** **1000/1000 fail all 36 programs.** Over the 36,000 runs:

| Failure class | Share |
|---|---|
| mem-fault | 61.2 % |
| illegal | 21.2 % |
| timeout | 10.1 % |
| halt-wrong | 7.5 % |
| aborted | 8 runs |

At the block level the damage is surprisingly *small*:

| Block | Output bits wrong (workload) | Cycles with ≥ 1 wrong output (workload) | Same, uniform inputs |
|---|---|---|---|
| `ctrl_id` | 3.8 % | 64.7 % | 2.3 % / 57.5 % |
| `ctrl_com` | 8.6 % | 81.5 % | 6.1 % / 70.5 % |

A few percent of wrong control bits is enough to wreck every program. A processor amplifies
control errors: one mis-resolved branch sends execution to garbage, one false "illegal" flag
stops the machine, and the state never recovers. This amplification is what lets a 48-bit lock
on 2 % of the gates disable the whole chip.

**Single-LUT-wrong keys (180):**

| Outcome | Count | Share |
|---|---|---|
| caught | 167 | 92.8 % |
| equivalent | 2 | 1.1 % |
| **silent** | **11** | **6.1 %** |

| Block | LUT | Replaced | Caught | Equivalent | Silent |
|---|---|---|---|---|---|
| `ctrl_id` | 0 | OR | 14 | 0 | 1 |
| `ctrl_id` | 1 | ANDNOT | 14 | 1 | 0 |
| `ctrl_id` | 2–5, 7 | OR, XNOR, XNOR, NAND, XNOR | 74 | 0 | 1 |
| `ctrl_id` | 6 | ORNOT | 14 | 1 | 0 |
| `ctrl_com` | 0 | ANDNOT | **8** | 0 | **7** |
| `ctrl_com` | 1–3 | NAND, ORNOT, NAND | 43 | 0 | 2 |

### 6.3 Analysis

- **Equivalent keys** exist because a LUT entry is irrelevant when its input combination can
  never occur in the circuit (a *satisfiability don't-care*). Changing that entry changes the
  key but not the function. This is why the attack's success criterion (Section 7.2) is
  functional equivalence, not bit equality.
- **Silent keys** are wrong only on input patterns that *never occurred* in the 100,815 traced
  cycles: each silent configuration is wrong on 0.000 % of them. Seven of the eleven sit on a
  single `ctrl_com` LUT whose output was 1 on *every* traced cycle. That is the most skewed gate
  in the design, which is exactly why R2 chose it.

This is the **corruptibility–resistance tension** in concrete numbers. R2 places LUTs where
behaviour is rarely visible, which slows the SAT attack. The same choice means some wrong keys
are rarely visible either. An attacker who settles for an *approximately* correct key (an
"approximate attack") gets a chip that passes normal tests 6.1 % of the time, per wrong LUT.

**Answer to Q2.** A wrong key is fatal: no random key yields a usable chip. Near-miss keys,
however, can be silently wrong, and they concentrate on the most skewed gates.

---

## 7. Experiment 2: the SAT attack

### 7.1 The attack in detail

The attacker encodes the locked circuit *C*(*X*, *K*) as a SAT formula, with the input *X* and
the key *K* as variables.

**Step 1: find a distinguishing input.** Build a miter of *two copies* of the locked circuit
that share the input but have independent keys *K*₁ and *K*₂, and ask the solver to make their
outputs differ:

```mermaid
flowchart LR
    X((X)) --> C1["C(X, K₁)"]
    X --> C2["C(X, K₂)"]
    K1((K₁)) --> C1
    K2((K₂)) --> C2
    C1 --> D{{"outputs differ?"}}
    C2 --> D
    D --> Q["SAT?"]
```

A satisfying assignment gives an input *X*ᵈ on which two still-possible keys disagree: a **DIP**.

**Step 2: query the oracle.** Apply *X*ᵈ to the working chip and read the true output *Y*ᵈ.

**Step 3: constrain.** Add to the formula two fresh copies of the circuit with *X* fixed to
*X*ᵈ, requiring *C*(*X*ᵈ, *K*₁) = *Y*ᵈ and *C*(*X*ᵈ, *K*₂) = *Y*ᵈ. Every key that answers
*X*ᵈ wrongly is now excluded, which can be a huge fraction of the key space at once.

**Step 4: repeat** until Step 1 is UNSAT. Then no input separates any two remaining keys, so
every remaining key computes the oracle's function. Any one of them is a correct key.

```mermaid
flowchart TD
    S(["all keys possible"]) --> F{"DIP exists?<br/>(miter SAT?)"}
    F -->|"yes: Xᵈ"| O["Yᵈ = oracle(Xᵈ)"]
    O --> A["add C(Xᵈ,K₁)=Yᵈ<br/>and C(Xᵈ,K₂)=Yᵈ"]
    A --> F
    F -->|"no (UNSAT)"| E["extract any K satisfying<br/>all constraints"]
    E --> V{"independent proof:<br/>C(·,K) ≡ original?"}
    V -->|"yes"| W(["attack succeeded"])
```

**A worked example: why small cones fall fast.** Take one LUT2 whose two inputs are primary
inputs and whose output is a primary output. Each DIP fixes one input pair (*b*, *a*), and the
oracle's answer reveals exactly one configuration bit. At most four DIPs reveal the whole LUT.
More generally, LUTs inside a cone of width *w* are settled by at most 2^*w* distinct DIPs over
that cone, and in practice far fewer, often with very easy SAT calls. **A LUT in a narrow cone is
cheap to attack, however skewed its signal probability.** This observation explains most of the
results below.

### 7.2 Implementation choices that keep the numbers honest

A weak attack implementation would flatter the defence. We deliberately made the attack strong:

- **Solver:** CaDiCaL 1.5.3, a state-of-the-art CDCL solver, one core per attack.
- **Constant propagation:** in each DIP copy the inputs are known constants, so any LUT whose
  data inputs are fixed collapses to a single key bit, and the surrounding logic simplifies.
- **Structural hashing:** every gate is canonicalised by its reduced truth table and shared
  wherever it recurs. The two miter copies and all DIP copies therefore share every piece of
  key-independent logic. Without this, the formula grows linearly with the number of DIPs.
- **Success = proven equivalence.** A returned key counts only if an independent SAT miter
  proves the unlocked circuit with that key equivalent to the original. Bit-equality is not
  required, because equivalent keys are legitimate (Section 6.3).
- **Validation of the attacker:** exhaustive brute force on the small c17 circuit confirmed the
  recovered keys. Every step of the encoding was checked against plain simulation. The fast
  equivalence check was cross-validated against an independent plain miter on two mid-size
  circuits.

**A pitfall worth recording.** In the first pilot, *every* c6288 attack timed out at 300 s. The
DIP loop had actually finished (one example: 10 DIPs in 11 s). The *success check* was the
problem: it was a plain miter of two multipliers. Multiplier equivalence is a classic
pathological SAT case, and the check took more than 90 s even for 8 LUTs. Re-using the hashed
encoding for the check, so that each correctly recovered LUT merges with the gate it replaced,
brought it to 3–17 s. Reported attack times count only the DIP loop.

### 7.3 Experimental design

| Factor | Levels |
|---|---|
| Circuit | c6288, c7552, `decoder`, `ctrl_com`, `ctrl_id` |
| LUT count | ISCAS: 1, 2, 3, 5 % of gates (c6288: 24/48/72/120; c7552: 35/70/105/175); `decoder` 2/4/8; `ctrl_com` 4/8/12; `ctrl_id` 8/16/30 |
| Strategy | `random` (5 seeds, median reported), `lutlock`, `lutlock_fill`, `lutlock_wide` (deterministic) |
| *p1* source | uniform for ISCAS (no workload exists); workload traces for the processor blocks |
| Time limit | 3 h (10,800 s) per attack |
| Platform | 12-core Linux desktop, 10 attacks in parallel, ≈ 3.5 h wall-clock for the whole grid, ≤ 310 MB per attack |

In total 136 attacks were run. **134 succeeded, and every recovered key was proven equivalent;
2 hit the time limit.** Only 36 of the 134 recovered keys were bit-identical to ours, which shows
how common equivalent keys are.

### 7.4 Results on the benchmarks

Median attack time in seconds, with the median number of DIPs in parentheses. "TO" means the
3-hour limit was reached.

| Circuit | LUTs | random | lutlock | lutlock_fill | **lutlock_wide** |
|---|---|---|---|---|---|
| c6288 | 24 (1 %) | 69 (18) | 0.32 (17) | 0.85 (14) | **91 (11)** |
| | 48 (2 %) | 79 (21) | 0.36 (17) | 1.6 (21) | **485 (24)** |
| | 72 (3 %) | 145 (22) | 7.1 (18) | 9.8 (25) | **TO (28 at limit)** |
| | 120 (5 %) | 581 (30) | 302 (29) | 9,057 (38) | **TO (30 at limit)** |
| c7552 | 35 (1 %) | 1.4 (54) | 0.88 (32) | 1.1 (27) | 1.5 (56) |
| | 70 (2 %) | 3.0 (94) | 2.2 (76) | 2.0 (52) | 2.6 (95) |
| | 105 (3 %) | 5.6 (120) | 3.5 (104) | 3.4 (77) | 5.3 (163) |
| | 175 (5 %) | 8.7 (163) | 4.0 (129) | 5.7 (71) | **1,456 (330)** |

![Attack time against number of LUTs, per circuit and strategy](../results/attack_times.svg)

### 7.5 Results on the processor

| Block | LUTs | Slowest attack, any strategy | DIPs (range) |
|---|---|---|---|
| `decoder` | 2 / 4 / 8 | ≤ 0.02 s | 4–12 |
| `ctrl_com` | 4 / 8 / 12 | ≤ 0.05 s | 7–24 |
| `ctrl_id` | 8 / 16 / 30 | ≤ 0.30 s | 10–72 |
| **deployed 48-bit lock** | 8 + 4 | **≈ 0.04 s** | 31 + 10 |

### 7.6 Analysis

**(a) The method's claimed shape is reproduced on c6288, but only with `lutlock_wide`.** Random
placement grows mildly with LUT count (69 → 581 s, about 8× over 1 → 5 %). `lutlock_wide` grows
steeply: 91 s, then 485 s, then unbroken after 3 hours at only 3 % of the gates. Even the
*slowest* of the five random seeds at 5 % (3,134 s) finished within the limit.

**(b) Hardness comes from the cost per DIP, not the number of DIPs.** The DIP counts are similar
across strategies (11–38 on c6288). The difference is the time each SAT call takes:

| c6288, 48 LUTs | DIPs | Time | ≈ Time per DIP |
|---|---|---|---|
| lutlock | 17 | 0.36 s | 0.02 s |
| random | 21 | 79 s | 3.8 s |
| lutlock_wide | 24 | 485 s | 20 s |

(Time per DIP is derived by dividing the two columns.)

When every LUT sits in the cone of a wide multiplier output, each DIP query forces the solver to
reason about *products* with unknown gates inside the partial-product array. Multiplication is
notoriously hard for SAT solvers, and the LUTs take away the structural regularity the solver
could otherwise exploit. When the LUTs sit in narrow cones (`lutlock`), each query involves a
handful of inputs and is trivial.

**(c) Following the rules is not enough; the cone matters most.** `lutlock` and `lutlock_fill`
obey R1–R4 and are **weaker than random**, by up to about 200× on c6288 (0.36 s vs 79 s at
48 LUTs). R1 ("feed few outputs"), read literally, steers LUTs into *small* cones, and small
cones are exactly what the worked example in Section 7.1 says is cheap. The rule's intent (limit
what each query observes) is better served by putting all LUTs behind *one* output whose cone is
as wide as possible.

**(d) c7552 is weak for every strategy except at 5 %.** Its 207 inputs feed many narrow cones.
Even its widest cone gives each query far less to chew on than a multiplier does. `lutlock_wide`
separates only at 5 %: 1,456 s against 8.7 s, about 167×. Here the DIP count also grows (330
vs 163), which suggests the LUTs finally become dense enough inside one cone to interact.

**(e) Absolute times differ from the published ones; the ratios are what to compare.** The
method's paper reports random placement on c6288 falling in about 0.6 s; ours takes about 70 s.
Any SAT query that involves a multiplier is expensive here, whatever the placement, and the solver
and machine differ. The meaningful comparison is the *shape* of the curves and the ratio between
strategies.

**(f) Random placement has hidden costs.** Besides weaker security, random locks on c6288
contained up to 18 adjacent LUT pairs and increased logic depth from 124 to 139, so the chip
would run slower. Every `lutlock*` lock kept depth unchanged with zero adjacent pairs.

**(g) The processor blocks cannot be protected this way.** Every lock on every processor block
fell in under 0.3 s. The reason is structural, not a flaw in placement:

- the blocks are tiny (40–108 gates) and most of their outputs depend on few inputs;
- the decoder has 4 inputs, so it never holds more than 16 facts to learn;
- the widest cone in `ctrl_id` (89 gates) is wide in gates but shallow in arithmetic structure,
  so it has no hard SAT core to bury the LUTs in.

The c6288 result shows that LUT-Lock needs a large, deep cone with hard structure. These
blocks have none.

**Answer to Q3.** Placement matters a great deal, but in a more specific way than the rules
suggest: concentrate the LUTs in the widest, hardest cone. With that placement, the SAT attack on
c6288 slows from minutes to beyond 3 hours. On small control blocks no placement helps.

---

## 8. Experiment 3: hardware Trojans

### 8.1 Questions

1. Does a lock *disable* a Trojan that has already been inserted? (We expect not; locking is not
   detection.)
2. Holding only the locked netlist, can a foundry **find** the wire a targeted trigger needs?
3. Can the foundry **avoid** the locked logic altogether?

### 8.2 Trojan designs

Three Trojans were built, all kept outside the production design and compiled in only for this
experiment:

| Trojan | Trigger | Trigger source | Payload |
|---|---|---|---|
| **T1** | slot 0 executes `nand` with regA = regB = 7 | the **decoder's output** (`alu_op` = NAND): the wire a foundry would have to locate | flip bit 0 of the result |
| **T1B** | the same condition | the **raw opcode bits**, through the attacker's own 4-bit comparator (`opcode == 1001`), without touching the locked decoder | the same |
| **T2** | a time bomb: 2^16 = 65,536 committed `beq` instructions | decoder output `is_beq` and the commit signal | force the processor to halt |

```mermaid
flowchart LR
    MEM[(memory)] -->|"raw instruction"| LB["fetch line buffer"]
    LB -->|"opcode"| ID["ctrl_id<br/>(locked)"]
    LB -. "raw opcode bits<br/>(no key involved)" .-> T1B["T1B<br/>own comparator"]
    ID -->|"alu_op"| T1["T1"]
    ID -->|"is_beq"| CNT["T2 counter"]
    ID --> COM["ctrl_com<br/>(locked)"]
    COM -->|"commit_valid"| CNT
    T1 --> P{{"payload"}}
    T1B --> P
    CNT --> P
    P --> RF["register file /<br/>halt"]
```

### 8.3 Stealth and effect (simulation)

Each Trojan was run on the plain processor and on the locked processor with the correct key,
over the 36 regular programs (stealth) and over dedicated trigger programs (effect).

| Trojan | Processor | Regular programs passing | Trigger program |
|---|---|---|---|
| T1 | plain / locked | 35/36 (only the directed trigger test differs) | **fires**: results read `0xffffa5a4` instead of `0xffffa5a5` |
| T1B | plain / locked | 35/36 (same) | **fires**, identically |
| T2 | plain / locked | **36/36** | **fires**: halts after 72,822 instead of 80,005 instructions |

All three are stealthy against the regression and effective when triggered, **on the locked chip
as well**. This answers question 1: a lock does not neutralise a Trojan. The relevant question is
whether the foundry could have *placed* it without knowing the design, which the probe answers.

### 8.4 The netlist probe: can the foundry locate the signal?

**Formulation.** Let *f* be a signal of the original design, such as "slot 0 is a `beq`". For a
wire *n* of the locked netlist, *n* is a usable trigger tap for the foundry if and only if

  **for every key K and every input X: *n*(X, K) = *f*(X)** (or its complement).

The words "for every key" are essential. The foundry does not know the key, so a wire that
matches only under *some* key is a gamble. A wire that matches under *all* keys is a certain
tap. We decide this with a SAT query per (signal, wire) pair: we search for any (X, K) that makes
them differ.

```mermaid
flowchart LR
    X((X)) --> O["original: f(X)"]
    X --> L["locked netlist:<br/>wire n(X, K)"]
    K((K: free)) --> L
    O --> D{{"differ?"}}
    L --> D
    D --> S{"SAT?"}
    S -->|"UNSAT"| Y["n = f for every key:<br/>signal LOCATED"]
    S -->|"SAT"| N["depends on key:<br/>not a reliable tap"]
```

For contrast we also ran the probe with the key fixed (correct key, one random key) and on the
unlocked netlist.

**Results for the deployed lock (`lutlock_wide`, 8 + 4 LUTs):**

| Signal | Needed by | Wires matching for every key |
|---|---|---|
| slot 0 `alu_op[0]` | T1 | 1 |
| slot 0 `alu_op[1]` | T1 | 1 |
| slot 0 `is_beq` | T2 | 1 |
| slot 1 `is_beq` | T2 | 2 |
| `commit_valid[0]` | T2 | 1 |
| `commit_valid[1]` | T2 | 1 |

**Every Trojan signal is locatable under every key.** Across all outputs, 34 of 38 `ctrl_id`
outputs and 10 of 15 non-constant `ctrl_com` outputs stay locatable. The lock hides only
`valid[1]`, `stall` and the two dispatch-count bits in `ctrl_id`, and two jump-related
write-back selects, one load select and the two error-status bits in `ctrl_com`.

**Why.** `lutlock_wide` puts every LUT in the widest cone, which in `ctrl_id` is the issue logic.
The decoder outputs lie outside every LUT's cone, so they remain exactly as readable as in the
unlocked netlist. The placement that was best against the SAT attack (Section 7) is the worst
for hiding Trojan targets.

**Placement sweep.** We rebuilt locks with every strategy and counted the outputs that no wire
computes for every key:

| Block | LUTs | lutlock_wide | lutlock | lutlock_fill | random |
|---|---|---|---|---|---|
| `ctrl_id` | 8 | 4/38 hidden · 0/4 Trojan signals | 13/38 · 2/4 | 13/38 · 2/4 | 21/38 · 1/4 |
| `ctrl_id` | 34 (capacity) | 33/38 · 4/4 | 35/38 · 4/4 | 35/38 · 4/4 | 32/38 · 4/4 |
| `ctrl_com` | 4 | 5/15 · 0/2 | 15/15 · 2/2 | 15/15 · 2/2 | 12/15 · 1/2 |
| `ctrl_com` | 13 (capacity) | 15/15 · 2/2 | 15/15 · 2/2 | 15/15 · 2/2 | 14/15 · 2/2 |

At the deployed size, the *spread* strategies (`lutlock`, `lutlock_fill`, even `random`) hide
far more outputs than `lutlock_wide`. Only at full capacity do all strategies hide every Trojan
signal. This is the second tension of the method:

```mermaid
flowchart LR
    A["Concentrate LUTs<br/>in one wide cone"] -->|"each DIP is hard"| SAT["strong vs SAT attack<br/>(c6288: > 3 h)"]
    A -->|"other cones untouched"| TJ1["weak vs Trojan localisation<br/>(0 of 6 signals hidden)"]
    B["Spread LUTs<br/>over many cones"] -->|"small cones, cheap DIPs"| SAT2["weak vs SAT attack<br/>(c6288: < 1 s)"]
    B -->|"many outputs touched"| TJ2["better vs Trojan localisation"]
```

### 8.5 The bypass: the Trojan does not need the locked logic

Even if every decoder output were hidden, the foundry has another route. The opcode bits arrive
from memory and sit in the fetch line buffer *before* they reach the locked decoder, and a copy
travels down the pipeline. No key bit is involved anywhere on that path.

The probe makes this precise. For each Trojan signal we computed its **support**, the set of
block inputs it actually depends on:

| Signal | Support |
|---|---|
| slot 0 `alu_op[0]` | slot 0 opcode bits 0–3 |
| slot 0 `alu_op[1]` | slot 0 opcode bits 1–3 |
| slot 0 / slot 1 `is_beq` | that slot's 4 opcode bits |
| `commit_valid[0]`, `commit_valid[1]` | a handful of valid, branch and memory-fault inputs |

None of them involves a key bit. LC2K is a public instruction set, so the attacker can build a
small comparator over the support from the specification. A SAT miter **proves** each such
comparator equal to the signal for every input.

T1B is exactly this attack, and Section 8.3 showed that it fires on the locked chip. In this
design, LUT-Lock cannot stop a Trojan that reads the raw instruction bits. This is the concrete
meaning of the method's own caveat that it *mostly* prevents targeted Trojans.

### 8.6 The oracle short-cut

A foundry that also buys one working chip can run the SAT attack of Section 7 on the deployed
lock and recover a working key in about 0.04–0.07 s. After that nothing in the control blocks is
hidden, and every signal can be located directly.

**Answer to Q4.** With the deployed lock, yes. Every signal our Trojans need can be located
without the key. Hiding them requires LUTs spread across many cones, up to capacity, which
conflicts with SAT resistance. Independently of placement, the raw-instruction-bit route
bypasses the lock entirely.

---

## 9. Discussion

### 9.1 The two tensions

| Tension | One side | Other side | Evidence |
|---|---|---|---|
| **SAT resistance vs corruptibility** | Skewed gates (R2) give hard-to-find DIPs | Wrong keys on skewed gates go unnoticed | 6.1 % silent single-LUT errors; 7 of 11 on one always-1 gate |
| **Concentration vs coverage** | All LUTs in the widest cone: hard SAT calls | Other cones stay readable | c6288 > 3 h vs 0 of 6 Trojan signals hidden |

Neither tension is visible from the four placement rules alone. Each only appeared when
measured. A placement objective that weighs SAT hardness against output coverage and
corruptibility explicitly, rather than through fixed rule priorities, is the natural next step.

### 9.2 What LUT-Lock delivered here

| Threat | Protected? | Why |
|---|---|---|
| Overproduction / unlicensed use (no key, no oracle) | **Yes** | No key and 1000/1000 random keys: every program fails |
| Reading the hidden gates' function from the netlist alone | **Yes**, for the 12 hidden gates | Each is one of 16 functions, with no structural hint (no names, no comments) |
| SAT attack on large arithmetic logic | **Yes, with widest-cone placement** | c6288: > 3 h at 3 % |
| SAT attack on the processor's control blocks | **No** | < 0.3 s; blocks too small |
| Approximate keys | **Partly** | 6.1 % of single-LUT errors are silent |
| Targeted Trojan via decoder outputs | **No** with the deployed lock; possible only at full LUT capacity | Netlist probe |
| Targeted Trojan via raw instruction bits | **No**, whatever the placement | Support is key-free; T1B fires |

### 9.3 Threats to validity

- **Block-level attack model.** Attacks treat each control block on its own, which assumes scan
  access. A whole-core netlist without scan access would be a different, likely harder,
  problem. It was not evaluated.
- **One solver and one attack.** All timings come from one SAT solver and the classic DIP-loop
  attack. Other attacks (approximate, removal, structural or machine-learning based) were not
  run. The attack implementation was validated by brute force and cross-checked by two
  equivalence checkers, but not against the original authors' tool.
- **Parallel timing noise.** Ten attacks ran concurrently on one machine. The gaps the
  conclusions rest on are at least 10×, well above this noise.
- **Workload representativeness.** Signal probabilities come from 36 programs. A different
  workload would shift *p1*, and therefore R2's choices and the silent-key set.
- **Trojan probe scope.** The probe considers single wires within the control blocks. Trojans
  that combine several partial signals, or that are traced through a synthesized whole-core
  netlist, were not searched for exhaustively. The raw-bit bypass was established from the
  design's structure and demonstrated in simulation.

---

## 10. Conclusion

LUT-Lock can be applied to a real processor's control logic at no cost in behaviour or speed,
with full formal assurance. Without the key, the result is a chip that fails every program. On a
large arithmetic circuit, placement makes the difference between an attack that takes minutes
and one that does not finish in three hours. However, the effective placement is a specific
one: *concentrate the LUTs in the widest cone*. Two strategies that follow the published rules
literally were weaker than random placement.

The same evaluation shows the method's limits on a small control path. The blocks are too small
for any placement to resist an attacker who owns a working chip. The placement that resists the
SAT attack leaves Trojan targets readable. And the raw instruction bits give a Trojan a path
around the lock entirely. To protect a processor at processor scale, the LUTs would need to sit
in a much larger and harder piece of logic, such as a scan-cut whole-core netlist or the
datapath's arithmetic, and the placement would need to balance SAT hardness against output
coverage and corruptibility rather than optimise one of them.

---

## Appendix A. Reproducing the results

All commands run from the repository root.

| Result | Command | Time |
|---|---|---|
| Gate-level drop-in and proof | `make regress.gate`, `make equiv-gate` | minutes |
| Workload traces | `make traces` | ~1 min |
| Lock (default `lutlock_wide`, 8 + 4 LUTs) | `make lock` (change with `make relock LOCK_STRATEGY=... LOCK_SEED=...`) | seconds |
| Correctness | `make regress.locked`, `make equiv-locked` | ~1 min |
| Wrong keys | `make wrongkey WRONGKEY_JOBS=8` | ~10 min |
| SAT-attack grid | `make attack ATTACK_TIMEOUT=10800 ATTACK_JOBS=10`, then `make attack-summary` | ~3.5 h on 12 cores |
| Trojans and netlist probe | `make trojan` | ~2 min |
| One-command demonstration | `make demo` | ~20 s |

Raw result tables: `results/lock_report.md`, `results/wrongkey.md`, `results/attack_summary.md`,
`results/attack_times.svg`, `results/trojan.md`, `results/demo.md`.

## Appendix B. Glossary

| Term | Meaning |
|---|---|
| Capacity | The most LUTs a block can hold while obeying R3 and R4 |
| Cone (fan-in) | All gates that can influence a given output; its *width* is the number of inputs it depends on |
| Corruptibility | How much a wrong key changes the circuit's behaviour |
| DIP | Distinguishing input pattern: an input on which two still-possible keys disagree |
| Equivalent key | A key that differs in bits but yields the identical function |
| Miter | Two circuits on shared inputs with their outputs compared; UNSAT means equivalent |
| Oracle | A working, unlocked chip the attacker can query |
| *p1* | Signal probability: the fraction of time a wire is 1 |
| Reach | The number of outputs a gate influences |
| Silent key | A functionally wrong key that still passes every test program |
| Support | The set of inputs a signal actually depends on |
