"""LUT placement: which gates to replace with LUTs.

Strategies
  lutlock  The four LUT-Lock rules (lut-lock.pdf; walkthrough §5 step 11):
    1. Few outputs: visit PO bits in ascending order of cone size (gates in their
       transitive fan-in); inside a cone prefer gates with small po_reach (number of
       PO bits the gate feeds).
    2. Rarely changing: prefer gates whose output probability p1 is far from 0.5
       (score |p1 - 0.5|; p1 from workload traces for the CPU blocks).
    3. Never next to another LUT: a gate is illegal if any gate driving one of its
       inputs, or any gate it drives, is already a LUT (>= 1 plain gate in between).
    4. Off the critical path: unit-delay timing with a LUT2 costed as 2 levels and a
       LUT3 as 3. A gate is legal only if replacing it keeps the block's depth within
       the budget (default: the original depth, i.e. no slowdown).
    Selection: round-robin over the POs (smallest cone first). Each visit takes the
    best legal, not-yet-chosen gate of that PO's cone by (po_reach, -|p1-0.5|, name).
    Stops at n LUTs or when no PO has a legal gate left.
  random   The paper's baseline: n candidate gates chosen uniformly at random, no rules.

Candidates: every gate except NOT/BUF (2-input gates -> LUT2, MUX -> LUT3).
"""
from __future__ import annotations

import random as _random
from dataclasses import dataclass

from .metrics import po_cones, po_reach
from .netlist import Netlist

LUT_COST = {2: 2, 3: 3}   # unit delays of a LUT2 / LUT3 (a plain gate is 1)


def lut_size(gtype: str) -> int:
    return 3 if gtype == "$_MUX_" else 2


def is_candidate(g) -> bool:
    return g.type not in ("$_NOT_", "$_BUF_")


@dataclass
class Placement:
    strategy: str
    chosen: list            # gate names, in selection order
    depth_before: int
    depth_after: int
    budget: int
    rule3_violations: int   # adjacent LUT pairs (0 for lutlock by construction)
    capacity: int | None = None  # for lutlock: how many could legally be placed at most


def timing(nl: Netlist, chosen: set) -> tuple[dict, dict, int]:
    """(arrival of each gate output, required time of each gate output, depth)."""
    cost = {g.name: (LUT_COST[lut_size(g.type)] if g.name in chosen else 1) for g in nl.gates}
    arr = {b: 0 for b in nl.pi_bits}
    for g in nl.gates:
        arr[g.out] = cost[g.name] + max((arr.get(s, 0) if isinstance(s, int) else 0) for s in g.ins)
    depth = max((arr.get(s, 0) for s in nl.po_bits if isinstance(s, int)), default=0)
    return arr, cost, depth


def required(nl: Netlist, cost: dict, budget: int) -> dict:
    req = {}
    for s in nl.po_bits:
        if isinstance(s, int):
            req[s] = budget
    for g in reversed(nl.gates):
        r = req.get(g.out, budget)
        for s in g.ins:
            if isinstance(s, int):
                req[s] = min(req.get(s, budget), r - cost[g.name])
    return req


TRANSPARENT = ("$_NOT_", "$_BUF_")   # absorbed into a LUT for free: not a separating gate


def lut_drivers(nl: Netlist, g) -> set:
    """Names of the non-inverter gates driving g, looking through NOT/BUF chains."""
    out, stack = set(), [s for s in g.ins if isinstance(s, int)]
    while stack:
        d = nl.driver.get(stack.pop())
        if d is None:
            continue
        if d.type in TRANSPARENT:
            stack += [s for s in d.ins if isinstance(s, int)]
        else:
            out.add(d.name)
    return out


def lut_loads(nl: Netlist, g, fanout) -> set:
    """Names of the non-inverter gates g drives, looking through NOT/BUF chains."""
    out, stack = set(), [g.out]
    while stack:
        for h in fanout.get(stack.pop(), ()):
            if h.type in TRANSPARENT:
                stack.append(h.out)
            else:
                out.add(h.name)
    return out


