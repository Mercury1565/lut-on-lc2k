#!/usr/bin/env bash
# Formal combinational equivalence: RTL block vs a gate-level netlist of it.
# Run from synth/ (like synth.sh):
#   MODULE   - top module (ctrl_id, ctrl_com, decoder)
#   SOURCES  - RTL sources (paths relative to repo root)
#   NETLIST  - netlist file(s) to compare, space-separated (default: $MODULE.vg in
#              synth/). The file(s) must define module $MODULE (e.g. a wrapper around a
#              locked netlist plus verilog/lut.sv).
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
design -stash golddesign
read_verilog -sv $net
hierarchy -top $top
proc; flatten; opt_clean
rename $top gate
design -copy-from golddesign -as gold gold
miter -equiv -flatten -make_assert gold gate miter
hierarchy -top miter
sat -verify -prove-asserts -show-inputs -show-outputs miter
"
echo "equiv: $top RTL == $net  (SAT proof: miter UNSAT)"
