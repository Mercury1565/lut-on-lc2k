"""A combinational gate-level netlist (read from Yosys JSON) and a fast simulator.

A signal is either a Yosys bit id (an int) or one of the constants "0" and "1".
Input and output bits are listed port by port, least significant bit first.

The simulator is bit-parallel: every signal holds an array of 64-bit words, so each
word carries 64 test vectors at once.
"""

from __future__ import annotations

import json
from dataclasses import dataclass

import numpy as np

ALL_ONES = np.uint64(0xFFFFFFFFFFFFFFFF)

# Input pins of each Yosys gate cell, in order.
GATE_PINS = {
    "$_BUF_": ("A",),
    "$_NOT_": ("A",),
    "$_AND_": ("A", "B"),
    "$_NAND_": ("A", "B"),
    "$_OR_": ("A", "B"),
    "$_NOR_": ("A", "B"),
    "$_XOR_": ("A", "B"),
    "$_XNOR_": ("A", "B"),
    "$_ANDNOT_": ("A", "B"),
    "$_ORNOT_": ("A", "B"),
    "$_MUX_": ("A", "B", "S"),
}

GATE_FUNCTIONS = {
    "$_BUF_": lambda a: a,
    "$_NOT_": lambda a: ~a,
    "$_AND_": lambda a, b: a & b,
    "$_NAND_": lambda a, b: ~(a & b),
    "$_OR_": lambda a, b: a | b,
    "$_NOR_": lambda a, b: ~(a | b),
    "$_XOR_": lambda a, b: a ^ b,
    "$_XNOR_": lambda a, b: ~(a ^ b),
    "$_ANDNOT_": lambda a, b: a & ~b,
    "$_ORNOT_": lambda a, b: a | ~b,
    "$_MUX_": lambda a, b, s: (a & ~s) | (b & s),
}

# LUTs are added by the locking tool, never by Yosys. A LUT's inputs are its data inputs
# [a, b] or [a, b, c] followed by its configuration bits (the key bits).
# Its output is cfg[index], where index is the data inputs read as a binary number {c, b, a}.
LUT_SIZE = {"$_LUT2_": 2, "$_LUT3_": 3}


def eval_lut(n: int, inputs: list) -> np.ndarray:
    data, cfg = inputs[:n], inputs[n:]
    out = np.zeros_like(data[0])
    for index in range(1 << n):
        selected = cfg[index]
        for k in range(n):
            selected = selected & (data[k] if (index >> k) & 1 else ~data[k])
        out = out | selected
    return out


def eval_gate(gate_type: str, inputs: list) -> np.ndarray:
    if gate_type in LUT_SIZE:
        return eval_lut(LUT_SIZE[gate_type], inputs)
    return GATE_FUNCTIONS[gate_type](*inputs)


def truth_table(gate_type: str) -> int:
    """The gate's truth table as an int: bit i is the output when pin k has the value of bit k of i.

    This is also the LUT configuration that reproduces the gate, in the bit order used
    everywhere (verilog/lut.sv, .bench files, key files).
    """
    n = len(GATE_PINS[gate_type])
    table = 0
    for i in range(1 << n):
        pins = [
            np.array([ALL_ONES if (i >> k) & 1 else 0], np.uint64) for k in range(n)
        ]
        if eval_gate(gate_type, pins)[0] & np.uint64(1):
            table |= 1 << i
    return table


@dataclass
class Gate:
    name: str
    type: str
    ins: list  # input signals, in GATE_PINS order (LUTs: data inputs, then config bits)
    out: int  # output signal


@dataclass
class Port:
    name: str
    direction: str  # "input" or "output"
    bits: list  # signals, LSB first


