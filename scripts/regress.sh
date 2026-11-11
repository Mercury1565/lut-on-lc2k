#!/usr/bin/env bash
# Compare every program's simulation outputs against golden/.
# Usage: scripts/regress.sh <output_dir> [golden_dir]
# Compares .wb .fmem .cpi .ppln .out (cycle-exact). Exit status 1 on any mismatch.
set -uo pipefail

OUT="${1:?usage: regress.sh <output_dir> [golden_dir]}"
GOLD="${2:-golden}"
EXTS="wb fmem cpi ppln out"

[ -d "$GOLD" ] || { echo "regress: no $GOLD/ directory (run 'make golden' on the baseline first)"; exit 2; }

pass=0; fail=0; failed=()
for g in "$GOLD"/*.fmem; do
    prog="$(basename "$g" .fmem)"
    bad=""
    for e in $EXTS; do
        if [ ! -f "$OUT/$prog.$e" ]; then bad="$bad $e(missing)"
        elif ! cmp -s "$GOLD/$prog.$e" "$OUT/$prog.$e"; then bad="$bad $e"; fi
    done
    if [ -z "$bad" ]; then pass=$((pass+1)); else fail=$((fail+1)); failed+=("$prog:$bad"); fi
done

# ${a[@]+...}: an empty array is "unbound" under set -u in bash 3.2 (macOS)
for f in ${failed[@]+"${failed[@]}"}; do printf "  FAIL %s\n" "$f"; done
echo "regress [$OUT vs $GOLD]: $pass passed, $fail failed"
[ "$fail" -eq 0 ]
