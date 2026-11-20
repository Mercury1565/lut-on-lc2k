"""What can an attacker holding only the locked netlist find to attach a Trojan to?

A Trojan trigger needs a wire that carries a known signal t(x), for example "this
instruction is a BEQ". Without the key, a wire is only useful if it carries t(x) for
every key. For every output t of the original block and every wire s of the locked
netlist, SAT decides whether s == t (or s == NOT t) for every input and every key.
The same check with the key fixed (correct key, one random key) is shown for contrast.

Bypass: SAT also finds which block inputs t depends on. None of them is a key bit, so
the attacker can rebuild t with a comparator of their own; SAT proves it equals t.
"""

from __future__ import annotations

import os
import random
from dataclasses import dataclass

from pysat.solvers import Cadical153

from ..circuit.cnf import VarPool, add_xor_clauses, encode
from ..circuit.netlist import Netlist
from .deployed_lock import DeployedLock

# CTRL fields (verilog/sys_defs.svh): 12 bits per instruction slot, bit 0 first.
CTRL_FIELDS = [
    "alu_op[0]",
    "alu_op[1]",
    "is_illegal",
    "is_halt",
    "is_jalr",
    "is_beq",
    "is_store",
    "is_load",
    "dest_is_regB",
    "writes_reg",
    "reads_regB",
    "reads_regA",
]
# The block outputs the Trojans in trojan/trojan.sv use.
TROJAN_SIGNALS = {
    ("ctrl_id", "ctrl[0].alu_op[0]"): "T1",
    ("ctrl_id", "ctrl[0].alu_op[1]"): "T1",
    ("ctrl_id", "ctrl[0].is_beq"): "T2",
    ("ctrl_id", "ctrl[1].is_beq"): "T2",
    ("ctrl_com", "commit_valid[0]"): "T2",
    ("ctrl_com", "commit_valid[1]"): "T2",
}
# Locks to compare in the placement sweep: block -> LUT counts.
COVERAGE_SIZES = {"ctrl_id": [8, 34], "ctrl_com": [4, 13]}


@dataclass
class Target:
    label: str  # e.g. "ctrl[0].is_beq"
    signal: int  # the output bit in the original netlist
    out_index: int  # its position in the original's output_bits


def targets(orig: Netlist) -> list[Target]:
    """Every output bit of the original block that isn't a constant."""
    found, k = [], 0
    for p in orig.ports:
        if p.direction != "output":
            continue
        for i, b in enumerate(p.bits):
            if isinstance(b, int):
                label = (
                    f"ctrl[{i // 12}].{CTRL_FIELDS[i % 12]}"
                    if p.name == "ctrl"
                    else f"{p.name}[{i}]"
                )
                found.append(Target(label, b, k))
            k += 1
    return found