class Netlist:
    def __init__(self, top: str, ports: list[Port], gates: list[Gate]):
        self.top = top
        self.ports = ports
        self.input_bits = [b for p in ports if p.direction == "input" for b in p.bits]
        self.output_bits = [b for p in ports if p.direction == "output" for b in p.bits]
        self.gates = gates
        self.driver = {}  # signal -> the gate that drives it
        self._sort_gates()

    @classmethod
    def from_yosys_json(cls, path: str, scan_cut: bool = False) -> Netlist:
        """Read the top module. Flip-flops are rejected unless scan_cut is set: then each
        plain D flip-flop ($_DFF_P_) is cut, its Q becoming a bit of a new input port
        `scan_q` and its D a bit of a new output port `scan_d`. That is the circuit an
        attacker sees who reads and writes every flop through the scan chain."""
        with open(path) as f:
            modules = json.load(f)["modules"]
        tops = [
            name for name, m in modules.items() if m.get("attributes", {}).get("top")
        ]
        top = tops[0] if tops else next(iter(modules))
        module = modules[top]

        def signal(bit):
            if isinstance(bit, int) or bit in ("0", "1"):
                return bit
            raise ValueError(f"{path}: undriven/x constant {bit!r} in netlist")

        ports = [
            Port(name, p["direction"], [signal(b) for b in p["bits"]])
            for name, p in module["ports"].items()
        ]
        if any(p.direction == "inout" for p in ports):
            raise ValueError("inout ports not supported")
        gates, scan_q, scan_d = [], [], []
        for name, cell in module["cells"].items():
            pins = cell["connections"]
            if scan_cut and cell["type"] == "$_DFF_P_":
                scan_q.append(signal(pins["Q"][0]))
                scan_d.append(signal(pins["D"][0]))
                continue
            if cell["type"] not in GATE_PINS:
                raise ValueError(
                    f"{path}: unsupported cell {name} of type {cell['type']} "
                    "(combinational gates only)"
                )
            ins = [signal(pins[pin][0]) for pin in GATE_PINS[cell["type"]]]
            gates.append(Gate(name, cell["type"], ins, signal(pins["Y"][0])))
        if scan_q:
            ports += [Port("scan_q", "input", scan_q), Port("scan_d", "output", scan_d)]
        return cls(top, ports, gates)

    def _sort_gates(self):
        """Put the gates in topological order (every gate after the gates that drive it).

        Depth-first search from each gate in file order. Raises on a combinational loop
        or on a signal that nothing drives.
        """
        for g in self.gates:
            if g.out in self.driver:
                raise ValueError(f"signal {g.out} has two drivers")
            self.driver[g.out] = g
        inputs = set(self.input_bits)
        order = []
        state = {}  # gate name -> "visiting" or "done"
        for start in self.gates:
            stack = [(start, 0)]  # (gate, index of the next input to visit)
            while stack:
                gate, i = stack.pop()
                if i == 0:
                    if state.get(gate.name) == "done":
                        continue
                    if state.get(gate.name) == "visiting":
                        raise ValueError(f"combinational loop through {gate.name}")
                    state[gate.name] = "visiting"
                if i == len(gate.ins):
                    state[gate.name] = "done"
                    order.append(gate)
                    continue
                stack.append((gate, i + 1))
                signal = gate.ins[i]
                if isinstance(signal, int) and signal not in inputs:
                    if signal not in self.driver:
                        raise ValueError(
                            f"signal {signal} (input of {gate.name}) has no driver"
                        )
                    if state.get(self.driver[signal].name) != "done":
                        stack.append((self.driver[signal], 0))
        self.gates = order

    # ---- structure ----

    @property
    def n_inputs(self) -> int:
        return len(self.input_bits)

    @property
    def n_outputs(self) -> int:
        return len(self.output_bits)

    def port(self, name: str) -> Port:
        return next(p for p in self.ports if p.name == name)

    def has_port(self, name: str) -> bool:
        return any(p.name == name for p in self.ports)

    def input_index(self) -> dict:
        """(port name, bit) -> position in input_bits."""
        names = [
            (p.name, i)
            for p in self.ports
            if p.direction == "input"
            for i in range(len(p.bits))
        ]
        return {name: k for k, name in enumerate(names)}

    def output_names(self) -> list:
        """(port name, bit) of every output bit, in output_bits order."""
        return [
            (p.name, i)
            for p in self.ports
            if p.direction == "output"
            for i in range(len(p.bits))
        ]

    def fanout(self) -> dict:
        """signal -> the gates that read it."""
        readers = {}
        for g in self.gates:
            for s in g.ins:
                readers.setdefault(s, []).append(g)
        return readers

    def depth(self) -> int:
        """Longest path from an input to an output, counting each gate as one level."""
        level = {b: 0 for b in self.input_bits}
        for g in self.gates:
            level[g.out] = 1 + max(
                level.get(s, 0) if isinstance(s, int) else 0 for s in g.ins
            )
        return max(
            (level.get(s, 0) for s in self.output_bits if isinstance(s, int)), default=0
        )

    # ---- simulation ----

    def simulate(self, input_words: np.ndarray, return_all: bool = False):
        """Input words [n_inputs, n_words] -> output words [n_outputs, n_words].

        Bit j of word w is test vector 64*w + j. With return_all, returns the value of
        every signal instead (a dict signal -> words).
        """
        input_words = np.asarray(input_words, dtype=np.uint64)
        n_words = input_words.shape[1]
        value = {
            "0": np.zeros(n_words, np.uint64),
            "1": np.full(n_words, ALL_ONES, np.uint64),
        }
        for k, b in enumerate(self.input_bits):
            value[b] = input_words[k]
        for g in self.gates:
            value[g.out] = eval_gate(g.type, [value[s] for s in g.ins])
        if return_all:
            return value
        if not self.output_bits:
            return np.zeros((0, n_words), np.uint64)
        return np.stack([value[s] for s in self.output_bits])

    def eval_ints(self, vectors: list[int]) -> list[int]:
        """Simulate input vectors given as ints (bit k = input_bits[k]); returns output ints."""
        return unpack_vectors(
            self.simulate(pack_vectors(vectors, self.n_inputs)), len(vectors)
        )


def pack_vectors(vectors: list[int], width: int) -> np.ndarray:
    """Ints (bit k = signal k) -> words [width, ceil(n/64)] for simulate()."""
    words = np.zeros((width, max(1, (len(vectors) + 63) // 64)), np.uint64)
    for j, v in enumerate(vectors):
        k = 0
        while v:
            if v & 1:
                words[k, j // 64] |= np.uint64(1) << np.uint64(j % 64)
            v >>= 1
            k += 1
    return words


def unpack_vectors(words: np.ndarray, n: int) -> list[int]:
    """Words [width, n_words] -> the first n vectors as ints."""
    out = []
    for j in range(n):
        w, shift = j // 64, np.uint64(j % 64)
        out.append(
            sum(
                int((words[k, w] >> shift) & np.uint64(1)) << k
                for k in range(words.shape[0])
            )
        )
    return out


def random_input_words(n_inputs: int, n_vectors: int, seed: int = 0) -> np.ndarray:
    """Uniformly random test vectors, packed as words [n_inputs, ceil(n_vectors/64)]."""
    rng = np.random.default_rng(seed)
    return rng.integers(
        0, 2**64, size=(n_inputs, (n_vectors + 63) // 64), dtype=np.uint64
    )


def count_ones(words: np.ndarray) -> int:
    return int(np.unpackbits(words.view(np.uint8)).sum())
