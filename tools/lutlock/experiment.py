"""Phase 4 experiment grid: SAT-attack time, LUT-Lock vs random placement.

Runs `python -m lutlock.attack` as one subprocess per job (so a job can be killed at
the timeout and its peak memory is its own), in parallel, appending one CSV row per job.
Re-running with the same --csv skips jobs already recorded (resumable).

  python -m lutlock.experiment run --csv results/attack.csv --timeout 600 --jobs 10 \\
      --circuits c432 c880 c6288 c7552 ctrl_id ctrl_com decoder --luts 8 16 32 64 \\
      --random-seeds 5
  python -m lutlock.experiment summary --csv results/attack.csv --md results/attack_summary.md

LUT-Lock placement is deterministic (no seed), so it runs once per (circuit, LUTs);
random placement runs --random-seeds times. The SAT solver is deterministic too.
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import statistics
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor

FIELDS = ["circuit", "gates", "pis", "pos", "strategy", "n_req", "n_placed", "key_bits", "seed",
          "status", "dips", "time_s", "timeout_s", "mem_mb", "key_equivalent", "key_bit_equal",
          "key_hamming", "depth_before", "depth_after", "adj_pairs", "p1_source", "vars", "clauses"]


def run_job(circuit, strategy, n, seed, timeout, root):
    cmd = [sys.executable, "-m", "lutlock.attack", "--circuit", circuit, "--strategy", strategy,
           "--n", str(n), "--seed", str(seed), "--root", root]
    env = dict(os.environ, PYTHONPATH=os.path.join(root, "tools"))
    t0 = time.time()
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, env=env, cwd=root)
        out, err, timed_out = p.stdout, p.stderr, False
    except subprocess.TimeoutExpired as e:
        out = e.stdout.decode() if isinstance(e.stdout, bytes) else (e.stdout or "")
        err = e.stderr.decode() if isinstance(e.stderr, bytes) else (e.stderr or "")
        timed_out = True
    row = {"circuit": circuit, "strategy": strategy, "n_req": n, "seed": seed, "timeout_s": timeout}
    meta = None
    dips, last_t = 0, None
    for line in err.splitlines():
        if line.startswith("{"):
            try:
                meta = json.loads(line)
            except json.JSONDecodeError:
                pass
        elif line.startswith("dip "):
            _, d, t = line.split()
            dips, last_t = int(d), float(t)
    if meta:
        row.update({k: meta[k] for k in FIELDS if k in meta})
    if timed_out:
        row.update(status="timeout", dips=dips, time_s=round(time.time() - t0, 1))
        return row
    try:
        res = json.loads(out.strip().splitlines()[-1])
        row.update({k: res[k] for k in FIELDS if k in res})
    except (IndexError, json.JSONDecodeError):
        row.update(status="error", dips=dips, time_s=round(time.time() - t0, 1))
        sys.stderr.write(f"[error] {circuit} {strategy} {n} {seed}:\n{err[-2000:]}\n")
    return row


def cmd_run(a):
    root = os.path.abspath(a.root)
    done = set()
    if os.path.exists(a.csv):
        with open(a.csv) as f:
            for r in csv.DictReader(f):
                done.add((r["circuit"], r["strategy"], int(r["n_req"]), int(r["seed"])))
    jobs = []
    for c in a.circuits:
        for n in a.luts:
            for st in a.strategies:
                seeds = range(1, 2) if st.startswith("lutlock") else range(1, a.random_seeds + 1)
                for s in seeds:
                    if (c, st, n, s) not in done:
                        jobs.append((c, st, n, s))
    # biggest first so the long ones start early
    jobs.sort(key=lambda j: (-j[2], j[0]))
    print(f"{len(jobs)} jobs ({len(done)} already in {a.csv}), {a.jobs} parallel, timeout {a.timeout}s",
          flush=True)
    os.makedirs(os.path.dirname(os.path.abspath(a.csv)), exist_ok=True)
    new = not os.path.exists(a.csv)
    lock = threading.Lock()
    f = open(a.csv, "a", newline="")
    w = csv.DictWriter(f, fieldnames=FIELDS, extrasaction="ignore")
    if new:
        w.writeheader()
        f.flush()

    def go(j):
        r = run_job(*j, a.timeout, root)
        with lock:
            w.writerow(r)
            f.flush()
            print(f"{r['circuit']:9} {r['strategy']:12} n={r['n_req']:<3} seed={r['seed']} "
                  f"placed={r.get('n_placed', '?')} {r['status']:8} dips={r.get('dips')} "
                  f"t={r.get('time_s')}s equiv={r.get('key_equivalent', '')}", flush=True)

    with ThreadPoolExecutor(a.jobs) as ex:
        list(ex.map(go, jobs))
    f.close()


def _fmt_t(rows, timeout):
    """Median time; '>T' if the median job timed out; plus #timeouts."""
    ts = sorted(float(r["time_s"]) if r["status"] == "solved" else float("inf") for r in rows)
    med = statistics.median(ts) if ts else None
    to = sum(r["status"] == "timeout" for r in rows)
    s = f">{int(float(timeout))}" if med == float("inf") else f"{med:.2f}"
    if len(rows) > 1:
        s += f" ({to}/{len(rows)} TO)" if to else ""
    elif to:
        s += " (TO)"
    return s