class Probe:
    """The original block and (optionally) a locked copy in one SAT solver, sharing their inputs."""

    def __init__(self, orig: Netlist, locked: Netlist | None = None):
        self.orig = orig
        self.pool, clauses = VarPool(), []
        self.orig_vars = encode(orig, self.pool, clauses)
        self.netlist = locked or orig  # the netlist the attacker searches
        if locked:
            shared_inputs = {b: self.orig_vars[b] for b in orig.input_bits}
            self.vars = encode(locked, self.pool, clauses, shared_inputs)
        else:
            self.vars = self.orig_vars
        has_key = locked is not None and locked.has_port("key")
        self.key_vars = (
            [self.vars[b] for b in locked.port("key").bits] if has_key else []
        )
        self.solver = Cadical153(bootstrap_with=clauses)

    def add(self, clauses: list):
        for clause in clauses:
            self.solver.add_clause(clause)

    def xor(self, a: int, b: int) -> int:
        d = self.pool.new()
        clauses = []
        add_xor_clauses(clauses, a, b, d)
        self.add(clauses)
        return d

    def wires(self) -> list:
        """(label, variable, kind) of every wire in the searched netlist except key bits.
        kind is "PI" (an input), "PO" (an output) or "gate"."""
        output_label = {}
        for p in self.netlist.ports:
            if p.direction == "output":
                for i, b in enumerate(p.bits):
                    output_label.setdefault(b, f"{p.name}[{i}]")
        wires = []
        for p in self.netlist.ports:
            if p.direction == "input" and p.name != "key":
                wires += [
                    (f"{p.name}[{i}]", self.vars[b], "PI") for i, b in enumerate(p.bits)
                ]
        for g in self.netlist.gates:
            kind = "PO" if g.out in output_label else "gate"
            wires.append((output_label.get(g.out, g.name), self.vars[g.out], kind))
        return wires

    def matches(self, target: Target, key: int | None = None) -> list:
        """Wires equal to the target (or its complement) for every input, and for every key
        unless `key` is given. Returns [(label, kind, "=" or "~")]."""
        t = self.orig_vars[target.signal]
        fixed_key = (
            [v if (key >> i) & 1 else -v for i, v in enumerate(self.key_vars)]
            if key is not None
            else []
        )
        found = []
        for label, var, kind in self.wires():
            differ = self.xor(var, t)
            if not self.solver.solve(assumptions=fixed_key + [differ]):
                found.append((label, kind, "="))
            elif not self.solver.solve(assumptions=fixed_key + [-differ]):
                found.append((label, kind, "~"))
        return found

    def support(self, target: Target) -> list:
        """The (port, bit) inputs the target depends on: flipping that input alone can change it."""
        t = self.orig_vars[target.signal]
        found = []
        for p in self.orig.ports:
            if p.direction != "input" or p.name == "key":
                continue
            for i, b in enumerate(p.bits):
                # A second copy of the original that shares every input except b.
                clauses = []
                shared = {x: self.orig_vars[x] for x in self.orig.input_bits if x != b}
                copy = encode(self.orig, self.pool, clauses, shared)
                self.add(clauses)
                if self.solver.solve(
                    assumptions=[
                        self.orig_vars[b],
                        -copy[b],
                        self.xor(t, copy[target.signal]),
                    ]
                ):
                    found.append((p.name, i))
        return found

    def own_comparator_works(self, target: Target, support: list) -> bool:
        """Build t as a sum of minterms over its support inputs only, and prove it equals t."""
        position = self.orig.input_index()
        support_vars = [
            self.orig_vars[self.orig.port(port).bits[i]] for port, i in support
        ]
        minterms = []
        for m in range(1 << len(support)):
            vector = sum(
                1 << position[name] for k, name in enumerate(support) if (m >> k) & 1
            )
            if (self.orig.eval_ints([vector])[0] >> target.out_index) & 1:
                minterms.append(m)
        comparator = self.pool.new()
        terms = []
        for m in minterms:
            term = self.pool.new()
            literals = [v if (m >> k) & 1 else -v for k, v in enumerate(support_vars)]
            self.add([[term] + [-x for x in literals]] + [[-term, x] for x in literals])
            terms.append(term)
        self.add([[-comparator] + terms] + [[comparator, -term] for term in terms])
        return not self.solver.solve(
            assumptions=[self.xor(comparator, self.orig_vars[target.signal])]
        )


def wires_inside(found: list) -> list:
    """Matches on internal wires or outputs (an input wire is not part of the locked logic)."""
    return [m for m in found if m[1] in ("gate", "PO")]


def hidden_outputs(orig: Netlist, lk) -> list:
    """Labels of the outputs that no wire of the locked netlist carries for every key."""
    probe = Probe(orig, lk.netlist)
    return [t.label for t in targets(orig) if not wires_inside(probe.matches(t))]


def probe_block(block: str, orig: Netlist, lk, random_key: int) -> list:
    unlocked = Probe(orig)
    locked = Probe(orig, lk.netlist)
    rows = []
    for t in targets(orig):
        trojan = TROJAN_SIGNALS.get((block, t.label), "")
        support = locked.support(t) if trojan else []
        rows.append(
            dict(
                block=block,
                target=t.label,
                trojan=trojan,
                unlocked=unlocked.matches(t),
                key_indep=locked.matches(t),
                correct_key=locked.matches(t, lk.key),
                random_key=locked.matches(t, random_key),
                support=support,
                comparator=locked.own_comparator_works(t, support) if trojan else None,
            )
        )
    return rows


def probe_deployed_lock(lock_dir: str = "build/lock", seed: int = 5) -> list:
    lock = DeployedLock(lock_dir)
    rng = random.Random(seed)
    rows = []
    for block, (orig, lk) in lock.blocks.items():
        rows += probe_block(block, orig, lk, rng.getrandbits(lk.key_bits))
    return rows


