"""The lock the CPU actually uses (build/lock from `make lock`), loaded back for the studies."""

from __future__ import annotations

import json
import os

from ..circuit.netlist import Netlist
from ..locking.lock_cpu import KEY_ORDER
from ..locking.locked_netlist import lock_netlist


class DeployedLock:
    """Each block's original and locked netlist, rebuilt from lock.json and checked
    against the key that was written, so the studies use exactly what `make lock` made.
    """

    def __init__(self, lock_dir: str, synth_dir: str = "synth"):
        with open(os.path.join(lock_dir, "lock.json")) as f:
            self.meta = json.load(f)
        assert self.meta["key_order"] == KEY_ORDER
        self.blocks = {}  # block -> (original netlist, locked netlist)
        self.key, self.bits = 0, 0

        for block in KEY_ORDER:
            info = self.meta["blocks"][block]
            luts = sorted(info["luts"], key=lambda lut: lut["key_lo"])
            orig = Netlist.from_yosys_json(os.path.join(synth_dir, f"{block}.json"))
            lk = lock_netlist(orig, [lut["gate"] for lut in luts])
            if f"{lk.key:x}" != info["key_hex"] or lk.key_bits != info["key_bits"]:
                raise SystemExit(
                    f"{block}: rebuilt lock does not match lock.json (re-run make lock)"
                )
            self.blocks[block] = (orig, lk)
            self.key = (self.key << lk.key_bits) | lk.key
            self.bits += lk.key_bits
        with open(os.path.join(lock_dir, "key.hex")) as f:
            if int(f.read().split()[0], 16) != self.key:
                raise SystemExit("key.hex does not match lock.json")

    def split(self, key: int) -> dict:
        """Full CPU key -> {block: block key}."""
        parts, shift = {}, self.bits
        for block in KEY_ORDER:
            n = self.blocks[block][1].key_bits
            shift -= n
            parts[block] = (key >> shift) & ((1 << n) - 1)
        return parts

    def join(self, parts: dict) -> int:
        """{block: block key} -> full CPU key."""
        key = 0
        for block in KEY_ORDER:
            key = (key << self.blocks[block][1].key_bits) | parts[block]
        return key
