#!/usr/bin/env bash
# Open-source counterpart of 470synth.tcl (Yosys + yosys-slang).
# Same environment-variable interface as the DC script, run from synth/:
#   MODULE       - top module to synthesize
#   SOURCES      - space-separated SystemVerilog sources (paths relative to repo root)
#   CLOCK_PERIOD - clock period (only passed through as a define)
#   YOSYS        - yosys binary (default: yosys)
# Usage: cd synth && MODULE=cpu SOURCES="..." CLOCK_PERIOD=40.0 ../yosys/synth.sh
#
# Produces (in synth/):
#   $MODULE.vg   - flat gate-level netlist (simple gates + generic flops written as
#                  plain Verilog, so it simulates without any cell library)
#   $MODULE.json - same netlist in Yosys JSON (input for the LUT-Lock tooling)
#   $MODULE.rep  - cell statistics + longest topological path (unit-delay depth)
#   $MODULE-synth.out - Yosys log
#
# Gate set is restricted to 1-3 input primitives so every cell is a LUT-Lock
# candidate (2-input gates -> LUT2, MUX -> LUT3).
#
# This replaces the earlier yosys/synth.tcl: the macOS OSS CAD Suite build of Yosys
# has no Tcl, so the commands are passed with -p, which works on every build.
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
