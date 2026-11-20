"""Choose which gates to replace with LUTs.

The lutlock strategies follow the four LUT-Lock rules:
  1. Few outputs: visit output bits by cone size; prefer gates that feed few outputs.
  2. Skewed signals: prefer gates whose p1 is far from 0.5.
  3. No LUT next to another LUT. Inverters and buffers don't count as a separating gate.
  4. Off the critical path: the block's depth may not grow (a LUT2 costs 2 levels, a LUT3 3).

They differ in how they walk the output bits:
  lutlock       round-robin: one LUT per output cone per round, smallest cone first
  lutlock_fill  fill each cone completely, smallest cone first
  lutlock_wide  fill each cone completely, starting with the cone that reads the most inputs
                (the strongest against the SAT attack in our experiments)
`random` picks n candidate gates uniformly and ignores the rules (the paper's baseline).
"""

from __future__ import annotations

import random
from dataclasses import dataclass

from ..circuit.netlist import Netlist
from .metrics import is_candidate, output_cones, output_reach

STRATEGIES = ("lutlock", "lutlock_fill", "lutlock_wide")  # plus "random"
LUT_DELAY = {
    "$_MUX_": 3
}  # delay of the LUT that replaces each gate type; default 2 (LUT2)


@dataclass
class Placement:
    strategy: str
    chosen: list  # names of the chosen gates, in the order they were picked
    depth_before: int
    depth_after: int
    depth_budget: int
    adjacent_luts: int  # LUT-to-LUT connections (rule 3 violations; 0 for lutlock*)


def place(
    nl: Netlist,
    n: int,
    strategy: str = "lutlock",
    seed: int = 0,
    p1: dict | None = None,
    depth_budget: int | None = None,
) -> Placement:
    """Pick up to n gates to turn into LUTs. p1 maps gate name -> probability of 1."""
    depth = nl.depth()
    budget = depth if depth_budget is None else depth_budget
    if strategy == "random":
        candidates = [g for g in nl.gates if is_candidate(g)]
        chosen = [
            g.name
            for g in random.Random(seed).sample(candidates, min(n, len(candidates)))
        ]
    elif strategy in STRATEGIES:
        chosen = _place_by_rules(nl, n, strategy, p1 or {}, budget)
    else:
        raise ValueError(f"unknown strategy {strategy}")
    chosen_set = set(chosen)
    return Placement(
        strategy,
        chosen,
        depth,
        timing(nl, chosen_set)[2],
        budget,
        adjacent_luts(nl, chosen_set),
    )


def capacity(
    nl: Netlist, p1: dict | None = None, depth_budget: int | None = None
) -> int:
    """The most LUTs the lutlock rules allow on this netlist."""
    return len(place(nl, 10**9, "lutlock", p1=p1, depth_budget=depth_budget).chosen)


def _place_by_rules(nl: Netlist, n: int, strategy: str, p1: dict, budget: int) -> list:
    cones = output_cones(nl)
    reach = output_reach(nl, cones)
    fanout = nl.fanout()
    gate_by_name = {g.name: g for g in nl.gates}

    # Order in which the output bits are visited (rule 1).
    outputs = [i for i, cone in enumerate(cones) if cone]
    if strategy == "lutlock_wide":
        n_inputs_read = [len(s) for s in input_support(nl)]
        outputs.sort(key=lambda i: (-n_inputs_read[i], len(cones[i]), i))
    else:
        outputs.sort(key=lambda i: (len(cones[i]), i))

    def preference(name):  # rules 1 and 2; the name breaks ties
        return reach[name], -abs(p1.get(name, 0.5) - 0.5), name

    chosen = []
    chosen_set = set()
    slack = _arrival_and_required(nl, chosen_set, budget)

    def try_add(name) -> bool:
        nonlocal slack
        if not _allowed(nl, gate_by_name[name], chosen_set, fanout, budget, slack):
            return False
        chosen.append(name)
        chosen_set.add(name)
        slack = _arrival_and_required(nl, chosen_set, budget)
        return True

    if strategy == "lutlock":
        added = True
        while len(chosen) < n and added:
            added = False
            for i in outputs:
                if len(chosen) >= n:
                    break
                for name in sorted(cones[i], key=preference):
                    if try_add(name):
                        added = True
                        break
    else:
        for i in outputs:
            for name in sorted(cones[i], key=preference):
                if len(chosen) >= n:
                    break
                try_add(name)
            if len(chosen) >= n:
                break
    return chosen


