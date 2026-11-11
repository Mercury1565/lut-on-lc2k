# LUT-Lock on the LC2K processor, explained

This is the "start here" document. It explains, from the beginning and without assuming
background in hardware security:
- what this project is,
- what we started with and why it is vulnerable,
- what we changed,
- every experiment we ran, and what came out of each one.

Where it helps, it points at the exact code to look at.

Other documents go deeper:
- [`LUT_LOCK_WALKTHROUGH.md`](LUT_LOCK_WALKTHROUGH.md) is the original plan.
- [`PROGRESS.md`](PROGRESS.md) is the detailed phase-by-phase log.
<<<<<<< Updated upstream
=======
- [`LUT_LOCK_STUDY.md`](LUT_LOCK_STUDY.md) is a paper-style write-up of the LUTs and the attacks (Phases 2–5).
>>>>>>> Stashed changes
- `results/` holds the raw result tables.

Every number below is copied from those result files.

---

## Contents
1. [The project in one page](#1-the-project-in-one-page)
2. [The starting point: the LC2K processor](#2-the-starting-point-the-lc2k-processor)
3. [Why a chip design is vulnerable](#3-why-a-chip-design-is-vulnerable)
4. [What a LUT is](#4-what-a-lut-is)
5. [Preparing the processor (Phases 0–2)](#5-preparing-the-processor-phases-02)
6. [Inserting the LUTs (Phase 3)](#6-inserting-the-luts-phase-3)
7. [What a wrong key does (Phase 5, part 1)](#7-what-a-wrong-key-does-phase-5-part-1)
8. [The attack: the SAT attack (Phase 4)](#8-the-attack-the-sat-attack-phase-4)
9. [What we expected vs what we got](#9-what-we-expected-vs-what-we-got)
10. [Hardware Trojans: what LUT-Lock does and does not stop (Phase 5, part 2)](#10-hardware-trojans-what-lut-lock-does-and-does-not-stop-phase-5-part-2)
11. [Summary: what LUT-Lock protects against, and what it doesn't](#11-summary-what-lut-lock-protects-against-and-what-it-doesnt)
12. [How to reproduce everything](#12-how-to-reproduce-everything)
13. [Glossary](#13-glossary)

---

## 1. The project in one page

**The problem.** Almost nobody who designs a chip also manufactures it. The design is sent to
a factory (a *foundry*), often in another country, and that factory receives the complete
blueprint. A dishonest foundry could:
- make extra chips and sell them (*overproduction*),
- copy the design (*cloning*),
- study it to learn how it works (*reverse engineering*),
- secretly add malicious circuitry (a *hardware Trojan*).

**The idea (from `lut-lock.pdf`).** Before the design goes to the foundry, replace a small
number of ordinary logic gates with **blank, programmable look-up tables (LUTs)**. A LUT can
behave like any small logic gate; *which* gate it behaves like is decided by a few
configuration bits. Those bits, for all the LUTs together, form a **secret key**.
- The foundry builds the chip with the LUTs blank.
- The design owner then writes the key into each good chip in a trusted lab.
- A chip without the right key computes the wrong thing.

The hard part is **where to put the LUTs**. A badly placed lock can be undone in seconds by
a well-known attack (the *SAT attack*, section 8). The PDF gives four placement rules meant
to make that attack slow.

**What we did.** We applied LUT-Lock to the control logic of a small teaching processor
(LC2K, "VeriSimple2K"). We then measured:
- that the locked processor works with the right key, and fails with wrong ones;
- how long the SAT attack takes against our placement compared with random placement,
  both on standard test circuits and on the processor itself;
- what a dishonest foundry could still do, specifically when planting a hardware Trojan.

```mermaid
flowchart LR
    A[Designer:<br/>processor in Verilog] --> B[Synthesis Yosys:<br/>turn it into gates]
    B --> C[Locking tool:<br/>swap 12 gates for blank LUTs,<br/>remember the 48-bit key]
    C --> D[Untrusted foundry:<br/>builds the chip<br/>sees gates + blank LUTs]
    D --> E[Trusted lab:<br/>load the secret key]
    E --> F[Working chip]
    D -. "no key" .-> G[Broken chip:<br/>every program fails]
```

**Bottom line.**

| Question | Answer |
|---|---|
| Does the locked processor run correctly with the right key? | **Yes.** All 36 test programs produce byte-identical results, cycle for cycle. A formal proof also shows the locked logic equals the original. |
| Does it fail without the key, or with a wrong key? | **Yes.** No key: 36/36 programs fail. 1000 random keys: every one fails all 36 programs. |
| Does careful placement slow the SAT attack? | **Yes, on large circuits.** On the c6288 multiplier, our best placement was still unbroken after 3 hours at 72 LUTs, where random placement fell in about 2.5 minutes. |
| Does it protect the processor's control logic against the SAT attack? | **No.** Those blocks are small, and every lock on them breaks in under 0.3 s, whatever the placement. |
| Does it stop a foundry from planting a Trojan? | **Only partly.** With the lock as deployed, the signals a Trojan needs can still be located. A Trojan can also bypass the locked logic entirely by reading the raw instruction bits. |

---

## 2. The starting point: the LC2K processor

### 2.1 The instruction set
LC2K is a teaching instruction set (University of Michigan EECS 370/470):
- Every instruction is 32 bits, with a 4-bit **opcode** that says what the instruction does.
- There are 16 registers of 32 bits each.
- This version has 10 valid opcodes, listed in [`test/ISA.svh:18`](../test/ISA.svh#L18). Opcodes 10–15 are illegal.

| opcode | instruction | what it does |
|---|---|---|
| 0000 | `add` | regDest = regA + regB |
| 0001 | `nor` | regDest = ~(regA \| regB) |
| 0010 | `lw` | load a word from memory |
| 0011 | `sw` | store a word to memory |
| 0100 | `beq` | branch if regA == regB |
| 0101 | `jalr` | jump to the address in regA, save the return address |
| 0110 | `halt` | stop |
| 0111 | `noop` | do nothing |
| 1000 | `addi` | add an immediate value |
| 1001 | `nand` | regDest = ~(regA & regB) |

### 2.2 The processor (VeriSimple2K)
The processor is written in SystemVerilog under `verilog/`. It is a **2-wide, in-order,
3-stage pipeline**:
- *2-wide*: it can fetch and execute two instructions per clock cycle.
- *In-order*: instructions finish in program order.
- *3-stage*: each instruction passes through three steps.

```mermaid
flowchart LR
    MEM[(Memory)] -->|"a line of 4 instructions"| IF
    subgraph CPU
      IF["IF (fetch)<br/>stage_if.sv<br/>line buffer"] --> ID["ID (decode + issue)<br/>stage_id.sv<br/>picks 2 instructions,<br/>checks hazards,<br/>reads registers"]
      ID --> COM["COM (execute + memory + write back)<br/>stage_com.sv<br/>ALU, branches, loads/stores,<br/>register writes, halt/errors"]
    end
    COM -->|"loads / stores"| MEM
    COM -->|"branch redirect"| IF
```

### 2.3 The test programs and the "golden" reference
- `programs/` holds 36 test programs:
  - 33 came with the course (fibonacci, factorial, gcd, branch storms, …);
  - 3 were added by us: `illegal_op` (illegal opcodes), `trojan_trigger` (used in section 10) and `ctrl_coverage` (exercises every control case).
- Before we changed anything, we ran every program on the **untouched** processor and saved its outputs in `golden/` (tagged `phase0` in git). The files cover:
  - the register writes (`.wb`),
  - the final memory (`.fmem`),
  - the cycle count (`.cpi`),
  - the pipeline trace (`.ppln`),
  - the output (`.out`).
- From then on, every change had to reproduce these files **byte for byte**. Being *cycle-exact* means not only the same answers, but the same answers on the same clock cycles.

### 2.4 The first problem: the "control logic" was scattered
LUT-Lock is meant for the logic that **decides** things: the instruction decoder, ALU control,
and branch logic. In the original code those decisions were spread across two files and mixed
into the datapath. For example, the original `stage_com.sv` compared the opcode against
`LC2K_LW`, `LC2K_SW`, `LC2K_BEQ`, `LC2K_HALT` … in more than a dozen places
(`git show baseline:verilog/stage_com.sv`).

That matters for security. Suppose we locked only a "decoder" but left
`opcode == LC2K_LW` in plain gates elsewhere. An attacker could then read the meaning of every
instruction from the unlocked copy, and the lock would protect nothing. Fixing this was the
first real piece of work (section 5).

---

## 3. Why a chip design is vulnerable

### 3.1 What the foundry sees
A chip design is turned into a **netlist**: a list of logic gates (AND, OR, XOR, …) and the
wires between them. This is exactly what the foundry receives. From a netlist an engineer can
work out what each part of the chip does. For example, they can find the wire that is 1
exactly when the current instruction is a `nand`.

### 3.2 The attacker we assume
This is the standard model for evaluating logic locking (walkthrough §2). The attacker:
1. has the **complete locked netlist** (they built the chip);
2. can buy **one working, unlocked chip** on the open market and use it as an **oracle**. They
   can feed it any input and read the correct output;
3. can read and write the chip's internal flip-flops through its test port (the *scan chain*).

Point 3 means every attack can treat each block of logic between flip-flops on its own, as a
pure function from inputs to outputs. That is why our tools attack the blocks `ctrl_id` and
`ctrl_com` one at a time.

### 3.3 Why simple locking fails
The first locking schemes inserted **XOR gates** with a key bit on one input. With the right
key bit the XOR passes the signal through unchanged; with the wrong one it inverts it.

In 2015, Subramanyan, Ray and Malik showed the **SAT attack** (section 8). It uses a SAT
solver (an off-the-shelf program that finds inputs satisfying a logical formula) together
with the oracle chip. It recovers XOR keys in seconds, even for hundreds of key bits.

Later "point-function" schemes resisted that attack, but they add a separate,
recognisable block that can simply be cut out (a *removal attack*). LUT-Lock's argument:
- the LUTs replace real gates of the design;
- there is no extra block to cut out;
- careful placement makes the SAT attack slow.

### 3.4 Honest limits we knew from the start
- **A block with very few inputs cannot be protected.** The opcode decoder has 4 inputs, so
  there are only 16 possible opcodes. An attacker just asks the oracle chip all 16 and knows
  the full function, however the LUTs are placed.
- **The LC2K instruction set is public.** Anyone can write a new decoder from the
  specification.
- **The raw instruction bits remain visible.** The instructions arrive from memory on a wire
  bundle (`mem2proc_data`) and sit in the fetch line buffer before they ever reach the locked
  decoder. A Trojan can read them directly. Section 10.5 demonstrates this.

---

## 4. What a LUT is

### 4.1 A tiny truth table
A **LUT** (look-up table) with *N* inputs is a small memory with 2^N one-bit entries:
- the inputs form an address;
- the output is the bit stored at that address.

A 2-input LUT (LUT2) has 4 entries, so it is configured by 4 bits.

```
          cfg[3] cfg[2] cfg[1] cfg[0]      <- 4 configuration (key) bits
             |     |      |      |
           +-----------------------+
   b ----->|   4-to-1 selector     |-----> out = cfg[{b,a}]
   a ----->|   (address = b,a)     |
           +-----------------------+
```

The whole hardware module is one line, [`verilog/lut.sv:25`](../verilog/lut.sv#L25):

```systemverilog
assign out = cfg[in];      // in = {c,b,a}: a is the replaced gate's first input
```

### 4.2 One LUT, many gates
The same LUT2 becomes a different gate depending on its 4 configuration bits. Reading the
table: for inputs (b,a) = 00, 01, 10, 11 the output is cfg[0], cfg[1], cfg[2], cfg[3].

| cfg (bits 3..0) | hex | output for (b,a) = 11, 10, 01, 00 | behaves as |
|---|---|---|---|
| `1000` | 8 | 1 0 0 0 | AND |
| `1110` | e | 1 1 1 0 | OR |
| `0110` | 6 | 0 1 1 0 | XOR |
| `1001` | 9 | 1 0 0 1 | XNOR |
| `0111` | 7 | 0 1 1 1 | NAND |
| `0010` | 2 | 0 0 1 0 | a AND NOT b ("ANDNOT") |
| `1011` | b | 1 0 1 1 | a OR NOT b ("ORNOT") |
| `0000` | 0 | 0 0 0 0 | constant 0 (what a blank, unprogrammed LUT gives) |

A LUT2 can be any of 16 functions of its two inputs; a LUT3 can be any of 256.

### 4.3 Why a blank LUT hides the design
In the netlist the foundry receives, a LUT is just "some function of these two wires". Its
configuration bits come from a key register that is empty at manufacture. The foundry
sees *where* the hidden logic is, but not *what* it computes. In the netlist, the
configuration is wired to `key[...]`, not to constants:

```verilog
// build/lock/ctrl_id_locked.v (generated)
lut #(.N(2)) lut_3 (.in({n69, n17}), .cfg(key[15:12]), .out(n132));
```

The design owner knows that `key[15:12]` must be `1001` (hex 9), because this LUT replaced an
XNOR gate (see `results/lock_report.md`). The foundry does not.

> **Bit order matters.** The address is `{c,b,a}`, where `a` is the first input pin of the
> gate that was replaced. The Verilog, the Python tools, the `.bench` files for attack tools
> and the key file all use this one order, and a unit test checks it.

---

## 5. Preparing the processor (Phases 0–2)

Locking is only meaningful if (a) the logic worth locking is in one place, and (b) we can
prove that every transformation keeps the processor's behaviour identical. Phases 0–2 set
that up before any LUT was inserted.

### 5.1 Phase 0: a working, open-source flow and a golden reference
The course flow uses commercial tools (Synopsys VCS and Design Compiler) that we did not have.
We switched to free tools:
- **Verilator** (simulator),
- **Yosys** (synthesis: turns Verilog into a gate netlist),
- **Python with PySAT** (SAT solver, for proofs and attacks).

The `Makefile` detects which tools are available. We then generated `golden/` from the
untouched processor (section 2.3).

### 5.2 Phase 1: gather all the decisions into three blocks
We moved every place that interprets an opcode into three purely combinational modules.
*Combinational* means no memory: the outputs depend only on the current inputs.
- [`verilog/decoder.sv`](../verilog/decoder.sv#L21): opcode → a 12-bit **control bundle**
  `CTRL` (defined in [`verilog/sys_defs.svh:51`](../verilog/sys_defs.svh#L51)). The bundle is
  a set of yes/no flags such as `reads_regA`, `writes_reg`, `is_load`, `is_store`, `is_beq`,
  `is_halt`, `is_illegal`, plus a 2-bit `alu_op` (add / nor / nand / add-offset). **This is
  now the only file in the design that knows what an opcode means**; `make check-ctrl`
  enforces that.
- [`verilog/ctrl_id.sv`](../verilog/ctrl_id.sv#L47): ID-stage control. It holds two decoders
  (one per instruction slot) and the issue logic:
  - can the two instructions go together;
  - does one depend on the other (RAW/WAW hazards);
  - must we stall for a load.
- [`verilog/ctrl_com.sv`](../verilog/ctrl_com.sv#L48): COM-stage control, covering branch
  mispredicts, the memory command, which instructions commit, register write enables, and
  halt/illegal/memory-fault status. It sees only `CTRL` flags, never opcodes.

```mermaid
flowchart LR
    subgraph Before["Before (original)"]
      direction TB
      a1["stage_id.sv:<br/>opcode compares mixed<br/>into hazard logic"]
      a2["stage_com.sv:<br/>opcode compares mixed<br/>into ALU, branch, memory,<br/>write-back logic"]
    end
    subgraph After["After Phase 1"]
      direction TB
      b0["decoder.sv<br/>(only place that reads opcodes)"]
      b1["ctrl_id.sv<br/>2 decoders + issue logic"]
      b2["ctrl_com.sv<br/>commit / branch / memory control"]
      b3["stage_id / stage_com<br/>datapath only<br/>(adders, ALU, register file)"]
      b0 --> b1 -->|CTRL flags| b2
      b1 --> b3
      b2 --> b3
    end
    Before --> After
```

The result was checked to be cycle-exact: all 36 programs still byte-identical to `golden/`.
The blocks' sizes after synthesis:

| block | inputs → outputs | gates | role |
|---|---|---|---|
| `decoder` | 4 → 12 | 23 | instruction decoder / ALU control |
| `ctrl_id` | 39 → 38 | 109 (108 on Linux) | decode + issue control |
| `ctrl_com` | 33 → 16 | 40 | branch, commit, memory and exception control |

These two blocks (`ctrl_id`, `ctrl_com`) are what we lock. Together they are only about 2 %
of the processor's ~7,700 gates. That turns out to matter a lot (section 9).

### 5.3 Phase 2: put the gate-level version back into the processor
LUT-Lock works on the **gate netlist**, not on readable Verilog. So we:
1. synthesized `ctrl_id` and `ctrl_com` to gates with Yosys (`make synth/ctrl_id.vg`). The
   netlists use only AND, NAND, OR, NOR, XOR, XNOR, ANDNOT, ORNOT, MUX and NOT;
2. built a processor that uses those netlists in place of the readable versions
   (`make regress.gate`). All 36 programs: identical;
3. **proved** with a formal tool (`make equiv-gate`) that each netlist computes exactly the same
   function as its Verilog for *every* possible input, not only the ones the tests use. The
   proof is a **miter**: both versions are fed the same inputs, their outputs are compared, and
   a SAT solver is asked for any input where they differ. "No such input" (UNSAT) is the proof;
4. wrote a Python model of netlists ([`tools/lutlock/netlist.py`](../tools/lutlock/netlist.py))
   and checked it against Verilator and Yosys, because all later tools simulate netlists in
   Python.

We now had a trusted chain of correctness checks:

```mermaid
flowchart LR
    R["RTL processor<br/>make regress"] --> G["gate-level control blocks<br/>make regress.gate<br/>+ formal proof equiv-gate"]
    G --> L["locked control blocks + key<br/>make regress.locked<br/>+ formal proof equiv-locked"]
```

Each rung must match `golden/` on all 36 programs.

---

## 6. Inserting the LUTs (Phase 3)

### 6.1 The locking tool, step by step
The tool is a small Python package, [`tools/lutlock/`](../tools/lutlock/). `make lock` runs it:

```mermaid
flowchart TD
    J["synth/ctrl_id.json<br/>(Yosys gate netlist)"] --> N["netlist.py<br/>read gates and wires"]
    T["output_trace/*.trace<br/>(what the blocks saw while<br/>running the 36 programs)"] --> P
    N --> P["place.py<br/>choose which gates become LUTs<br/>(placement rules)"]
    P --> E["emit.py: lock_netlist()<br/>swap them for LUTs,<br/>key = the replaced gates' truth tables"]
    E --> V{"verify before writing:<br/>simulation on random + real inputs,<br/>SAT proof (correct key == original),<br/>zero key must differ"}
    V -->|all pass| O["build/lock/:<br/>ctrl_id_locked.v, ctrl_com_locked.v,<br/>key.hex, lock.json, .bench files<br/>+ results/lock_report.md"]
    V -->|any fail| X[stop, write nothing]
```

Key code:
- placement: [`tools/lutlock/place.py:140`](../tools/lutlock/place.py#L140), `place()`;
- the swap: [`tools/lutlock/emit.py:53`](../tools/lutlock/emit.py#L53), `lock_netlist()`;
- driver and checks: [`tools/lutlock/lock.py`](../tools/lutlock/lock.py).

The **correct key** is simply the truth table of each replaced gate. If an OR gate is replaced,
its LUT's correct configuration is `1110` (hex e).

### 6.2 The four placement rules (from the PDF)
Each rule is a heuristic for making the SAT attack's job harder.

**Rule 1: put LUTs in logic that feeds few outputs.** The *cone* of an output is all the
gates that can influence it.

```
   inputs ──► [ gates ] ──► out1      A LUT inside the cone of only out1 is
         └──► [ gates ] ──► out2      observed through one output: the attacker
                                      learns less from each query.
```

**Rule 2: prefer gates whose output is almost always 0 or almost always 1.** We call the
fraction of time a wire is 1 its **signal probability**. A gate that is 1 on 99.9 % of
cycles rarely shows its true behaviour, so the attacker struggles to find inputs that reveal
it.
- We measured this on **real program behaviour**: we recorded what the blocks saw on every
  cycle of all 36 programs, 100,815 cycles in total (`make traces`;
  [`trace.py:107`](../tools/lutlock/trace.py#L107)).
- Random inputs would mislead: with random inputs not one `ctrl_com` gate looks skewed. With
  the real workload, 22 of its 37 gates are, because things like "illegal instruction" or
  "memory fault" almost never happen.

**Rule 3: never put a LUT directly next to another LUT.** Keep at least one plain gate between
them. Two LUTs chained together can sometimes be solved as one bigger unknown.

**Rule 4: stay off the critical (slowest) path.** A LUT is slower than a plain gate. The tool
only accepts a LUT if the block's longest path does not get longer, so the chip does not run
slower. Legality checks for rules 3 and 4 are in
[`place.py:109`](../tools/lutlock/place.py#L109), `_legal()`.

### 6.3 Four placement strategies
Rules 1–4 say what a good gate looks like, not in which order to fill the LUTs. We tried four
strategies:

| strategy | how it chooses | result in section 9 |
|---|---|---|
| `random` | n gates at random, no rules (the paper's comparison baseline) | baseline |
| `lutlock` | round-robin over outputs, smallest cone first; one LUT per output per round | *weaker* than random |
| `lutlock_fill` | fill the smallest cone completely, then the next | weaker than random |
| **`lutlock_wide`** | fill the cone that depends on **the most inputs** first (rules 2–4 still apply) | **strongest; the deployed lock uses it** |

### 6.4 The deployed lock
`make lock` with the defaults (`LOCK_STRATEGY=lutlock_wide`, 8 LUTs in `ctrl_id`, 4 in
`ctrl_com`) gives this (from `results/lock_report.md`):

| block | LUTs (most the rules allow) | key bits | area before → after | logic depth before → after | LUTs next to LUTs |
|---|---|---|---|---|---|
| ctrl_id | 8 (34) | 32 | 108 → 124 (+15 %) | 14 → 14 | 0 |
| ctrl_com | 4 (13) | 16 | 40 → 48 (+20 %) | 10 → 10 | 0 |

- **Area** counts a plain gate as 1 and a LUT2 as 3 (it is about three 2-to-1 selectors).
- **Depth** is the number of gates on the longest path; unchanged means no slowdown.
- **48 key bits in total.**

Example of what a replaced gate looks like in the generated netlist
(`build/lock/ctrl_id_locked.v`). The neighbouring plain gates stay readable; the LUTs do not:

```verilog
assign n130 = ~(n14 ^ n66);                                     // plain XNOR: visible
// ...
lut #(.N(2)) lut_3 (.in({n69, n17}), .cfg(key[15:12]), .out(n132)); // was an XNOR: hidden
lut #(.N(2)) lut_1 (.in({n67, n15}), .cfg(key[7:4]),   .out(n129)); // was an ANDNOT: hidden
assign n133 = n132 & ~n129;                                     // plain gate between LUTs (rule 3)
```

(An early version wrote comments naming the replaced gate type, which leaked the key. That was
found in review and removed.)

### 6.5 How the key gets into the chip
The key is held in a **shift register**, [`verilog/key_reg.sv`](../verilog/key_reg.sv#L37):
48 flip-flops in a chain, filled one bit per clock cycle through two new pins on the
processor, `key_shift_en` and `key_si` ([`verilog/cpu.sv:19`](../verilog/cpu.sv#L19)).

```
 key_si ──►[bit 0]──►[bit 1]──► … ──►[bit 47]       (shifted in MSB first while reset is held)
              │         │                │
              ▼         ▼                ▼
        key[47:16] → ctrl_id's 8 LUTs     key[15:0] → ctrl_com's 4 LUTs
```

- **Reset clears the key register to 0, never to the key.** The key never exists in the
  manufactured design; an unprogrammed chip has all LUTs at `0000`.
- In simulation, the testbench loads it from a file with `+KEY=<file>`
  ([`test/cpu_test.sv:171`](../test/cpu_test.sv#L171)). The correct key is
  `build/lock/key.hex` (`{ctrl_id key, ctrl_com key}`, 12 hex digits).
- The locked netlist must never be re-synthesized with the key filled in as constants: the
  synthesis tool would simplify the LUTs back into the original gates and erase the lock.

### 6.6 Checking that the locked processor is still correct

| check | command | result |
|---|---|---|
| all 36 programs with the correct key, cycle-exact | `make regress.locked` | **36/36** |
| formal proof: locked logic + correct key == original, for every input | `make equiv-locked` | **proven** for both blocks |
| same proof, second independent tool (Python + SAT solver) | inside `make lock` | proven; the all-zero key is shown to differ |
| the proof can fail (sanity check) | swap two LUTs' key slices | proof **fails**, as it should |

---

## 7. What a wrong key does (Phase 5, part 1)

The lock is useless if a wrong key still gives a mostly working chip. We measured how badly a
wrong key breaks the processor (`make wrongkey`, [`tools/lutlock/wrongkey.py`](../tools/lutlock/wrongkey.py),
results in `results/wrongkey.md`).

Each failed program is sorted into a *failure class*:

| class | meaning |
|---|---|
| mem-fault | the program accessed an invalid memory address and the CPU stopped |
| illegal | the CPU believed it saw an illegal instruction |
| timeout | the program never finished (still running after 200,000 cycles) |
| halt-wrong | the program halted, but with wrong results or at the wrong time |
| aborted | the simulation itself stopped abnormally |

### 7.1 No key at all (an unprogrammed chip)
All LUTs output 0. **36/36 programs fail**, all with a memory fault.

### 7.2 1000 random keys
**Every one of the 1000 random keys fails all 36 programs.** Over the 36,000 runs:

| failure class | share of runs |
|---|---|
| mem-fault | 61.2 % |
| illegal | 21.2 % |
| timeout | 10.1 % |
| halt-wrong | 7.5 % |
| aborted | 8 runs |

How wrong are the blocks themselves? Under a random key, measured on the real workload:

| block | output bits wrong | input patterns with at least one wrong output |
|---|---|---|
| ctrl_id | 3.8 % | 64.7 % |
| ctrl_com | 8.6 % | 81.5 % |

Only a few percent of the control bits are wrong, yet every program fails. A processor does
not tolerate a single wrong control decision: one misdirected branch or bogus "illegal
instruction" flag ends the program.

### 7.3 Keys with exactly one LUT wrong
This is the closest an attacker could get without being right: all LUTs correct except one,
set to one of its 15 wrong configurations (12 LUTs × 15 = **180 keys**).

| outcome | count | share | meaning |
|---|---|---|---|
| **caught** | 167 | 92.8 % | at least one of the 36 programs fails |
| **equivalent** | 2 | 1.1 % | the wrong configuration happens to compute the same block function. A SAT proof confirms the block is identical, so this is not really "wrong" |
| **silent** | 11 | 6.1 % | the block is provably different, yet all 36 programs pass |

The 11 *silent* keys differ only on input patterns that **never occur** in the 100,815
traced cycles. Seven of them are on a single `ctrl_com` LUT whose output is 1 on every traced
cycle.

This is a built-in tension of the method, which the PDF itself points out:
- Rule 2 places LUTs on gates that rarely change, because that slows the SAT attack.
- The same choice means a nearly-right key often goes unnoticed.
- So an attacker who settles for "approximately right" can get a chip that passes normal tests.

---

## 8. The attack: the SAT attack (Phase 4)

### 8.1 The idea, without the maths
The attacker has the locked netlist (with unknown key bits) and a working chip. The attack is
a game of "find the question that splits the suspects":

1. **Find a distinguishing input (DIP).** Ask the SAT solver: *"Is there an input X and two
   keys K1, K2 that are both still possible, but make the locked circuit give different
   outputs on X?"*
2. **Ask the oracle.** Feed X to the working chip and read the true output Y.
3. **Eliminate.** Add the rule "the key must produce Y on input X". Every key that answered
   differently is now ruled out, which may be a huge number of keys at once.
4. **Repeat** until the solver says no distinguishing input exists. Every key still allowed
   then behaves exactly like the real chip on every input. Pick any of them.

```mermaid
flowchart TD
    S(["start: all keys possible"]) --> Q{"SAT solver: is there an input X<br/>where two still-allowed keys disagree?"}
    Q -->|"yes: X is a DIP"| O["ask the working chip:<br/>Y = chip(X)"]
    O --> C["add constraint:<br/>key must give Y on X<br/>(rules out many keys)"]
    C --> Q
    Q -->|"no: all remaining keys agree"| W(["any remaining key works:<br/>attack succeeded"])
```

**A tiny worked example.** One LUT2 sits directly on two input wires, with nothing else
around it. Each DIP asks about one input combination (b,a), and the chip's answer reveals one
configuration bit. After at most 4 questions the attacker knows the whole LUT. This is why
LUTs in a small cone with few inputs fall quickly: the number of questions is bounded by the
number of input combinations of the cone.

**What makes it slow.** Two things:
- the **number of questions** (DIPs) needed;
- how **hard each question** is for the SAT solver to answer.

Placement attacks both. On a multiplier (c6288 below), each question requires reasoning
through a large multiplication circuit with unknown LUTs inside it. SAT solvers are known to
find that very hard.

### 8.2 What counts as success
An attack succeeds when the recovered key is **proven to make the circuit equivalent to the
original**, using a SAT miter as in section 5.3. It does not have to be *bit-identical* to
our key: different keys can produce the same function (for example, a LUT entry for an input
combination that can never occur). All 134 successful attacks were checked this way, and none
returned a non-working key.

### 8.3 Our implementation
[`tools/lutlock/attack.py`](../tools/lutlock/attack.py):
- `sat_attack()` at [line 201](../tools/lutlock/attack.py#L201); the DIP loop is at
  [line 240](../tools/lutlock/attack.py#L240). It uses the CaDiCaL SAT solver via PySAT. The
  "working chip" is a simulation of the original netlist.
- `verify_key()` at [line 276](../tools/lutlock/attack.py#L276) is the success check.
- Two standard speed-ups:
  - *constant propagation*: once an input is known, the logic it decides is simplified away;
  - *structural hashing*: identical pieces of logic are shared rather than duplicated.

  They make the attack stronger, which keeps our security numbers honest rather than flattering.
- [`tools/lutlock/experiment.py`](../tools/lutlock/experiment.py) runs the full grid of
  attacks (`make attack`), one process per attack with a time limit.

Correctness of the attack itself was tested:
- on a tiny circuit (c17) against exhaustive brute force;
- and by checking every encoding step against plain simulation (`tools/lutlock/tests/test_attack.py`).

### 8.4 What we attacked
- **ISCAS-85 benchmark circuits**, the standard test circuits used in the PDF and the
  literature:
  - **c6288**, a 16×16-bit multiplier: 2,416 gates, 32 inputs, 32 outputs;
  - **c7552**, an adder/comparator: 4,042 gates, 207 inputs, 108 outputs.

  LUT counts were 1 %, 2 %, 3 % and 5 % of the gates, as in the PDF.
- **The processor's own blocks:** `decoder`, `ctrl_id` and `ctrl_com`, at several LUT counts.
- Each with the four placement strategies. Random placement used 5 different random seeds;
  the median is reported.
- Time limit: 3 hours per attack (10,800 s), run overnight on a 12-core desktop. In total
  136 attacks.

---

## 9. What we expected vs what we got

### 9.1 What we expected
The PDF's claim:
- **random placement falls quickly**;
- with **LUT-Lock placement, attack time grows steeply** (roughly exponentially) with the
  number of LUTs.

We aimed to reproduce that *shape*. Absolute seconds depend on the machine and solver.

### 9.2 What we got: the benchmark circuits
Median attack time in seconds (number of DIPs in brackets). `>10800` = not broken within 3
hours. From `results/attack_summary.md`:

| circuit | LUTs | random | lutlock | lutlock_fill | **lutlock_wide** |
|---|---|---|---|---|---|
| c6288 | 24 (1 %) | 69 (18) | 0.32 (17) | 0.85 (14) | **91 (11)** |
| | 48 (2 %) | 79 (21) | 0.36 (17) | 1.6 (21) | **485 (24)** |
| | 72 (3 %) | 145 (22) | 7.1 (18) | 9.8 (25) | **> 10,800** |
| | 120 (5 %) | 581 (30) | 302 (29) | 9,057 (38) | **> 10,800** |
| c7552 | 35 | 1.4 | 0.88 | 1.1 | 1.5 |
| | 70 | 3.0 | 2.2 | 2.0 | 2.6 |
| | 105 | 5.6 | 3.5 | 3.4 | 5.3 |
| | 175 | 8.7 | 4.0 | 5.7 | **1,456** |

![Attack time vs number of LUTs, per circuit and strategy (results/attack_times.svg)](../results/attack_times.svg)

**What this means:**
1. **The PDF's shape is reproduced on c6288 with `lutlock_wide`.**
   - Random placement grows mildly, from about 1 to 10 minutes.
   - `lutlock_wide` goes from 1.5 min to 8 min, and then is **not broken in 3 hours at only
     3 % of the gates**.
2. **The first strategy we built (`lutlock`) was weaker than random**, up to 200× weaker on
   c6288.
   - It spreads LUTs one per output, so it puts them in **small cones with few inputs**.
   - As the worked example in 8.1 shows, the attacker settles a small cone with a handful of
     cheap questions.
   - Reading the PDF's Figure 5 more carefully (all LUTs in the logic of a single output) led
     to `lutlock_wide`: concentrate the LUTs in the cone that depends on the most inputs.
   - The DIP counts tell the story. `lutlock_wide` doesn't need many more questions (11–30);
     **each question is far harder** because it involves the whole multiplier.
3. **c7552 is weak for every strategy.** It has many narrow cones. `lutlock_wide` only pulls
   ahead at 5 % (1,456 s vs 8.7 s).
4. **Our random-placement times (about 70 s) are much longer than the PDF's (about 0.6 s).**
   The cause: every question involving a multiplier is expensive, however the LUTs are
   placed. The comparable quantity is the *ratio* between strategies, not the seconds.
5. **Random placement also breaks the design rules.** On c6288 it produced up to 18 pairs of
   adjacent LUTs and made the circuit slower (depth 124 → 139). Every `lutlock*` lock kept
   depth unchanged and had no adjacent LUTs.

### 9.3 What we got: the processor
| block | LUTs tried | slowest attack, any strategy |
|---|---|---|
| decoder | 2 / 4 / 8 | ≤ 0.02 s |
| ctrl_com | 4 / 8 / 12 | ≤ 0.05 s |
| ctrl_id | 8 / 16 / 30 | ≤ 0.30 s |
| **the deployed 48-bit lock** | 8 + 4 | ≈ 0.04 s (31 + 10 DIPs) |

**Every processor lock falls in under 0.3 seconds, whatever the placement.** This is the
honest processor result, and it is not a bug. These blocks are tiny (40–109 gates) and their
outputs depend on only a few inputs each. The opcode decoder in particular has 4 inputs, so it
can never hold more than 16 secrets worth asking about. Placement can only make each question
hard when there is a big, deep cone to hide in; these blocks have none.

### 9.4 Expected vs got, side by side

| expectation | outcome |
|---|---|
| Random placement falls fast | Yes on c7552 (≤ 9 s). On c6288, "fast" was minutes, because multipliers are hard for SAT in general. |
| LUT-Lock grows steeply with LUT count | **Yes**, but only with the `lutlock_wide` interpretation, and only on c6288 (and c7552 at 5 %). |
| Any rule-following placement beats random | **No.** Round-robin `lutlock` and `lutlock_fill` were weaker than random. *Which* cone the LUTs go in matters more than the four rules alone. |
| The processor's control logic is protected against the SAT attack | **No.** Under 0.3 s for every configuration. The blocks are too small. |

---

## 10. Hardware Trojans: what LUT-Lock does and does not stop (Phase 5, part 2)

### 10.1 What a hardware Trojan is
A **hardware Trojan** is a small, hidden modification to a chip that does something malicious
when a rare condition occurs. It has two parts:
- the **trigger**: the rare condition it waits for;
- the **payload**: the damage it does when triggered.

To stay hidden, the trigger must be rare enough that normal testing never sets it off.

To plant a *targeted* trigger (for example, "when the CPU runs a `nand` instruction") the
foundry has to find, in the netlist, the wire that carries that information. LUT-Lock's claim
is that it can hide those wires.

### 10.2 The three Trojans we built
All three are in [`trojan/trojan.sv`](../trojan/trojan.sv). They are inserted between the
commit-stage logic and the rest of the CPU, and only when building with `-DTROJAN`. The file
lives outside `verilog/`, so the normal design, synthesis and tests never see it.

| Trojan | trigger | payload |
|---|---|---|
| **T1** | slot 0 executes a `nand` with regA = regB = 7. Recognised from the **decoder's output** (`ctrl[0].alu_op == NAND`): this is the wire the foundry would have to find in the netlist ([line 37](../trojan/trojan.sv#L37)) | flip the lowest bit of the result |
| **T1B** | the same condition, recognised **directly from the raw opcode bits** with its own small comparator (`opcode == 1001`), never touching the locked decoder ([line 39](../trojan/trojan.sv#L39)) | the same |
| **T2** | a "time bomb": after 2^16 = 65,536 committed `beq` instructions ([line 46](../trojan/trojan.sv#L46)) | force the CPU to halt |

```mermaid
flowchart LR
    MEM[(memory)] -->|raw instruction bits| LB["IF line buffer"]
    LB -->|opcode bits| DEC["locked decoder<br/>(ctrl_id, with LUTs)"]
    LB -.->|"raw opcode bits<br/>(copied down the pipeline)"| T1B
    DEC -->|"CTRL flags:<br/>alu_op, is_beq"| COM["commit stage<br/>(ctrl_com, with LUTs)"]
    DEC -->|alu_op| T1
    DEC -->|is_beq| T2
    COM --> TJ{{"Trojan payload:<br/>flip a bit / force halt"}}
    T1 --> TJ
    T1B --> TJ
    T2 --> TJ
    TJ --> RF["register file /<br/>halt status"]
```

### 10.3 Do the Trojans work, and do they stay hidden?
`make trojan` ([`tools/lutlock/trojan.py`](../tools/lutlock/trojan.py), results in
`results/trojan.md`) runs:
- all 36 test programs (does the Trojan stay hidden?);
- two programs built to trigger the Trojans:
  - `trojan_trigger`, which runs `nand 7 7 …`;
  - [`trojan/beq_bomb.lc2k`](../trojan/beq_bomb.lc2k), a loop that commits about 72,000 `beq`
    instructions.

The Trojans are tested both on the plain processor and on the **locked processor with the
correct key**.

| Trojan | processor | normal programs passing | trigger program |
|---|---|---|---|
| T1 | plain and locked | 35/36 (only `trojan_trigger` differs) | **fires**: the stored results read `0xffffa5a4` instead of `0xffffa5a5` |
| T1B | plain and locked | 35/36 (only `trojan_trigger` differs) | **fires**, identically |
| T2 | plain and locked | **36/36** (no normal program reaches 65,536 `beq`s) | **fires**: `beq_bomb` halts after 72,822 instructions instead of 80,005 |

So all three Trojans are **stealthy**: they never trigger on the normal tests, so normal
testing would not catch them. They are also **effective** when triggered.

Importantly, they work on the locked chip too. **Locking does not disable a Trojan that is
already in place.** Here we inserted the Trojans with full knowledge of the design. The real
question is whether a foundry, holding only the *locked* netlist, could **find** where to
attach one. That is the next experiment.

### 10.4 Can the foundry find the wires a Trojan needs? (the netlist probe)
[`tools/lutlock/trojan_probe.py`](../tools/lutlock/trojan_probe.py) plays the foundry. For
each output of the original control blocks (for example `ctrl[0].is_beq`, "slot 0 is a
branch") and for **every wire** in the locked netlist, it asks a SAT solver:

> *Does this wire compute exactly that signal, **for every possible key**?*

([`matches()`, line 97](../tools/lutlock/trojan_probe.py#L97))

The "for every possible key" part is the point. The foundry does not know the key, so a wire
that only matches under *some* key is useless to them. A wire that matches whatever key is
loaded can be used as a trigger with certainty.

**Result for the lock as deployed** (`lutlock_wide`, 8 + 4 LUTs):

| signal the Trojan needs | used by | wires that compute it, for every key |
|---|---|---|
| `ctrl[0].alu_op[0]`, `ctrl[0].alu_op[1]` (is it a `nand`?) | T1 | 1 each: the block's own output wire |
| `ctrl[0].is_beq`, `ctrl[1].is_beq` | T2 | 1 and 2 |
| `commit_valid[0]`, `commit_valid[1]` (did it commit?) | T2 | 1 each |

Over all outputs, **34 of 38 `ctrl_id` outputs and 10 of 15 `ctrl_com` outputs can be located
for every key.** The LUTs hide only:
- `valid[1]`, `stall`, `insts_dispatched[1:0]` (`ctrl_id`);
- `wd0_jalr`, `wd1_jalr`, `wd1_load`, `error_status[1:0]` (`ctrl_com`).

**This contradicts what we expected.** The plan predicted that no Trojan signal would be
locatable in the locked netlist; with this lock, all of them are.

Why: `lutlock_wide` deliberately concentrates every LUT in the widest cone. That is what made
c6288 hard to attack, and in `ctrl_id` the widest cone is the issue logic (`valid`, `stall`,
`insts_dispatched`). The decoder outputs lie **outside every LUT's cone**, so they are left
exactly as readable as before.

**How placement changes this.** We rebuilt locks with each strategy and counted the outputs
that no wire computes for every key:

| block | LUTs | lutlock_wide | lutlock | lutlock_fill | random |
|---|---|---|---|---|---|
| ctrl_id | 8 | 4/38 hidden (0 of 4 Trojan signals) | 13/38 (2 of 4) | 13/38 (2 of 4) | 21/38 (1 of 4) |
| ctrl_id | 34 (full) | 33/38 (4 of 4) | 35/38 (4 of 4) | 35/38 (4 of 4) | 32/38 (4 of 4) |
| ctrl_com | 4 | 5/15 (0 of 2) | 15/15 (2 of 2) | 15/15 (2 of 2) | 12/15 (1 of 2) |
| ctrl_com | 13 (full) | 15/15 (2 of 2) | 15/15 (2 of 2) | 15/15 (2 of 2) | 14/15 (2 of 2) |

So there is a **trade-off**:
- To resist the SAT attack (on big circuits), the LUTs should be **concentrated** in one wide
  cone.
- To hide many signals from a Trojan-planting foundry, they must be **spread** over many cones.
- In these small blocks, hiding every Trojan signal requires filling the blocks up to the
  maximum number of LUTs the rules allow.

### 10.5 The bypass: a Trojan doesn't need the locked logic at all
Even if every decoder output were hidden, there is another route.
- The opcode bits arrive from memory and are picked straight out of the fetch line buffer
  ([`verilog/stage_id.sv:43`](../verilog/stage_id.sv#L43)) before the locked decoder ever sees
  them. A copy is also carried down the pipeline.
- No key bit is involved in any of that.
- The probe confirms it: each Trojan signal depends only on key-free inputs
  ([`support()`, line 109](../tools/lutlock/trojan_probe.py#L109)). For example,
  "slot 0 is a `nand`" depends only on the 4 opcode bits of slot 0.
- A comparator built by the attacker on those bits (they know the public LC2K encoding, `nand`
  = `1001`) is **proven** equal to the signal for every input.

**T1B is exactly that Trojan, and it fires on the locked chip.** This is the "Mostly" in the
PDF's claim that LUT-Lock *mostly* prevents targeted Trojans. In this processor, the raw
instruction bits are an open door the lock cannot close.

### 10.6 One more limit: buy one chip
Section 9.3 showed that the processor's locks fall to the SAT attack in under 0.3 s. A foundry
that also buys one working chip therefore recovers a working key almost instantly
(`make demo` shows ≈ 0.03–0.07 s). After that, nothing in these blocks is hidden.

---

## 11. Summary: what LUT-Lock protects against, and what it doesn't

| threat | protected? | evidence |
|---|---|---|
| **Overproduction / selling unlicensed chips** (foundry has no key, no working chip) | **Yes.** An unprogrammed or wrongly keyed chip fails every program. | Section 7: 0/36 with no key; 1000/1000 random keys fail all 36. |
| **Reverse engineering the hidden gates from the netlist alone** | **Yes, for the 12 hidden gates** (16 possible functions each). The rest of the design is unchanged and readable. | Section 6.4 |
| **SAT attack on large logic** (foundry also has a working chip) | **Yes, with the right placement.** c6288 with `lutlock_wide`: > 3 h at 3 %. | Section 9.2 |
| **SAT attack on the processor's control blocks** | **No.** < 0.3 s for every configuration: the blocks are too small. | Section 9.3 |
| **"Approximately right" keys** | **Partly.** 6.1 % of one-LUT-wrong keys pass every test program. | Section 7.3 |
| **Targeted Trojan via the decoder outputs** | **Not with the deployed lock** (signals still locatable). Possible only with LUTs at full capacity. | Section 10.4 |
| **Targeted Trojan via the raw instruction bits** | **No**, whatever the placement. | Section 10.5 |
| **Trojans not tied to specific signals** (e.g. a bomb on a clock counter) | **No.** Locking was never meant to address these. | (the PDF's own scope) |

The honest overall conclusion:
- **The method works on large circuits when the LUTs are placed in the widest cone.**
- **On this small processor's control logic it provides real protection against
  overproduction and casual copying, but not against an attacker with a working chip, and
  only limited protection against Trojans.**
- A processor-scale result would need locking a much larger piece of the core (the
  walkthrough's §7 "whole-core" extension).

---

## 12. How to reproduce everything

All commands are run from the repository root. The Makefile finds the open-source tools
itself.

| what | command | time |
|---|---|---|
| run all 36 programs on the plain processor | `make -j10 regress` | about a minute |
| same, with gate-level control blocks (`regress.gate`) and the synthesized-CPU variants | `make regress.gate`, `make regress.syn`, `make regress.hsyn` | minutes each |
| prove the gate-level blocks equal their Verilog | `make equiv-gate` | seconds |
| record the workload traces (for rule 2) | `make traces` | ~1 min |
| create the lock (`build/lock/`, `results/lock_report.md`) | `make lock` (change settings with `make relock LOCK_STRATEGY=random LOCK_SEED=7`) | seconds |
| run all programs on the locked CPU | `make regress.locked` (correct key), `make regress.locked KEY=none` (no key) | ~1 min |
| prove locked + correct key == original | `make equiv-locked` | seconds |
| **the one-command demo**: correct key, no key, 3 random keys, proof, a SAT attack on `ctrl_id` | **`make demo`** → `results/demo.md` | ~20 s |
| wrong-key study (section 7) | `make wrongkey WRONGKEY_JOBS=8` → `results/wrongkey.md` | ~10 min |
| Trojan study and netlist probe (section 10) | `make trojan` → `results/trojan.md` | ~2 min |
| SAT-attack grid (sections 8–9) | `make attack ATTACK_TIMEOUT=10800 ATTACK_JOBS=10`, then `make attack-summary` | **hours** (≈ 3.5 h on 12 cores). Use few jobs on a laptop. |
| unit tests of the Python tools | `make pytest` | ~1 min |

**Where things live:**

```
verilog/            the processor
  decoder.sv          the only place opcodes are interpreted
  ctrl_id.sv          ID-stage control (locked)
  ctrl_com.sv         COM-stage control (locked)
  lut.sv              the LUT primitive
  key_reg.sv          the key shift register
test/cpu_test.sv    testbench (+KEY=<file> loads a key, +NOVCD skips waveforms)
programs/           the 36 test programs;  golden/  their reference outputs
tools/lutlock/      the Python tools
  netlist.py          read and simulate gate netlists
  metrics.py          cones, signal probability
  trace.py            workload traces → signal probability
  place.py            placement rules and strategies
  emit.py             swap gates for LUTs, write the locked netlist and key
  lock.py             `make lock`
  cnf.py              SAT encoding and equivalence proofs
  attack.py           the SAT attack
  experiment.py       `make attack` grid, summary, plot
  wrongkey.py         `make wrongkey`
  trojan.py           `make trojan`
  trojan_probe.py     the netlist probe
  demo.py             `make demo`
  tests/              unit tests
trojan/             Trojan study only (never part of the real design)
benchmarks/iscas85/ c6288, c7552 and smaller test circuits
build/lock/         the generated lock (locked netlists, key.hex, lock.json)
results/            every result table and plot quoted in this document
docs/               this file, the walkthrough (plan), PROGRESS.md (detailed log)
```

---

## 13. Glossary

| term | meaning |
|---|---|
| **ALU** | Arithmetic logic unit: the part of the CPU that adds, NANDs, etc. |
| **Combinational logic** | Logic with no memory: outputs depend only on current inputs. |
| **Cone (of an output)** | All gates that can influence that output. |
| **Cycle-exact** | Same results on the same clock cycles as the reference. |
| **DIP (distinguishing input pattern)** | An input on which two still-possible keys give different outputs. Each one the SAT attack finds rules out many wrong keys. |
| **Equivalent key** | A key that differs from ours in some bits but makes the circuit compute exactly the same function. Counts as a successful attack. |
| **Foundry** | The factory that manufactures the chip. Untrusted in this project. |
| **Golden outputs** | Reference results from the unmodified processor (`golden/`). |
| **ISCAS-85** | A standard set of benchmark circuits used throughout the logic-locking literature (c6288, c7552, …). |
| **Key** | The secret configuration bits of all the LUTs (48 bits here). |
| **LUT (look-up table)** | A tiny programmable memory that can act as any logic gate of its inputs; a LUT2 has 2 inputs and 4 configuration bits. |
| **Miter** | Two circuits fed the same inputs with their outputs compared. If a SAT solver finds no input where they differ, the circuits are proven equivalent. |
| **Netlist** | The design as a list of gates and the wires between them; what the foundry receives. |
| **Opcode** | The 4 bits of an instruction that say which instruction it is. |
| **Oracle** | A working chip the attacker can query for correct outputs. |
| **Pipeline** | Splitting instruction execution into stages that work on different instructions at once. |
| **Placement** | The choice of which gates become LUTs. |
| **SAT solver** | A program that, given a logical formula, finds values making it true or proves none exist (UNSAT). |
| **SAT attack** | The key-recovery attack of section 8: repeatedly find a DIP, query the oracle, eliminate keys. |
| **Signal probability** | The fraction of time a wire is 1. Rule 2 prefers gates near 0 % or 100 %. |
| **Synthesis** | Converting a hardware description (Verilog) into a gate netlist (we use Yosys). |
| **Hardware Trojan** | A hidden malicious modification: a rare *trigger* condition that activates a *payload*. |
| **Unit-delay depth** | The number of gates on the longest input-to-output path; a proxy for speed. |
| **Verilator** | The open-source simulator we use to run programs on the processor. |
