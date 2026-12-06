"""What do wrong keys do to the locked CPU?

  1. Unprogrammed chip (no key loaded): how each program fails.
  2. N_RANDOM random keys: how many programs fail, how they fail, and how many block
     output bits are wrong (on random inputs and on the traced workload).
  3. Every key that is wrong in exactly one LUT, sorted into:
       equivalent  SAT proves the block still computes the original function
       caught      at least one program fails
       silent      the block is wrong, yet every program still passes

Programs run on build/locked.simv with each key loaded as the blob of a blank-OTP chip
(+BLOB=<file>), compared cycle-exact with golden/.
Run: python -m lutlock.studies.wrong_keys   (or `make wrongkey`; settings below)
"""

from __future__ import annotations

import csv
import os
import random
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

import numpy as np

from ..circuit.cnf import equivalent
from ..circuit.netlist import Netlist, count_ones, random_input_words
from ..circuit.traces import load_vectors, trace_files
from ..locking.lock_cpu import KEY_ORDER, locked_input_words
from .cpu_runs import RESULT_CLASSES, ProgramRunner
from .deployed_lock import DeployedLock

# ---- settings ----
N_RANDOM = 1000  # random keys to try
SEED = 1
JOBS = 4  # keys run in parallel
LOCK_DIR = "build/lock"
SIMV = "build/locked.simv"
MEM_DIR = "programs/build"
GOLDEN = "golden"
TRACE_DIR = "output_trace"
TMP = "build/wrongkey_tmp"  # scratch run directories, deleted after each key
CSV = "results/wrongkey.csv"


class OutputCorruption:
    """How wrong a block's outputs are under a given key, on two sets of input vectors:
    "uniform" (2^16 random vectors) and "workload" (every traced cycle)."""

    def __init__(
        self, orig: Netlist, lk, trace_dir: str | None, n_random: int = 1 << 16
    ):
        self.orig, self.lk = orig, lk
        self.vector_sets = {
            "uniform": (random_input_words(orig.n_inputs, n_random, seed=11), n_random)
        }
        if trace_dir and trace_files(trace_dir, orig.top):
            words, n, _ = load_vectors(orig, trace_files(trace_dir, orig.top))
            self.vector_sets["workload"] = (words, n)
        self.expected = {
            name: orig.simulate(words) for name, (words, _) in self.vector_sets.items()
        }

    def measure(self, key: int) -> dict:
        """{set name: (fraction of output bits wrong, fraction of vectors with any wrong output)}."""
        result = {}
        for name, (words, n) in self.vector_sets.items():
            got = self.lk.netlist.simulate(
                locked_input_words(self.orig, self.lk, words, key)
            )
            got_by_name = dict(zip(self.lk.netlist.output_names(), got))
            valid = np.full(words.shape[1], np.uint64(2**64 - 1), np.uint64)
            if n % 64:
                valid[-1] = np.uint64((1 << (n % 64)) - 1)
            wrong_bits = 0
            any_wrong = np.zeros(words.shape[1], np.uint64)
            for out_name, expected in zip(
                self.orig.output_names(), self.expected[name]
            ):
                wrong = (expected ^ got_by_name[out_name]) & valid
                wrong_bits += count_ones(wrong)
                any_wrong |= wrong
            result[name] = (
                wrong_bits / (n * len(self.orig.output_names())),
                count_ones(any_wrong) / n,
            )
        return result


def single_lut_wrong_keys(lock: DeployedLock):
    """Yield (block, LUT index, LUT, wrong cfg, full key) for every key wrong in exactly one LUT."""
    correct_parts = lock.split(lock.key)
    for block in KEY_ORDER:
        _, lk = lock.blocks[block]
        for i, lut in enumerate(lk.luts):
            width = 1 << lut.n
            for cfg in range(1 << width):
                if cfg == lut.cfg:
                    continue
                block_key = correct_parts[block] & ~(((1 << width) - 1) << lut.lo) | (
                    cfg << lut.lo
                )
                yield block, i, lut, cfg, lock.join({**correct_parts, block: block_key})