def _allowed(nl, gate, chosen: set, fanout: dict, budget: int, slack) -> bool:
    """May `gate` become a LUT, given the LUTs already chosen? (rules 3 and 4)"""
    if gate.name in chosen or not is_candidate(gate):
        return False
    if lut_drivers(nl, gate) & chosen or lut_loads(gate, fanout) & chosen:
        return False
    arrival, required = slack
    extra_delay = LUT_DELAY.get(gate.type, 2) - 1
    return arrival[gate.out] + extra_delay <= required.get(gate.out, budget)


# ---- timing (rule 4) ----


def timing(nl: Netlist, luts: set) -> tuple[dict, dict, int]:
    """Unit-delay timing with the given gates as LUTs.
    Returns (arrival time of each signal, delay of each gate, depth)."""
    delay = {
        g.name: LUT_DELAY.get(g.type, 2) if g.name in luts else 1 for g in nl.gates
    }
    arrival = {b: 0 for b in nl.input_bits}
    for g in nl.gates:
        arrival[g.out] = delay[g.name] + max(
            arrival.get(s, 0) if isinstance(s, int) else 0 for s in g.ins
        )
    depth = max(
        (arrival.get(s, 0) for s in nl.output_bits if isinstance(s, int)), default=0
    )
    return arrival, delay, depth


def _arrival_and_required(nl: Netlist, luts: set, budget: int) -> tuple[dict, dict]:
    """Arrival time of each signal, and the latest time it may arrive without the depth exceeding budget."""
    arrival, delay, _ = timing(nl, luts)
    required = {s: budget for s in nl.output_bits if isinstance(s, int)}
    for g in reversed(nl.gates):
        latest = required.get(g.out, budget) - delay[g.name]
        for s in g.ins:
            if isinstance(s, int):
                required[s] = min(required.get(s, budget), latest)
    return arrival, required


# ---- adjacency (rule 3) ----


def lut_drivers(nl: Netlist, gate) -> set:
    """Names of the gates that drive `gate`, looking through inverters and buffers."""
    found, todo = set(), [s for s in gate.ins if isinstance(s, int)]
    while todo:
        driver = nl.driver.get(todo.pop())
        if driver is None:
            continue
        if driver.type in ("$_NOT_", "$_BUF_"):
            todo += [s for s in driver.ins if isinstance(s, int)]
        else:
            found.add(driver.name)
    return found


def lut_loads(gate, fanout: dict) -> set:
    """Names of the gates that `gate` drives, looking through inverters and buffers."""
    found, todo = set(), [gate.out]
    while todo:
        for reader in fanout.get(todo.pop(), ()):
            if reader.type in ("$_NOT_", "$_BUF_"):
                todo.append(reader.out)
            else:
                found.add(reader.name)
    return found


def adjacent_luts(nl: Netlist, luts: set) -> int:
    """Number of LUT-to-LUT connections (through inverters and buffers too)."""
    return sum(len(lut_drivers(nl, g) & luts) for g in nl.gates if g.name in luts)


def input_support(nl: Netlist) -> list[set]:
    """For each output bit, the input bits it depends on."""
    support = {b: frozenset([b]) for b in nl.input_bits}
    for g in nl.gates:
        bits = frozenset()
        for s in g.ins:
            bits |= support.get(s, frozenset())
        support[g.out] = bits
    return [set(support.get(b, ())) for b in nl.output_bits]
