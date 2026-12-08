"""Slide figure for the scaling study: does the SAT attack get harder as the locked logic grows?

One panel per series (processor, ALU width, multiplier size). x = the circuits of the series,
smallest to largest (evenly spaced, gate count under each name), y = median time to break the lock, at PERCENT % of the gates turned into LUTs.
Random placement (median over seeds) is compared with lutlock_wide. A median that hit
the time limit is drawn as a hollow marker on the limit line: a lower bound, not a time.

Run: make scaling-plot   (reads results/scaling.csv, writes results/scaling.png)
"""

from __future__ import annotations

import csv

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt

from .scaling import SERIES, median_seconds

# ---- settings ----
CSV = "results/scaling.csv"
OUT = "results/scaling.png"
PERCENT = 5  # one of scaling.PERCENT
STRATEGIES = {  # strategy: (label, colour, marker)
    "random": ("random placement", "#f47230", "s"),
    "lutlock_wide": ("lutlock_wide", "#257de0", "o"),
}
PANEL_TITLES = {
    "processor": "LC2K processor",
    "alu": "ALU",
    "multiplier": "Multiplier",
}
TEXT, MUTED, GRID = "#191919", "#666666", "#e5e5e5"


def luts_at(gates: int, percent: int) -> int:
    """The LUT count the study used for `percent` of `gates` (same rule as scaling.lut_counts)."""
    return max(1, round(gates * percent / 100))


def series_points(rows: list, circuits: list, strategy: str):
    """[(circuit, gates, median seconds)] for one strategy; inf = median run timed out."""
    points = []
    for circuit in circuits:
        runs = [r for r in rows if r["circuit"] == circuit and r["strategy"] == strategy]
        gates = int(runs[0]["gates"])
        runs = [r for r in runs if int(r["n_req"]) == luts_at(gates, PERCENT)]
        points.append((circuit, gates, median_seconds(runs)))
    return points


def draw_panel(ax, rows: list, series: str, circuits: list, limit: float):
    ax.axhline(limit, color=MUTED, linewidth=1, linestyle="--", zorder=1)
    for strategy, (label, colour, marker) in STRATEGIES.items():
        points = series_points(rows, circuits, strategy)
        times = [min(t, limit) for _, _, t in points]
        ax.plot(range(len(points)), times, color=colour, linewidth=2, zorder=2)
        for x, (_, _, t) in enumerate(points):
            unbroken = t == float("inf")
            ax.plot(x, min(t, limit), marker=marker, markersize=9, zorder=3,
                    color=colour, markerfacecolor="white" if unbroken else colour,
                    markeredgewidth=2, label=label if x == 0 else None)
    ax.set_xticks(range(len(points)), [f"{c}\n{g:,} gates" for c, g, _ in points], fontsize=10)
    ax.set_xlim(-0.4, len(points) - 0.6)
    ax.set_title(PANEL_TITLES[series], fontsize=12, color=TEXT, loc="left")
    ax.grid(axis="y", color=GRID, linewidth=0.8)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        ax.spines[side].set_color(MUTED)
    ax.tick_params(colors=MUTED, labelcolor=TEXT)


def main():
    with open(CSV) as f:
        rows = list(csv.DictReader(f))
    limit = float(rows[0]["timeout_s"])

    fig, axes = plt.subplots(1, len(SERIES), figsize=(13.3, 5.6), sharey=True)
    for ax, (series, circuits) in zip(axes, SERIES.items()):
        draw_panel(ax, rows, series, circuits, limit)

    axes[0].set_yscale("log")
    axes[0].set_ylim(1e-3, limit * 4)
    axes[0].set_ylabel("Median time to break the lock (s, log scale)", color=TEXT)
    axes[0].annotate("1 h limit", (axes[0].get_xlim()[0], limit), xytext=(4, 4),
                     textcoords="offset points", color=MUTED, fontsize=9)

    handles, labels = axes[0].get_legend_handles_labels()
    handles.append(plt.Line2D([], [], marker="o", linestyle="", markersize=9,
                              markerfacecolor="white", markeredgecolor=MUTED, markeredgewidth=2))
    labels.append("not broken within 1 h")
    fig.legend(handles, labels, loc="upper left", bbox_to_anchor=(0.005, 0.89), ncol=3,
               frameon=False, fontsize=11)
    fig.suptitle("Placement makes the SAT attack harder only on large, structured logic",
                 x=0.01, y=0.985, ha="left", fontsize=15, color=TEXT, fontweight="bold")
    fig.text(0.01, 0.9, f"Oracle-guided SAT attack, {PERCENT} % of gates turned into LUTs",
             ha="left", fontsize=10, color=MUTED)
    fig.tight_layout(rect=(0, 0, 1, 0.87))
    fig.savefig(OUT, dpi=200)
    print(f"wrote {OUT}")


if __name__ == "__main__":
    main()