def main():
    lock = DeployedLock(LOCK_DIR)
    runner = ProgramRunner(SIMV, MEM_DIR, GOLDEN, TMP)
    corruption = {
        b: OutputCorruption(orig, lk, TRACE_DIR)
        for b, (orig, lk) in lock.blocks.items()
    }
    rows = []

    def record(kind, key, results, extra=None):
        classes = Counter(results.values())
        rows.append(
            {
                "kind": kind,
                "key": f"{key:x}" if key is not None else "none",
                "fail": sum(v != "PASS" for v in results.values()),
                "programs": len(results),
                **{c: classes.get(c, 0) for c in RESULT_CLASSES},
                **(extra or {}),
            }
        )

    # The correct key must pass everything, or nothing below means anything.
    correct = runner.run_all(lock.key, lock.bits)
    if any(v != "PASS" for v in correct.values()):
        raise SystemExit(f"correct key does not pass: {Counter(correct.values())}")
    record("correct", lock.key, correct)
    record("unprogrammed", None, runner.run_all(None, lock.bits))

    # Random keys.
    rng = random.Random(SEED)
    keys = []
    while len(keys) < N_RANDOM:
        k = rng.getrandbits(lock.bits)
        if k != lock.key:
            keys.append(k)

    def try_random_key(key):
        measured = {}
        for block, block_key in lock.split(key).items():
            for vectors, (bits, vecs) in corruption[block].measure(block_key).items():
                measured[f"{block}_{vectors}_hd"] = round(bits, 6)
                measured[f"{block}_{vectors}_vec"] = round(vecs, 6)
        return key, runner.run_all(key, lock.bits), measured

    with ThreadPoolExecutor(JOBS) as pool:
        for i, (key, results, measured) in enumerate(pool.map(try_random_key, keys), 1):
            record("random", key, results, measured)
            if i % 100 == 0:
                print(f"random keys: {i}/{len(keys)}", flush=True)

    # Keys wrong in one LUT.
    def try_single_lut_key(case):
        block, _, _, _, full_key = case
        orig, lk = lock.blocks[block]
        block_key = lock.split(full_key)[block]
        is_equivalent = equivalent(orig, lk.netlist, lk.key_inputs(block_key))[0]
        return (
            case,
            is_equivalent,
            corruption[block].measure(block_key),
            runner.run_all(full_key, lock.bits),
        )

    with ThreadPoolExecutor(JOBS) as pool:
        for (
            (block, i, lut, cfg, full_key),
            is_equivalent,
            measured,
            results,
        ) in pool.map(try_single_lut_key, list(single_lut_wrong_keys(lock))):
            failed = sum(v != "PASS" for v in results.values())
            if is_equivalent and failed:  # an equivalent key must behave identically
                raise SystemExit(
                    f"{block} LUT {i} cfg {cfg:x}: equivalent but {failed} programs fail"
                )
            verdict = (
                "equivalent" if is_equivalent else ("caught" if failed else "silent")
            )
            record(
                "single",
                full_key,
                results,
                {
                    "block": block,
                    "lut": i,
                    "gate_was": lut.orig_type.strip("$_"),
                    "cfg_correct": f"{lut.cfg:x}",
                    "cfg": f"{cfg:x}",
                    "verdict": verdict,
                    **{f"{name}_hd": round(v[0], 6) for name, v in measured.items()},
                    **{f"{name}_vec": round(v[1], 6) for name, v in measured.items()},
                },
            )

    os.makedirs(os.path.dirname(CSV) or ".", exist_ok=True)
    with open(CSV, "w", newline="") as f:
        writer = csv.DictWriter(
            f, fieldnames=list(dict.fromkeys(k for r in rows for k in r))
        )
        writer.writeheader()
        writer.writerows(rows)
    print(summary(lock, rows))


def percent(x, n):
    return f"{100 * x / n:.1f} %" if n else "–"


