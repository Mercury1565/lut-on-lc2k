"""Gate-level netlist read from Yosys JSON (`write_json`), as a DAG.

The flow (yosys/synth.sh) maps to the internal gate cells $_AND_ $_NAND_ $_OR_ $_NOR_
$_XOR_ $_XNOR_ $_ANDNOT_ $_ORNOT_ $_MUX_ $_NOT_ ($_BUF_ is accepted too).
Purely combinational blocks only (any other cell type is an error).

Signals are Yosys bit ids (ints) or the constants "0"/"1" ("x"/"z" are refused).
Primary inputs (PIs) and outputs (POs) are flattened bit by bit in port order, LSB first,
so bit k of the PI vector is `netlist.pi_bits[k]`. The same order is used by the
Verilator cross-check (vcheck.py) and, later, the .bench writer.

Simulation is bit-parallel: each signal holds a numpy uint64 array, one bit per test
vector (64 vectors per word).
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field

import numpy as np

# Yosys simple-cell semantics (yosys/techlibs/common/simcells.v)
#   $_ANDNOT_: Y = A & ~B      $_ORNOT_: Y = A | ~B      $_MUX_: Y = S ? B : A
GATE_INPUTS = {
    "$_BUF_": ("A",), "$_NOT_": ("A",),
    "$_AND_": ("A", "B"), "$_NAND_": ("A", "B"), "$_OR_": ("A", "B"), "$_NOR_": ("A", "B"),
    "$_XOR_": ("A", "B"), "$_XNOR_": ("A", "B"), "$_ANDNOT_": ("A", "B"), "$_ORNOT_": ("A", "B"),
    "$_MUX_": ("A", "B", "S"),
}
# Short gate names (used in reports and, later, .bench)
SHORT = {t: t.strip("$_") for t in GATE_INPUTS}

# LUT-Lock LUTs (created by the locking tool, never by Yosys):
#   type "$_LUT2_"/"$_LUT3_", ins = [a, b, (c,)] + [cfg0, cfg1, ...] (cfg = key bits)
#   out = cfg[{c,b,a}]
LUT_TYPES = {"$_LUT2_": 2, "$_LUT3_": 3}
SHORT.update({"$_LUT2_": "LUT2", "$_LUT3_": "LUT3"})


def lut_n(gtype: str) -> int:
    return LUT_TYPES.get(gtype, 0)

ONES = np.uint64(0xFFFFFFFFFFFFFFFF)


def eval_gate(gtype: str, ins: list[np.ndarray]) -> np.ndarray:
    """Evaluate one gate on bit-parallel uint64 operands (in GATE_INPUTS pin order)."""
    n = LUT_TYPES.get(gtype)
    if n:
        data, cfg = ins[:n], ins[n:]
        out = np.zeros_like(data[0])
        for idx in range(1 << n):
            term = cfg[idx]
            for k in range(n):
                term = term & (data[k] if (idx >> k) & 1 else ~data[k])
            out = out | term
        return out
    if gtype == "$_BUF_":
        return ins[0]
    if gtype == "$_NOT_":
        return ~ins[0]
    a, b = ins[0], ins[1]
    if gtype == "$_AND_":
        return a & b
    if gtype == "$_NAND_":
        return ~(a & b)
    if gtype == "$_OR_":
        return a | b
    if gtype == "$_NOR_":
        return ~(a | b)
    if gtype == "$_XOR_":
        return a ^ b
    if gtype == "$_XNOR_":
        return ~(a ^ b)
    if gtype == "$_ANDNOT_":
        return a & ~b
    if gtype == "$_ORNOT_":
        return a | ~b
    if gtype == "$_MUX_":
        s = ins[2]
        return (a & ~s) | (b & s)
    raise ValueError(f"unsupported gate {gtype}")


def truth_table(gtype: str) -> int:
    """Truth table of a gate as an integer: bit {c,b,a} = output for pins (A,B,S)=(a,b,c).

    This is the LUT configuration order cfg[{c,b,a}] used across the project
    (Verilog lut.sv, .bench, key file): `a` is the gate's first pin.
    """
    n = len(GATE_INPUTS[gtype])
    tt = 0
    for idx in range(1 << n):
        ins = [np.array([ONES if (idx >> k) & 1 else np.uint64(0)], dtype=np.uint64) for k in range(n)]
        if eval_gate(gtype, ins)[0] & np.uint64(1):
            tt |= 1 << idx
    return tt


@dataclass
class Gate:
    name: str
    type: str
    ins: list            # signals in GATE_INPUTS pin order
    out: int


@dataclass
class Port:
    name: str
    direction: str
    bits: list           # signals, LSB first


@dataclass
class Netlist:
    top: str
    ports: list[Port]
    gates: list[Gate]                     # topological order
    pi_bits: list = field(default_factory=list)   # bit ids, LSB-first over input ports
    po_bits: list = field(default_factory=list)   # signals (id or "0"/"1"), over output ports
    driver: dict = field(default_factory=dict)    # bit id -> Gate

    # ---------- construction ----------
    @classmethod
    def from_yosys_json(cls, path: str, top: str | None = None) -> "Netlist":
        with open(path) as f:
            data = json.load(f)
        mods = data["modules"]
        if top is None:
            tops = [m for m, v in mods.items() if v.get("attributes", {}).get("top")]
            top = tops[0] if tops else next(iter(mods))
        mod = mods[top]

        def sig(b):
            if isinstance(b, int):
                return b
            if b in ("0", "1"):
                return b
            raise ValueError(f"{path}: undriven/x constant {b!r} in netlist")

        ports = [Port(n, p["direction"], [sig(b) for b in p["bits"]]) for n, p in mod["ports"].items()]
        if any(p.direction == "inout" for p in ports):
            raise ValueError("inout ports not supported")

        gates = []
        for name, c in mod["cells"].items():
            t = c["type"]
            if t not in GATE_INPUTS:
                raise ValueError(f"{path}: unsupported cell {name} of type {t} (combinational gates only)")
            conn = c["connections"]
            gates.append(Gate(name, t, [sig(conn[p][0]) for p in GATE_INPUTS[t]], sig(conn["Y"][0])))

        nl = cls(top, ports, gates)
        nl.pi_bits = [b for p in ports if p.direction == "input" for b in p.bits]
        nl.po_bits = [b for p in ports if p.direction == "output" for b in p.bits]
        nl._toposort()
        return nl

    def _toposort(self):
        self.driver = {}
        for g in self.gates:
            if g.out in self.driver:
                raise ValueError(f"signal {g.out} has two drivers")
            self.driver[g.out] = g
        pis = set(self.pi_bits)
        order, state = [], {}

        def visit(g):  # iterative DFS (netlists can be deep)
            stack = [(g, 0)]
            while stack:
                node, i = stack.pop()
                if i == 0:
                    if state.get(node.name) == 2:
                        continue
                    if state.get(node.name) == 1:
                        raise ValueError(f"combinational loop through {node.name}")
                    state[node.name] = 1
                if i < len(node.ins):
                    stack.append((node, i + 1))
                    s = node.ins[i]
                    if isinstance(s, int) and s not in pis:
                        if s not in self.driver:
                            raise ValueError(f"signal {s} (input of {node.name}) has no driver")
                        d = self.driver[s]
                        if state.get(d.name) != 2:
                            stack.append((d, 0))
                else:
                    state[node.name] = 2
                    order.append(node)

        for g in self.gates:
            if state.get(g.name) != 2:
                visit(g)
        self.gates = order

    # ---------- structure ----------
    @property
    def n_pi(self) -> int:
        return len(self.pi_bits)

    @property
    def n_po(self) -> int:
        return len(self.po_bits)

    def port(self, name: str) -> Port:
        return next(p for p in self.ports if p.name == name)

    def pi_index(self) -> dict:
        """(port name, bit) -> index into pi_bits."""
        out, k = {}, 0
        for p in self.ports:
            if p.direction == "input":
                for i in range(len(p.bits)):
                    out[(p.name, i)] = k
                    k += 1
        return out

    def po_names(self) -> list:
        return [(p.name, i) for p in self.ports if p.direction == "output" for i in range(len(p.bits))]

    def port_slices(self, direction: str):
        """[(port name, offset, width)] in vector order for 'input' or 'output'."""
        out, off = [], 0
        for p in self.ports:
            if p.direction == direction:
                out.append((p.name, off, len(p.bits)))
                off += len(p.bits)
        return out

    def fanout(self) -> dict:
        """signal -> list of gates reading it."""
        fo = {}
        for g in self.gates:
            for s in g.ins:
                fo.setdefault(s, []).append(g)
        return fo

    def levels(self) -> dict:
        """Unit-delay level of every signal (PI/const = 0, gate output = 1 + max input)."""
        lvl = {b: 0 for b in self.pi_bits}
        for g in self.gates:
            lvl[g.out] = 1 + max((lvl.get(s, 0) if isinstance(s, int) else 0) for s in g.ins)
        return lvl

    def depth(self) -> int:
        lvl = self.levels()
        return max((lvl.get(s, 0) for s in self.po_bits if isinstance(s, int)), default=0)

    # ---------- simulation ----------
    def simulate(self, pi_words: np.ndarray) -> np.ndarray:
        """pi_words: uint64 array [n_pi, n_words] (bit j of word w = vector 64*w+j).
        Returns PO words [n_po, n_words]."""
        pi_words = np.asarray(pi_words, dtype=np.uint64)
        assert pi_words.shape[0] == self.n_pi
        nw = pi_words.shape[1]
        val = {"0": np.zeros(nw, np.uint64), "1": np.full(nw, ONES, np.uint64)}
        for k, b in enumerate(self.pi_bits):
            val[b] = pi_words[k]
        for g in self.gates:
            val[g.out] = eval_gate(g.type, [val[s] for s in g.ins])
        return np.stack([val[s] for s in self.po_bits]) if self.po_bits else np.zeros((0, nw), np.uint64)

    def eval_ints(self, vectors: list[int]) -> list[int]:
        """Convenience: PI vectors as ints (bit k = pi_bits[k]) -> PO vectors as ints."""
        n = len(vectors)
        nw = (n + 63) // 64
        pw = np.zeros((self.n_pi, nw), np.uint64)
        for j, v in enumerate(vectors):
            for k in range(self.n_pi):
                if (v >> k) & 1:
                    pw[k, j // 64] |= np.uint64(1) << np.uint64(j % 64)
        po = self.simulate(pw)
        res = []
        for j in range(n):
            w, sh = j // 64, np.uint64(j % 64)
            res.append(sum(int((po[k, w] >> sh) & np.uint64(1)) << k for k in range(self.n_po)))
        return res


def random_pi_words(n_pi: int, n_vectors: int, seed: int = 0) -> np.ndarray:
    """Uniform random PI vectors, packed [n_pi, ceil(n/64)] (extra bits are random too)."""
    rng = np.random.default_rng(seed)
    nw = (n_vectors + 63) // 64
    return rng.integers(0, 2**64, size=(n_pi, nw), dtype=np.uint64)