def cmd_summary(a):
    with open(a.csv) as f:
        rows = [r for r in csv.DictReader(f)]
    bad = [r for r in rows if r["status"] == "solved" and r["key_equivalent"] != "True"]
    errs = [r for r in rows if r["status"] == "error"]
    circuits = list(dict.fromkeys(r["circuit"] for r in rows))
    strategies = list(dict.fromkeys(r["strategy"] for r in rows))
    L = ["# SAT attack: LUT-Lock vs random placement", "",
         f"Source: `{a.csv}` ({len(rows)} attacks). Generated by `python -m lutlock.experiment summary`.",
         "Time = median wall-clock seconds to a key that is **proven functionally equivalent** "
         "(independent SAT miter); random placement = median over seeds; `>T` = the median run hit the "
         "timeout T. DIPs = median distinguishing inputs. Solver: CaDiCaL 1.5.3 (PySAT), one core per attack.", ""]
    for c in circuits:
        cr = [r for r in rows if r["circuit"] == c]
        g = cr[0].get("gates", "?")
        L += [f"## {c} ({g} gates, {cr[0].get('pis', '?')} PIs, {cr[0].get('pos', '?')} POs; p1: {cr[0].get('p1_source', '')})", "",
              "| LUTs requested | " + " | ".join(f"{s}: placed / key bits / DIPs / time s" for s in strategies) + " |",
              "|---|" + "---|" * len(strategies)]
        for n in sorted({int(r["n_req"]) for r in cr}):
            cells = []
            for s in strategies:
                rs = [r for r in cr if r["strategy"] == s and int(r["n_req"]) == n]
                if not rs:
                    cells.append("–")
                    continue
                placed = "/".join(sorted({r.get("n_placed", "?") for r in rs}))
                kb = "/".join(sorted({r.get("key_bits", "?") for r in rs}, key=lambda x: (len(x), x)))
                dips = statistics.median(int(r["dips"] or 0) for r in rs)
                cells.append(f"{placed} / {kb} / {dips:g} / {_fmt_t(rs, rs[0]['timeout_s'])}")
            L.append(f"| {n} | " + " | ".join(cells) + " |")
        L.append("")
    L += ["## Checks", "",
          f"- Solved attacks whose key is NOT equivalent: **{len(bad)}** (must be 0).",
          f"- Errors: {len(errs)}.",
          f"- Recovered key bit-equal to the lock's key: "
          f"{sum(r['key_bit_equal'] == 'True' for r in rows)} of {sum(r['status'] == 'solved' for r in rows)} solved "
          "(the rest are different but equivalent keys).", ""]
    with open(a.md, "w") as f:
        f.write("\n".join(L))
    print("\n".join(L))


# ---------------------------------------------------------------- plot (dependency-free SVG)
# Categorical slots (fixed entity -> color, never by rank), light / dark surface variants.
_SERIES = [("lutlock_wide", "#2a78d6", "#3987e5", "circle"),
           ("random", "#eb6834", "#d95926", "square"),
           ("lutlock", "#1baf7a", "#199e70", "triangle"),
           ("lutlock_fill", "#eda100", "#c98500", "diamond")]


