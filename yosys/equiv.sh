#!/usr/bin/env bash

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