def summary(lock: DeployedLock, rows: list) -> str:
    random_rows = [r for r in rows if r["kind"] == "random"]
    single_rows = [r for r in rows if r["kind"] == "single"]
    unprogrammed = next(r for r in rows if r["kind"] == "unprogrammed")
    correct = rows[0]
    meta = lock.meta
    n_equivalent = sum(r["verdict"] == "equivalent" for r in single_rows)
    n_caught = sum(r["verdict"] == "caught" for r in single_rows)
    n_silent = sum(r["verdict"] == "silent" for r in single_rows)
    lines = [
        "# Wrong-key study",
        "",
        f"Lock: `{meta['strategy']}`, {meta['key_bits']} key bits "
        f"({', '.join(f'{b} {meta['blocks'][b]['placed']} LUTs' for b in KEY_ORDER)}). "
        f"Programs: {random_rows[0]['programs'] if random_rows else '?'} (`golden/`, cycle-exact).",
        "",
        "## Headline",
        "",
        f"- **Correct key:** {correct['programs'] - correct['fail']}/{correct['programs']} programs pass.",
        f"- **Unprogrammed chip (zero key):** {unprogrammed['fail']}/{unprogrammed['programs']} fail ("
        + ", ".join(
            f"{c} {unprogrammed[c]}"
            for c in RESULT_CLASSES
            if c != "PASS" and unprogrammed[c]
        )
        + ").",
        f"- **Random keys:** {sum(r['fail'] > 0 for r in random_rows)}/{len(random_rows)} fail ≥ 1 program; "
        f"{sum(r['fail'] == r['programs'] for r in random_rows)}/{len(random_rows)} fail all of them.",
        f"- **Single-LUT-wrong keys ({len(single_rows)}):** {percent(n_caught, len(single_rows))} caught by the "
        f"regression, {percent(n_equivalent, len(single_rows))} equivalent (not failures), "
        f"**{percent(n_silent, len(single_rows))} silent** ({n_caught} / {n_equivalent} / {n_silent}).",
        "",
    ]

    if random_rows:
        total_runs = sum(r["programs"] for r in random_rows)
        lines += [
            "## Random keys",
            "",
            "Failure classes over all key × program runs:",
            "",
            "| class | runs | share |",
            "|---|---|---|",
        ]
        for c in RESULT_CLASSES:
            runs = sum(r[c] for r in random_rows)
            if runs:
                lines.append(f"| {c} | {runs} | {percent(runs, total_runs)} |")
        failed_per_key = Counter(r["fail"] for r in random_rows)
        lines += [
            "",
            "Programs failed per key: "
            + ", ".join(f"{k}: {v} keys" for k, v in sorted(failed_per_key.items())),
            "",
            "Block output corruption under random keys (mean over keys; *bits* = fraction of output "
            "bits wrong, *vectors* = fraction of input vectors with ≥ 1 wrong output):",
            "",
            "| block | uniform: bits | uniform: vectors | workload: bits | workload: vectors |",
            "|---|---|---|---|---|",
        ]

        def mean(column):
            values = [r[column] for r in random_rows if column in r]
            return f"{100 * sum(values) / len(values):.1f} %" if values else "–"

        for b in KEY_ORDER:
            lines.append(
                f"| {b} | {mean(f'{b}_uniform_hd')} | {mean(f'{b}_uniform_vec')} | "
                f"{mean(f'{b}_workload_hd')} | {mean(f'{b}_workload_vec')} |"
            )
        lines.append("")

    if single_rows:
        lines += [
            "## Single-LUT-wrong keys",
            "",
            "Each LUT, every wrong configuration, all other LUTs correct. *workload vectors* = "
            "fraction of traced cycles where the block output is wrong.",
            "",
            "| block | LUT | was | correct cfg | equivalent | caught | silent | silent cfgs: max workload vectors wrong |",
            "|---|---|---|---|---|---|---|---|",
        ]
        for b in KEY_ORDER:
            for i in sorted({r["lut"] for r in single_rows if r["block"] == b}):
                lut_rows = [r for r in single_rows if r["block"] == b and r["lut"] == i]
                verdicts = Counter(r["verdict"] for r in lut_rows)
                silent = [
                    r.get("workload_vec", 0)
                    for r in lut_rows
                    if r["verdict"] == "silent"
                ]
                lines.append(
                    f"| {b} | {i} | {lut_rows[0]['gate_was']} | {lut_rows[0]['cfg_correct']} | "
                    f"{verdicts['equivalent']} | {verdicts['caught']} | {verdicts['silent']} | "
                    f"{f'{100 * max(silent):.3f} %' if silent else '–'} |"
                )
        lines += [
            "",
            "*Silent* = functionally wrong (SAT miter SAT), yet all programs pass. These are the "
            "configurations that differ only on input patterns the workload rarely or never produces. "
            "That is exactly why LUT-Lock picks gates with skewed signal probability (rule 2), and it is the "
            "corruptibility vs SAT-resistance tension: a wrong key that rarely matters is also a key an "
            "approximate attack can settle for.",
            "",
        ]
    return "\n".join(lines)


if __name__ == "__main__":
    main()