def adjacent_pairs(nl: Netlist, chosen: set) -> int:
    """LUT->LUT connections, counting paths through NOT/BUF only (rule 3)."""
    return sum(len(lut_drivers(nl, g) & chosen) for g in nl.gates if g.name in chosen)


def _legal(nl, g, chosen, fanout, budget, tim=None) -> bool:
    """tim: (arrival, required) for the current `chosen` (recomputed if None)."""
    if g.name in chosen or not is_candidate(g):
        return False
    # rule 3: no LUT next to a LUT; an inverter in between does not count as separation
    if lut_drivers(nl, g) & chosen or lut_loads(nl, g, fanout) & chosen:
        return False
    # rule 4: would the depth stay within budget?
    if tim is None:
        arr, cost, _ = timing(nl, chosen)
        tim = (arr, required(nl, cost, budget))
    arr, req = tim
    extra = LUT_COST[lut_size(g.type)] - 1
    return arr[g.out] + extra <= req.get(g.out, budget)


STRATEGIES = ("lutlock", "lutlock_fill", "lutlock_wide")


def pi_support(nl: Netlist) -> list[set]:
    """For each PO bit, the set of PI bits in its transitive fan-in."""
    sup = {b: frozenset([b]) for b in nl.pi_bits}
    for g in nl.gates:
        s = frozenset()
        for i in g.ins:
            if i in sup:
                s |= sup[i]
        sup[g.out] = s
    return [set(sup.get(b, ())) for b in nl.po_bits]


def place(nl: Netlist, n: int, strategy: str = "lutlock", seed: int = 0, p1: dict | None = None,
          depth_budget: int | None = None) -> Placement:
    depth0 = nl.depth()
    budget = depth0 if depth_budget is None else depth_budget
    cands = [g for g in nl.gates if is_candidate(g)]

    if strategy == "random":
        rng = _random.Random(seed)
        chosen = [g.name for g in rng.sample(cands, min(n, len(cands)))]
        cs = set(chosen)
        return Placement("random", chosen, depth0, timing(nl, cs)[2], budget, adjacent_pairs(nl, cs))

    if strategy not in STRATEGIES:
        raise ValueError(f"unknown strategy {strategy}")
    p1 = p1 or {}
    cones = po_cones(nl)
    reach = po_reach(nl, cones)
    fanout = nl.fanout()
    by_name = {g.name: g for g in nl.gates}
    live = [i for i, c in enumerate(cones) if c]
    if strategy == "lutlock_wide":
        sup = pi_support(nl)
        order = sorted(live, key=lambda i: (-len(sup[i]), len(cones[i]), i))
    else:
        order = sorted(live, key=lambda i: (len(cones[i]), i))

    def score(name):
        return (reach[name], -abs(p1.get(name, 0.5) - 0.5), name)

    chosen, cs = [], set()

    def tim():
        arr, cost, _ = timing(nl, cs)
        return arr, required(nl, cost, budget)

    t = tim()
    if strategy == "lutlock":
        # round-robin: one LUT per output cone per round (spreads LUTs over the outputs)
        progress = True
        while len(chosen) < n and progress:
            progress = False
            for i in order:
                if len(chosen) >= n:
                    break
                for name in sorted(cones[i], key=score):
                    if _legal(nl, by_name[name], cs, fanout, budget, t):
                        chosen.append(name)
                        cs.add(name)
                        t = tim()
                        progress = True
                        break
    else:
        # fill: concentrate LUTs in one output cone (PDF Fig. 5, "the logic feeding only
        # O1"), taking every legal gate there before moving on to the next output
        for i in order:
            for name in sorted(cones[i], key=score):
                if len(chosen) >= n:
                    break
                if _legal(nl, by_name[name], cs, fanout, budget, t):
                    chosen.append(name)
                    cs.add(name)
                    t = tim()
            if len(chosen) >= n:
                break
    return Placement(strategy, chosen, depth0, timing(nl, cs)[2], budget, adjacent_pairs(nl, cs))


def capacity(nl: Netlist, p1: dict | None = None, depth_budget: int | None = None) -> int:
    """Most LUTs the lutlock rules allow on this netlist (greedy)."""
    return len(place(nl, 10**9, "lutlock", p1=p1, depth_budget=depth_budget).chosen)