def coverage_sweep(
    sizes: dict,
    strategies=("lutlock_wide", "lutlock", "lutlock_fill", "random"),
    seed: int = 1,
    synth_dir: str = "synth",
    trace_dir: str = "output_trace",
) -> list:
    """For other locks (built in memory only), how many outputs each one hides."""
    from ..locking.lock_cpu import lock_block

    rows = []
    for block, lut_counts in sizes.items():
        path = os.path.join(synth_dir, f"{block}.json")
        orig = Netlist.from_yosys_json(path)
        for n in lut_counts:
            for strategy in strategies:
                lk, info = lock_block(block, path, n, strategy, seed, trace_dir, None)
                hidden = hidden_outputs(orig, lk)
                rows.append(
                    dict(
                        block=block,
                        n=n,
                        placed=info["placed"],
                        strategy=strategy,
                        outputs=len(targets(orig)),
                        hidden=hidden,
                        trojan_hidden=[
                            t for t in hidden if (block, t) in TROJAN_SIGNALS
                        ],
                    )
                )
    return rows


# ---- printed reports ----


def _format_matches(found: list, kinds=("gate", "PO", "PI")) -> str:
    found = [m for m in found if m[1] in kinds]
    if not found:
        return "0"
    shown = ", ".join(
        f"`{'~' if polarity == '~' else ''}{label}`" for label, _, polarity in found[:4]
    )
    return f"{len(found)}: {shown}" + (" ..." if len(found) > 4 else "")


def _format_support(support: list) -> str:
    by_port = {}
    for port, i in support:
        by_port.setdefault(port, []).append(i)
    return ", ".join(
        f"{port}[{','.join(map(str, bits))}]" for port, bits in by_port.items()
    )


def probe_report(rows: list) -> str:
    lines = [
        "### Netlist probe: can the net a Trojan needs be located in the locked netlist?",
        "",
        "For each output of the original block (the decoder/control signal a Trojan would tap), "
        "the number of nets of each netlist that compute it (or its complement, `~`) for every input, "
        "decided by SAT per net. *Every key* = the match holds whatever key is loaded: the only kind "
        "of match a foundry without the key can rely on. A match for the correct or for one random "
        "key is shown for contrast.",
        "",
        "**Signals the Phase 5 Trojans use:**",
        "",
        "| block | signal | Trojan | unlocked netlist | locked, correct key | locked, one random key | "
        "**locked, every key** |",
        "|---|---|---|---|---|---|---|",
    ]
    for r in rows:
        if r["trojan"]:
            lines.append(
                f"| {r['block']} | `{r['target']}` | {r['trojan']} | {_format_matches(r['unlocked'])} | "
                f"{_format_matches(r['correct_key'])} | {_format_matches(r['random_key'])} | "
                f"**{_format_matches(r['key_indep'], ('gate', 'PO'))}** |"
            )
    lines += [
        "",
        "**All block outputs:**",
        "",
        "| block | outputs | locatable for every key | hidden (no net matches for every key) |",
        "|---|---|---|---|",
    ]
    for block in dict.fromkeys(r["block"] for r in rows):
        block_rows = [r for r in rows if r["block"] == block]
        hidden = [r["target"] for r in block_rows if not wires_inside(r["key_indep"])]
        lines.append(
            f"| {block} | {len(block_rows)} | {len(block_rows) - len(hidden)} | {len(hidden)}: "
            + ", ".join(f"`{t}`" for t in hidden)
            + " |"
        )
    lines += [
        "",
        "### The bypass: support of each Trojan signal, and a comparator of the attacker's own",
        "",
        "The support is the set of block inputs the signal depends on (SAT). None of them is a key "
        "bit. The comparator is the signal's truth table over its support, built from the public ISA "
        "/ the original function; SAT proves it equal to the signal for every input.",
        "",
        "| block | signal | support | own comparator == signal |",
        "|---|---|---|---|",
    ]
    for r in rows:
        if r["trojan"]:
            lines.append(
                f"| {r['block']} | `{r['target']}` | {_format_support(r['support'])} | "
                f"{'yes (miter UNSAT)' if r['comparator'] else 'NO'} |"
            )
    return "\n".join(lines) + "\n"


def coverage_report(rows: list) -> str:
    lines = [
        "### Placement vs what stays locatable (locks built in memory, same seed and traces as `make lock`)",
        "",
        "| block | LUTs | strategy | outputs hidden for every key | Trojan signals hidden |",
        "|---|---|---|---|---|",
    ]
    for r in rows:
        n_trojan = sum(1 for (b, _) in TROJAN_SIGNALS if b == r["block"])
        hidden = r["trojan_hidden"]
        lines.append(
            f"| {r['block']} | {r['placed']} | {r['strategy']} | {len(r['hidden'])} / {r['outputs']} | "
            f"{len(hidden)} / {n_trojan}"
            + (": " + ", ".join(f"`{t}`" for t in hidden) if hidden else "")
            + " |"
        )
    return "\n".join(lines) + "\n"
