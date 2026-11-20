#!/usr/bin/env bash

set -euo pipefail

top="${MODULE:?MODULE not set}"
clk="${CLOCK_PERIOD:-40.0}"
srcs=""
for f in ${SOURCES:?SOURCES not set}; do srcs="$srcs ../$f"; done

exec "${YOSYS:-yosys}" -q -l "$top-synth.out" -p "
plugin -i slang
read_slang -I../verilog -I../test -DSYNTH -DCLOCK_PERIOD=$clk --top $top $srcs
synth -flatten -top $top
abc -g AND,NAND,OR,NOR,XOR,XNOR,ANDNOT,ORNOT,MUX
opt_clean -purge
tee -q -o $top.rep stat
tee -q -a $top.rep ltp -noff
write_verilog -noattr $top.vg
write_json $top.json
"
