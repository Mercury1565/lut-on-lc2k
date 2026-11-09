#!/usr/bin/env bash
# Formal combinational equivalence: RTL block vs a gate-level netlist of it.
# Run from synth/ (like synth.sh):
#   MODULE   - top module (ctrl_id, ctrl_com, decoder)
#   SOURCES  - RTL sources (paths relative to repo root)
#   NETLIST  - netlist to compare (default: $MODULE.vg in synth/)
#   YOSYS    - yosys binary (default: yosys)
# Builds a miter (gold = RTL, gate = netlist; the outputs must agree for every input)
# and proves it with Yosys' SAT solver. Exit 0 = equivalent (proof succeeded); non-zero
# = a counterexample exists (printed in $MODULE-equiv.out).
# Used for Phase 2 (synthesis is correct). Phase 3 uses the same idea with the key
# inputs tied to the correct key.
set -euo pipefail

top="${MODULE:?MODULE not set}"
net="${NETLIST:-$top.vg}"
srcs=""
for f in ${SOURCES:?SOURCES not set}; do srcs="$srcs ../$f"; done

"${YOSYS:-yosys}" -q -l "$top-equiv.out" -p "
plugin -i slang
read_slang -I../verilog -I../test -DSYNTH --top $top $srcs
hierarchy -top $top
proc; flatten; opt_clean
rename $top gold
read_verilog $net
rename $top gate
miter -equiv -flatten -make_assert gold gate miter
hierarchy -top miter
sat -verify -prove-asserts -show-inputs -show-outputs miter
"
echo "equiv: $top RTL == $net  (SAT proof: miter UNSAT)"
