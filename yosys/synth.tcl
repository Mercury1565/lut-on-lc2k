# Open-source counterpart of 470synth.tcl (Yosys + yosys-slang).
# Same environment-variable interface as the DC script, run from synth/:
#   MODULE       - top module to synthesize
#   SOURCES      - space-separated SystemVerilog sources (paths relative to repo root)
#   CLOCK_PERIOD - clock period (only passed through as a define)
# Usage: cd synth && MODULE=cpu SOURCES="..." CLOCK_PERIOD=40.0 yosys -c ../yosys/synth.tcl
#
# Produces (in synth/):
#   $MODULE.vg   - flat gate-level netlist (simple gates + generic flops written as
#                  plain Verilog, so it simulates without any cell library)
#   $MODULE.json - same netlist in Yosys JSON (input for the LUT-Lock tooling)
#   $MODULE.rep  - cell statistics + longest topological path (unit-delay depth)
#
# Gate set is restricted to 1-3 input primitives so every cell is a LUT-Lock
# candidate (2-input gates -> LUT2, MUX -> LUT3).

yosys -import
plugin -i slang

set top     $::env(MODULE)
set clk     [expr {[info exists ::env(CLOCK_PERIOD)] ? $::env(CLOCK_PERIOD) : "40.0"}]
set srcs    {}
foreach f $::env(SOURCES) { lappend srcs "../$f" }

read_slang -I../verilog -I../test -DSYNTH -DCLOCK_PERIOD=$clk --top $top {*}$srcs
synth -flatten -top $top
abc -g AND,NAND,OR,NOR,XOR,XNOR,ANDNOT,ORNOT,MUX
opt_clean -purge

tee -q -o $top.rep stat
tee -q -a $top.rep ltp -noff
write_verilog -noattr $top.vg
write_json $top.json
