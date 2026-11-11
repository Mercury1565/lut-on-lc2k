#!/usr/bin/env bash
# Generate golden/ reference outputs for programs using the design at a git ref
# (normally the `phase0` tag = unmodified baseline RTL), never the design under test.
#
# Usage: scripts/golden_from_ref.sh <git-ref> <program> [<program> ...]
#   e.g. scripts/golden_from_ref.sh phase0 illegal_op ctrl_coverage
#
# How: copy the current tooling (Makefile, scripts/, tools/, yosys/, programs/) into a
# scratch dir, but take the design (verilog/) and testbench (test/) from <git-ref>.
# Tooling comes from HEAD so the flow works on this host (macOS needs the portable
# Makefile/assembler); the hardware that produces the reference is exactly <git-ref>'s.
# Then simulate the programs with the RTL build and copy the 5 output files to golden/.
set -euo pipefail

REF="${1:?usage: golden_from_ref.sh <git-ref> <program>...}"; shift
[ $# -gt 0 ] || { echo "golden_from_ref: no programs given"; exit 2; }
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
EXTS="wb fmem cpi ppln out"

git -C "$REPO" rev-parse --verify -q "$REF^{commit}" >/dev/null || { echo "unknown ref $REF"; exit 2; }
for p in "$@"; do [ -f "$REPO/programs/$p.lc2k" ] || { echo "no programs/$p.lc2k"; exit 2; }; done

TMP="$(mktemp -d "${TMPDIR:-/tmp}/golden_ref.XXXXXX")"
trap 'rm -rf "$TMP"' EXIT

# tooling from the working tree
for d in Makefile cpu.clock scripts tools yosys programs; do cp -R "$REPO/$d" "$TMP/"; done
rm -rf "$TMP/programs/build"
# design + testbench from the reference commit
git -C "$REPO" archive "$REF" verilog test | tar -x -C "$TMP"

echo "[golden] building $REF RTL in $TMP"
make -C "$TMP" -j"$(getconf _NPROCESSORS_ONLN 2>/dev/null || echo 4)" \
    $(for p in "$@"; do echo "output/$p.out"; done) >"$TMP/golden.log" 2>&1 \
    || { tail -30 "$TMP/golden.log"; exit 1; }

mkdir -p "$REPO/golden"
for p in "$@"; do
    for e in $EXTS; do cp "$TMP/output/$p.$e" "$REPO/golden/"; done
    status="$(grep -h "System halted\|System halted\|@@@" "$TMP/output/$p.fmem" | head -1)"
    echo "[golden] $p <- $REF : $status"
done