def _marker(shape, x, y, r, cls, hollow):
    fill = "var(--surface)" if hollow else "currentColor"
    a = f'class="{cls}" fill="{fill}" stroke="currentColor" stroke-width="2"'
    if shape == "circle":
        return f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{r}" {a}/>'
    if shape == "square":
        return f'<rect x="{x - r:.1f}" y="{y - r:.1f}" width="{2 * r}" height="{2 * r}" rx="1" {a}/>'
    if shape == "triangle":
        return f'<path d="M{x:.1f},{y - r - 1:.1f} L{x + r + 1:.1f},{y + r:.1f} L{x - r - 1:.1f},{y + r:.1f} Z" {a}/>'
    return f'<path d="M{x:.1f},{y - r - 1:.1f} L{x + r + 1:.1f},{y:.1f} L{x:.1f},{y + r + 1:.1f} L{x - r - 1:.1f},{y:.1f} Z" {a}/>'


def cmd_plot(a):
    """Small multiples: one panel per circuit, attack time (log) vs LUTs, one line per
    strategy (random = median of seeds). Timeouts: hollow marker on the dashed cap line."""
    import math
    from html import escape
    with open(a.csv) as f:
        rows = [r for r in csv.DictReader(f) if r["status"] in ("solved", "timeout")]
    circuits = list(dict.fromkeys(r["circuit"] for r in rows))
    cap = max(float(r["timeout_s"]) for r in rows)
    lo_t = 0.01
    lmin, lmax = math.log10(lo_t), math.log10(cap)
    cols = min(3, len(circuits))
    nrow = math.ceil(len(circuits) / cols)
    PW, PH, ML, MR, MT, MB = 300, 230, 56, 84, 34, 40
    W, H = cols * PW + 20, nrow * PH + 76
    css = []
    for i, (s, cl, cd, _) in enumerate(_SERIES):
        css.append(f".s{i}{{color:{cl}}}")
    dark = "".join(f".s{i}{{color:{cd}}}" for i, (s, cl, cd, _) in enumerate(_SERIES))
    tok_l = "--surface:#fcfcfb;--ink:#0b0b0b;--ink2:#52514e;--muted:#898781;--grid:#e1e0d9"
    tok_d = "--surface:#1a1a19;--ink:#f0efec;--ink2:#c3c2b7;--muted:#898781;--grid:#2c2c2a"
    o = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" width="{W}" height="{H}" '
         f'font-family="system-ui,-apple-system,Segoe UI,sans-serif" font-size="11">',
         f"<style>svg{{{tok_l}}}{''.join(css)}"
         f"@media (prefers-color-scheme:dark){{svg{{{tok_d}}}{dark}}}"
         ".t{fill:var(--ink)}.t2{fill:var(--ink2)}.m{fill:var(--muted)}"
         ".g{stroke:var(--grid);stroke-width:1}.ax{stroke:var(--muted);stroke-width:1}</style>",
         f'<rect width="{W}" height="{H}" fill="var(--surface)"/>',
         f'<text x="12" y="22" class="t" font-size="15" font-weight="600">SAT-attack time to a proven-equivalent key</text>',
         f'<text x="12" y="40" class="t2">Median wall-clock s, log scale (random: median of seeds). '
         f'Hollow marker on the dashed line = not broken within the {int(cap)} s cap. Source: {escape(a.csv)}</text>']
    # legend (always present for >= 2 series)
    present = [i for i, (s, *_r) in enumerate(_SERIES) if any(r["strategy"] == s for r in rows)]
    lx = 12
    for i in present:
        s, _, _, shp = _SERIES[i]
        o.append(f'<g class="s{i}">{_marker(shp, lx + 5, 56, 4, "", False)}</g>'
                 f'<text x="{lx + 14}" y="60" class="t2">{s}</text>')
        lx += 30 + 7 * len(s)
    for ci, c in enumerate(circuits):
        cr = [r for r in rows if r["circuit"] == c]
        ox, oy = 10 + (ci % cols) * PW, 70 + (ci // cols) * PH
        x0, x1, y0, y1 = ox + ML, ox + PW - MR, oy + MT, oy + PH - MB
        ns = sorted({int(r["n_req"]) for r in cr})
        nmin, nmax = (ns[0] - 1, ns[-1] + 1) if len(ns) == 1 else (ns[0], ns[-1])
        X = lambda n: x0 + (n - nmin) / (nmax - nmin) * (x1 - x0)
        Y = lambda t: y1 - (math.log10(min(max(t, lo_t), cap)) - lmin) / (lmax - lmin) * (y1 - y0)
        g = cr[0].get("gates", "?")
        o.append(f'<text x="{x0}" y="{oy + 18}" class="t" font-weight="600">{escape(c)}'
                 f'<tspan class="t2" font-weight="400"> · {g} gates</tspan></text>')
        for e in range(math.ceil(lmin), math.floor(lmax) + 1):
            yy = Y(10 ** e)
            lab = {-2: "10 ms", -1: "0.1 s", 0: "1 s"}.get(e, f"{10 ** e:g} s")
            o.append(f'<line x1="{x0}" x2="{x1}" y1="{yy:.1f}" y2="{yy:.1f}" class="g"/>'
                     f'<text x="{x0 - 6}" y="{yy + 4:.1f}" text-anchor="end" class="m">{lab}</text>')
        o.append(f'<line x1="{x0}" x2="{x1}" y1="{Y(cap):.1f}" y2="{Y(cap):.1f}" class="ax" stroke-dasharray="4 3"/>'
                 f'<text x="{x0 + 4}" y="{Y(cap) - 5:.1f}" class="m">{cap / 3600:g} h cap</text>'
                 f'<line x1="{x0}" x2="{x1}" y1="{y1}" y2="{y1}" class="ax"/>')
        for n in ns:
            o.append(f'<text x="{X(n):.1f}" y="{y1 + 15}" text-anchor="middle" class="m">{n}</text>')
        o.append(f'<text x="{(x0 + x1) / 2:.1f}" y="{y1 + 31}" text-anchor="middle" class="m">LUTs</text>')
        ends = []
        for i in reversed(present):   # slot 1 drawn last = on top
            s, _, _, shp = _SERIES[i]
            pts = []
            for n in ns:
                rs = [r for r in cr if r["strategy"] == s and int(r["n_req"]) == n]
                if rs:
                    ts = [float(r["time_s"]) if r["status"] == "solved" else math.inf for r in rs]
                    m = statistics.median(ts)
                    pts.append((n, cap if m == math.inf else m, m == math.inf, len(rs)))
            if not pts:
                continue
            d = " ".join(f"{'M' if k == 0 else 'L'}{X(n):.1f},{Y(t):.1f}" for k, (n, t, _, _) in enumerate(pts))
            o.append(f'<g class="s{i}"><path d="{d}" fill="none" stroke="currentColor" stroke-width="2" '
                     'stroke-linejoin="round"/>')
            for n, t, to, k in pts:
                tip = f"{c} · {s} · {n} LUTs: " + (f"> {int(cap)} s (timeout)" if to else f"{t:.3g} s") \
                    + (f" (median of {k})" if k > 1 else "")
                o.append(f"<g><title>{escape(tip)}</title>{_marker(shp, X(n), Y(t), 4, '', to)}</g>")
            o.append("</g>")
            ends.append([Y(pts[-1][1]), i, s])
        ends.sort()   # direct labels at the right end, nudged apart to avoid collisions
        for k in range(1, len(ends)):
            ends[k][0] = max(ends[k][0], ends[k - 1][0] + 12)
        for yy, i, s in ends:
            o.append(f'<text x="{x1 + 8}" y="{yy + 4:.1f}" class="t2">{s}</text>')
    o.append("</svg>")
    with open(a.svg, "w") as f:
        f.write("\n".join(o))
    print(f"wrote {a.svg}")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--csv", required=True)
    r.add_argument("--circuits", nargs="+", required=True)
    r.add_argument("--luts", nargs="+", type=int, required=True)
    r.add_argument("--strategies", nargs="+", default=["lutlock", "random"])
    r.add_argument("--random-seeds", type=int, default=5)
    r.add_argument("--timeout", type=float, default=600)
    r.add_argument("--jobs", type=int, default=max(1, (os.cpu_count() or 2) - 2))
    r.add_argument("--root", default=".")
    s = sub.add_parser("summary")
    s.add_argument("--csv", required=True)
    s.add_argument("--md", required=True)
    pp = sub.add_parser("plot")
    pp.add_argument("--csv", required=True)
    pp.add_argument("--svg", required=True)
    a = ap.parse_args(argv)
    return {"run": cmd_run, "summary": cmd_summary, "plot": cmd_plot}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
