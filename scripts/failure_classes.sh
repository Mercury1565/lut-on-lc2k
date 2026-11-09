#!/usr/bin/env bash
# Summarise how each program run in <output_dir> ended (used for locked / wrong-key runs).
# Usage: scripts/failure_classes.sh <output_dir> [golden_dir]
# Classes:
#   PASS            outputs byte-identical to golden (.wb .fmem .cpi .ppln .out)
#   halt-wrong      halted normally but some output differs from golden
#   illegal         stopped on ILLEGAL_INST
#   mem-fault       stopped on MEM_ACCESS_FAULT
#   timeout         hit the testbench's 200000-cycle limit
#   aborted         the simulator stopped on an assertion (an illegal hardware state,
#                   e.g. both slots writing one register); always a failure
set -uo pipefail
OUT="${1:?usage: failure_classes.sh <output_dir> [golden_dir]}"
GOLD="${2:-golden}"
declare -a classes=()
for g in "$GOLD"/*.fmem; do
    p="$(basename "$g" .fmem)"
    c=""
    if grep -q "SIMULATION ABORTED" "$OUT/$p.log" 2>/dev/null; then c="aborted"
    else
        ok=1
        for e in wb fmem cpi ppln out; do cmp -s "$GOLD/$p.$e" "$OUT/$p.$e" || ok=0; done
        if [ $ok = 1 ]; then c="PASS"
        else
            last="$(grep -h "@@@ System halted" "$OUT/$p.fmem" 2>/dev/null | head -1)"
            case "$last" in
                *"after"*)           c="halt-wrong" ;;
                *"illegal"*)         c="illegal" ;;
                *"memory error"*)    c="mem-fault" ;;
                *"timeout"*)         c="timeout" ;;
                *)                   c="no-output" ;;
            esac
        fi
    fi
    classes+=("$c")
done
printf '%s\n' "${classes[@]}" | sort | uniq -c | awk '{printf "  %-11s %3d\n", $2, $1}'
