"""Read and write ISCAS .bench files, the format SAT-attack tools use.

Key inputs are named keyinput0, keyinput1, ... and map to the netlist port `key`.
"""

from __future__ import annotations

import re

from .netlist import LUT_SIZE, Gate, Netlist, Port

BENCH_GATE = {
    "$_AND_": "AND",
    "$_NAND_": "NAND",
    "$_OR_": "OR",
    "$_NOR_": "NOR",
    "$_XOR_": "XOR",
    "$_XNOR_": "XNOR",
    "$_NOT_": "NOT",
    "$_BUF_": "BUFF",
}


def write_bench(nl: Netlist, comment: str) -> str:
    """The netlist as .bench text. Inputs are named <port>_<bit>, outputs <port>_<bit>_o.

    Gates .bench has no word for (ANDNOT, ORNOT, MUX, LUTs) are built from AND/OR/NOT.
    A LUT becomes a sum of minterms: OR over i of (minterm i of the data inputs AND cfg[i]).
    """
    name = {}
    header = [f"# {comment}"]
    for p in nl.ports:
        if p.direction == "input":
            for i, b in enumerate(p.bits):
                name[b] = f"keyinput{i}" if p.name == "key" else f"{p.name}_{i}"
                header.append(f"INPUT({name[b]})")
    outputs = [
        (f"{p.name}_{i}_o", b)
        for p in nl.ports
        if p.direction == "output"
        for i, b in enumerate(p.bits)
    ]
    header += [f"OUTPUT({o})" for o, _ in outputs]

    body = []
    n_temps = 0

    def temp():
        nonlocal n_temps
        n_temps += 1
        return f"t{n_temps - 1}"

    def ref(signal):
        if isinstance(signal, int):
            return name[signal]
        # A constant: build c0 = a AND NOT a from the first input, and c1 = NOT c0.
        if "c0" not in name:
            first = name[nl.input_bits[0]]
            body.extend(
                [f"cna = NOT({first})", f"c0 = AND({first}, cna)", "c1 = NOT(c0)"]
            )
            name["c0"], name["c1"] = "c0", "c1"
        return name["c" + signal]

    for g in nl.gates:
        y = f"n{g.out}"
        if g.type in LUT_SIZE:
            n = LUT_SIZE[g.type]
            data = [ref(s) for s in g.ins[:n]]
            cfg = [ref(s) for s in g.ins[n:]]
            inverted = []
            for d in data:
                t = temp()
                body.append(f"{t} = NOT({d})")
                inverted.append(t)
            terms = []
            for index in range(1 << n):
                literals = [
                    data[k] if (index >> k) & 1 else inverted[k] for k in range(n)
                ]
                t = temp()
                body.append(f"{t} = AND({', '.join(literals + [cfg[index]])})")
                terms.append(t)
            body.append(f"{y} = OR({', '.join(terms)})")
        elif g.type in BENCH_GATE:
            body.append(
                f"{y} = {BENCH_GATE[g.type]}({', '.join(ref(s) for s in g.ins)})"
            )
        elif g.type in ("$_ANDNOT_", "$_ORNOT_"):
            a, b = ref(g.ins[0]), ref(g.ins[1])
            not_b = temp()
            body.append(f"{not_b} = NOT({b})")
            body.append(
                f"{y} = {'AND' if g.type == '$_ANDNOT_' else 'OR'}({a}, {not_b})"
            )
        elif g.type == "$_MUX_":
            a, b, s = (ref(x) for x in g.ins)
            not_s, low, high = temp(), temp(), temp()
            body += [
                f"{not_s} = NOT({s})",
                f"{low} = AND({a}, {not_s})",
                f"{high} = AND({b}, {s})",
                f"{y} = OR({low}, {high})",
            ]
        else:
            raise ValueError(f"no .bench form for {g.type}")
        name[g.out] = y
    for o, b in outputs:
        body.append(f"{o} = BUFF({ref(b)})")
    return "\n".join(header + [""] + body) + "\n"


def read_bench(path: str, top: str = "bench") -> Netlist:
    with open(path) as f:
        return parse_bench(f.read(), top)


def parse_bench(text: str, top: str = "bench") -> Netlist:
    """Parse .bench text. Gates with more than 2 inputs become chains of 2-input gates."""
    ids = {}
    next_id = 2

    def signal_id(signal_name):
        nonlocal next_id
        if signal_name not in ids:
            ids[signal_name] = next_id
            next_id += 1
        return ids[signal_name]

    inputs, outputs, definitions = [], [], []
    for line in text.splitlines():
        line = line.split("#")[0].strip()
        if not line:
            continue
        if m := re.match(r"INPUT\((.+)\)$", line):
            inputs.append(m.group(1).strip())
        elif m := re.match(r"OUTPUT\((.+)\)$", line):
            outputs.append(m.group(1).strip())
        elif m := re.match(r"(\S+)\s*=\s*(\w+)\((.*)\)$", line):
            args = [x.strip() for x in m.group(3).split(",")]
            definitions.append((m.group(1), m.group(2).upper(), args))
        else:
            raise ValueError(f"bad bench line {line!r}")
    for input_name in inputs:
        signal_id(input_name)

    two_input = {"AND": "$_AND_", "OR": "$_OR_", "XOR": "$_XOR_"}
    gates = []
    for y, op, args in definitions:
        ins = [signal_id(x) for x in args]
        if op in ("NOT", "BUFF", "BUF"):
            gates.append(
                Gate(
                    f"g{len(gates)}",
                    "$_NOT_" if op == "NOT" else "$_BUF_",
                    ins,
                    signal_id(y),
                )
            )
            continue
        base = {"NAND": "AND", "NOR": "OR", "XNOR": "XOR"}.get(op, op)
        if base not in two_input:
            raise ValueError(f"unsupported bench gate {op}")
        if len(ins) == 1:  # 1-input AND/OR is a buffer, NAND/NOR an inverter
            gates.append(
                Gate(
                    f"g{len(gates)}",
                    "$_BUF_" if base == op else "$_NOT_",
                    ins,
                    signal_id(y),
                )
            )
            continue
        # Chain of 2-input gates; only the last one inverts (NAND/NOR/XNOR).
        acc = ins[0]
        for k, b in enumerate(ins[1:]):
            last = k == len(ins) - 2
            out = signal_id(y) if last else next_id
            if not last:
                next_id += 1
            gates.append(
                Gate(
                    f"g{len(gates)}",
                    f"$_{op}_" if last else two_input[base],
                    [acc, b],
                    out,
                )
            )
            acc = out

    key_inputs = sorted(
        (x for x in inputs if x.startswith("keyinput")), key=lambda x: int(x[8:])
    )
    ports = [Port(x, "input", [ids[x]]) for x in inputs if not x.startswith("keyinput")]
    if key_inputs:
        ports.append(Port("key", "input", [ids[x] for x in key_inputs]))
    ports += [Port(x, "output", [ids[x]]) for x in outputs]
    return Netlist(top, ports, gates)
