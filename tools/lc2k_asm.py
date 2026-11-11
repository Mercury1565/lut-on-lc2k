#!/usr/bin/env python3
"""Portable LC2K assembler for the VeriSimple2K encoding.

A Python port of the course's `programs/assembler-lc2k.exe`, which is a Linux x86-64
ELF and does not run on macOS. The encoding was taken from the binary's disassembly.

  word = opcode[31:28] | regA[27:24] | regB[23:20] | field[19:0]
  R-type  add(0) nor(1) nand(9) : field = destReg (atoi, no mask)
  I-type  lw(2) sw(3) beq(4) addi(8) : field = offset & 0xFFFFF
          numeric offset -> strtol(base 0), must be in [-0x80000, 0xFFFFF]
          label offset   -> label address (beq: label - pc - 1)
  jalr(5) : regA, regB only.   halt(6), noop(7) : opcode only
  .fill   : strtol(base 0) truncated to 32 bits, or a label's address
Output: one "%08x" word per line, the format $readmemh in test/cpu_test.sv expects.

Accepted only because it reproduces golden/ byte-for-byte on every program
(see docs/PROGRESS.md). Usage: lc2k_asm.py <in.lc2k> <out.mem>
"""
import re
import sys

OPCODES = {"add": 0x0, "nor": 0x1, "lw": 0x2, "sw": 0x3, "beq": 0x4,
           "jalr": 0x5, "halt": 0x6, "noop": 0x7, "addi": 0x8, "nand": 0x9}
RTYPE = {"add", "nor", "nand"}
ITYPE = {"lw", "sw", "beq", "addi"}

_DEC = re.compile(r"^[+-]?\d+$")   # sscanf("%d%c") == 1
_HEX = re.compile(r"^0x[0-9a-fA-F]+$")  # sscanf("0x%x%c") == 1


class AsmError(Exception):
    pass


def is_number(tok):
    return bool(_DEC.match(tok) or _HEX.match(tok))


def strtol0(tok):
    """C strtol(tok, NULL, 0): handles 0x.., leading-0 octal, and decimal."""
    s = tok.strip()
    neg = s.startswith("-")
    if s[:1] in "+-":
        s = s[1:]
    if s.lower().startswith("0x"):
        v = int(s[2:], 16)
    elif len(s) > 1 and s.startswith("0"):
        v = int(s, 8)
    else:
        v = int(s, 10)
    return -v if neg else v


def atoi(tok):
    m = re.match(r"^\s*([+-]?\d+)", tok)
    return int(m.group(1)) if m else 0


def parse(lines):
    """Return [(label, opcode, args[3])] for each code line (370-style fields)."""
    out = []
    for n, raw in enumerate(lines, 1):
        line = raw.rstrip("\n")
        if len(line) > 1000:
            raise AsmError("error: line too long")
        toks = line.split()
        if not toks:
            out.append(None)  # blank: only allowed at the end of the file
            continue
        label = ""
        if not line[0].isspace():
            label, toks = toks[0], toks[1:]
        opcode = toks[0] if toks else ""
        args = (toks[1:4] + ["", "", ""])[:3]
        out.append((n, label, opcode, args))
    while out and out[-1] is None:
        out.pop()
    for addr, e in enumerate(out):
        if e is None:
            raise AsmError(f"Invalid Assembly: Empty line at address {addr}")
    return out


def check_label(label, n):
    if len(label) > 6:
        raise AsmError(f'Invalid Assembly: Label "{label}" on line {n} is too long (>6 characters)')
    if not label[0].isalpha():
        raise AsmError(f'Invalid Assembly: Label "{label}" on line {n} doesn\'t start with a letter')
    if not label.isalnum():
        raise AsmError(f'Invalid Assembly: Label "{label}" on line {n} has character other than letters and numbers')


def check_reg(tok, n):
    if not is_number(tok):
        raise AsmError(f"Invalid Assembly: Character in register argument on line {n}")
    r = atoi(tok)
    if r < 0 or r > 15:
        raise AsmError(f"Invalid Assembly: Register out of range on line {n}")
    return r


def assemble(text):
    prog = parse(text.splitlines(keepends=True))
    labels = {}
    for addr, (n, label, _, _) in enumerate(prog):
        if label:
            check_label(label, n)
            if label in labels:
                raise AsmError(f'Invalid Assembly: duplicate label "{label}" on line {n}')
            labels[label] = addr

    def lookup(sym, n):
        if sym not in labels:
            raise AsmError(f'Invalid Assembly: Undefined label "{sym}" referenced on line {n}')
        return labels[sym]

    words = []
    for pc, (n, _, op, args) in enumerate(prog):
        if op == ".fill":
            if not args[0]:
                raise AsmError(f"Invalid Assembly: Not enough arguments on line {n}")
            v = strtol0(args[0]) if is_number(args[0]) else lookup(args[0], n)
            words.append(v & 0xFFFFFFFF)
            continue
        if op not in OPCODES:
            raise AsmError(f'Invalid Assembly: unrecognized opcode "{op}" on line {n}')
        w = OPCODES[op] << 28
        if op in RTYPE or op in ITYPE or op == "jalr":
            need = 2 if op == "jalr" else 3
            if any(not a for a in args[:need]):
                raise AsmError(f"Invalid Assembly: Not enough arguments on line {n}")
            w |= check_reg(args[0], n) << 24 | check_reg(args[1], n) << 20
        if op in RTYPE:
            w |= check_reg(args[2], n)
        elif op in ITYPE:
            f = args[2]
            if is_number(f):
                if len(f) > 7:
                    raise AsmError(f"Invalid Assembly: Offset {f} on line {n} is out of range")
                off = strtol0(f)
            else:
                off = lookup(f, n)
                if op == "beq":
                    off = off - pc - 1
            if off < -0x80000 or off > 0xFFFFF:
                raise AsmError(f"Invalid Assembly: Offset {f} on line {n} is out of range")
            w |= off & 0xFFFFF
        words.append(w & 0xFFFFFFFF)
    return words


def main(argv):
    if len(argv) != 3:
        print(f"error: usage: {argv[0]} <assembly-code-file> <machine-code-file>")
        return 1
    try:
        with open(argv[1]) as f:
            words = assemble(f.read())
    except AsmError as e:
        print(e)
        return 1
    with open(argv[2], "w") as f:
        f.writelines(f"{w:08x}\n" for w in words)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
