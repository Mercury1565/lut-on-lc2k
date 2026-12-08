"""Slide figure for the area study: how much area does each placement cost?

One group of bars per circuit, one bar per placement strategy, at the largest LUT count the
attacks tried that is at most PERCENT % of the circuit's gates. A bar is the extra cells after synthesis as % of the unlocked circuit
(results/area.csv, from `make area`); for random it is the median over seeds, and the thin
line spans the lowest to the highest seed. Under each circuit: its LUT count and that count as
% of the unlocked circuit's cells after synthesis (synthesis shrinks the ISCAS netlists a lot,
c7552 from 4,042 gates to 859 cells, so their locks are a larger share).

Run: make area-plot   (writes results/area.png)
"""

from __future__ import annotations

import csv
import statistics

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt

from .area import CSV, load
from .plot_scaling import GRID, MUTED, TEXT, luts_at

# ---- settings ----
OUT = "results/area.png"
PERCENT = 5  # one of the LUT shares used by the attacks (1, 2, 3 or 5)
GATES_FROM = ("results/scaling.csv", "results/attack.csv")  # gate counts the attacks used
GROUPS = {  # panel title: circuits, smallest first
    "LC2K processor": ["ctrl_com", "ctrl_id", "stage_com", "cpu_scan"],
    "ALU": ["alu8", "alu16", "alu32"],
    "Multiplier": ["mult4", "mult8", "mult12", "mult16"],
    "ISCAS-85": ["c7552", "c6288"],
}
STRATEGIES = {  # strategy: (label, colour)
    "random": ("random", "#f47230"),
    "lutlock": ("lutlock", "#00b894"),
    "lutlock_fill": ("lutlock_fill", "#f2a600"),
    "lutlock_wide": ("lutlock_wide", "#257de0"),
}
BAR = 0.2  # bar width, in units of one circuit


def attack_gates() -> dict:
    """circuit -> gate count of the netlist the attacks locked (the base of the LUT %)."""
    gates = {}
    for path in GATES_FROM:
        with open(path) as f:
            for r in csv.DictReader(f):
                gates.setdefault(r["circuit"], int(r["gates"]))
    return gates


def lut_count(rows: list, name: str, gates: int) -> int:
    """The largest LUT count measured for `name` that is at most PERCENT % of its gates."""
    return max(int(r["n_req"]) for r in rows
               if r["circuit"] == name and int(r["n_req"]) <= luts_at(gates, PERCENT))


def draw_panel(ax, title: str, circuits: list, rows: list, gates: dict):
    n = {name: lut_count(rows, name, gates[name]) for name in circuits}
    cells = {r["circuit"]: int(r["cells_before"]) for r in rows}
    for k, (strategy, (label, colour)) in enumerate(STRATEGIES.items()):
        offset = (k - (len(STRATEGIES) - 1) / 2) * BAR
        for x, name in enumerate(circuits):
            runs = [float(r["area_pct"]) for r in rows if r["circuit"] == name
                    and r["strategy"] == strategy
                    and int(r["n_req"]) == n[name]]
            if not runs:
                continue
            ax.bar(x + offset, statistics.median(runs), BAR * 0.9, color=colour,
                   label=label if x == 0 else None, zorder=2)
            if len(runs) > 1:
                ax.plot([x + offset] * 2, [min(runs), max(runs)], color=TEXT,
                        linewidth=1, zorder=3)
    ax.set_xticks(range(len(circuits)),
                  [f"{c}\n{n[c]} LUTs\n({100 * n[c] / cells[c]:.0f} % of cells)" for c in circuits], fontsize=9)
    ax.set_title(title, fontsize=12, color=TEXT, loc="left")
    ax.axhline(0, color=MUTED, linewidth=1, zorder=1)
    ax.grid(axis="y", color=GRID, linewidth=0.8, zorder=0)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        ax.spines[side].set_color(MUTED)
    ax.tick_params(colors=MUTED, labelcolor=TEXT)


def main():
    rows = load(CSV)
    gates = attack_gates()
    widths = [len(c) for c in GROUPS.values()]
    fig, axes = plt.subplots(1, len(GROUPS), figsize=(13.3, 5.6), sharey=True,
                             gridspec_kw={"width_ratios": widths})
    for ax, (title, circuits) in zip(axes, GROUPS.items()):
        draw_panel(ax, title, circuits, rows, gates)
    axes[0].set_ylabel("Extra area after synthesis (% of unlocked cells)", color=TEXT)
    axes[0].yaxis.set_major_formatter(lambda v, _: f"{v:.0f} %")

    handles, labels = axes[0].get_legend_handles_labels()
    handles.append(plt.Line2D([], [], color=TEXT, linewidth=1))
    labels.append("random: lowest to highest of 5 seeds")
    fig.legend(handles, labels, loc="upper left", bbox_to_anchor=(0.005, 0.89),
               ncol=len(handles), frameon=False, fontsize=11)
    fig.suptitle("Area cost of LUT-Lock by placement", x=0.01, y=0.985, ha="left",
                 fontsize=15, color=TEXT, fontweight="bold")
    fig.text(0.01, 0.9, f"Up to {PERCENT} % of gates turned into LUTs; locked and unlocked circuits "
             "synthesized with the same Yosys flow; key storage not included; source: " + CSV, ha="left", fontsize=10, color=MUTED)
    fig.tight_layout(rect=(0, 0, 1, 0.87))
    fig.savefig(OUT, dpi=200)
    print(f"wrote {OUT}")


if __name__ == "__main__":
    main()
