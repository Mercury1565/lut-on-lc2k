#!/usr/bin/env bash
# Synthesize MODULE from SOURCES into synth/<NAME>.{vg,json,rep} (run from synth/).
#   PARAMS   : parameter overrides for read_slang, e.g. "-G W=16"
#   NAME     : output basename (default: MODULE)
#   SCAN_CUT : 1 = map every flip-flop to a plain D flip-flop (enable and reset become
#              gates) and tie don't-care (x) bits to 0, so the netlist reader can cut each
#              flop into an input (Q) and an output (D): the scan view the SAT attack uses

set -euo pipefail

top="${MODULE:?MODULE not set}"
name="${NAME:-$top}"
clk="${CLOCK_PERIOD:-40.0}"
srcs=""
for f in ${SOURCES:?SOURCES not set}; do srcs="$srcs ../$f"; done
scan_cut=""
if [ "${SCAN_CUT:-0}" = 1 ]; then
    scan_cut='dfflegalize -cell $_DFF_P_ x; setundef -zero'
fi

exec "${YOSYS:-yosys}" -q -l "$name-synth.out" -p "
plugin -i slang
read_slang -I../verilog -I../test -DSYNTH -DCLOCK_PERIOD=$clk ${PARAMS:-} --top $top $srcs
synth -flatten -top $top
$scan_cut
abc -g AND,NAND,OR,NOR,XOR,XNOR,ANDNOT,ORNOT,MUX
opt_clean -purge
tee -q -o $name.rep stat
tee -q -a $name.rep ltp -noff
write_verilog -noattr $name.vg
write_json $name.json
"
