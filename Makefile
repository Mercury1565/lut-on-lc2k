###########################
# -- Table of Contents -- #
###########################
# Reference table of all make targets.
#
# The same targets work with two toolchains, selected automatically:
#   SIM   = vcs     | verilator   (simulator;      vcs if found on PATH)
#   SYNTH = dc      | yosys       (synthesis;      dc_shell-t if found on PATH)
#   WAVE  = verdi   | gtkwave     (waveform view;  verdi if found on PATH)
# Override on the command line, e.g. 'make SIM=verilator walkthrough.out'.
# If you switch SIM, run 'make burn' first (build/simv is simulator-specific).
# 'make tools' shows what was detected.

# ---- Compilation ---- #
# make synth/cpu.vg		<- synthesizes the CPU module from SOURCES to use in syn.simv
# make synth/*_stage.vg	<- synthesizes a stage of the CPU
# make simv				<- compiles simv from the TESTBENCH, HEADERS, and SOURCES
# make hsyn.simv		<- compiles hsyn.simv from TESTBENCH, HEADERS, verilog/cpu.sv, and SYNTH_STAGES
# make syn.simv			<- compiles syn.simv from TESTBENCH, HEADERS, and synth/cpu.vg
# make assemble_all		<- compiles/assembles all test programs
# make lint				<- verilator -Wall lint of the RTL

# ---- Program Execution ---- #
# make <program>.out		<- run a program on simv; outputs in output/<program>.{out,fmem,cpi,wb,ppln,vcd}
# make <program>.hsyn		<- run a program on hsyn.simv (outputs in output_hsyn/)
# make <program>.gate		<- run a program on gate.simv: RTL cpu + gate-level ctrl_id/ctrl_com (output_gate/)
# make <program>.syn		<- run a program on syn.simv (outputs in output_syn/)
# make simulate_all			<- run make <program>.out for all programs.
# make simulate_all.hsyn	<- run make <program>.hsyn for all programs.
# make simulate_all.syn		<- run make <program>.syn for all programs.

# ---- Regression ---- #
# make golden				<- record reference outputs in golden/ (refuses to overwrite; FORCE=1 to override)
# make regress				<- simulate_all, then compare output/ cycle-exactly against golden/
# make regress.hsyn			<- same for hsyn.simv
# make regress.syn			<- same for syn.simv

# make						<- runs the default target, set explicitly below as 'make walkthrough.out'
.DEFAULT_GOAL = walkthrough.out
# ^ this overrides using the first listed target as the default

# ---- Waveforms ---- #
# make <my_program>.verdi		<- verdi via simv (falls back to gtkwave on the program's VCD)
# make <my_program>.hsyn.verdi	<- same via hsyn.simv
# make <my_program>.syn.verdi	<- same via syn.simv
# make <my_program>.wave		<- open output/<my_program>.vcd in $(WAVE)

# ---- Cleanup ---- #
# make clean		<- remove per-run output files
# make burn			<- remove compiled executable files
# make nuke			<- remove all files created from make rules including synthesized modules

# ---- Environment ---- #
# make tools		<- print the detected toolchain and versions

######################################################
# ---- Toolchain Detection ---- #
######################################################

SHELL := /bin/bash
# pipefail: return values through pipes match the last non-zero value (useful when piping to tee)
.SHELLFLAGS := -o pipefail -c

# Clock period in ns, read portably: $(file <) needs GNU Make >= 4.2, and macOS ships 3.81.
# (Make 3.81 also ignores .SHELLFLAGS, so pipefail is only active with newer makes.)
CLOCK_PERIOD := $(shell cat cpu.clock)

# Open-source tools (scripts/install_oss_tools.sh). Put on PATH automatically if present,
# so 'source env.sh' is optional. A stale VERILATOR_ROOT breaks the bundled Verilator.
OSS_CAD_SUITE ?= $(HOME)/tools/oss-cad-suite
ifneq ($(wildcard $(OSS_CAD_SUITE)/bin),)
export PATH := $(OSS_CAD_SUITE)/bin:$(PATH)
unexport VERILATOR_ROOT
endif

have = $(shell command -v $(1) 2>/dev/null)

SIM   ?= $(if $(call have,vcs),vcs,verilator)
SYNTH ?= $(if $(call have,dc_shell-t),dc,yosys)
WAVE  ?= $(if $(call have,verdi),verdi,gtkwave)

ifeq ($(SIM)-$(SYNTH),verilator-dc)
$(error SYNTH=dc netlists need the lec25dscc25 cell library, which Verilator cannot simulate; use SIM=vcs or SYNTH=yosys)
endif

######################################################
# ---- Compilation Commands and Other Variables ---- #
######################################################

# ---- VCS ---- #
# remove certain warnings that generate MB of text but can be safely ignored
VCS_BAD_WARNINGS = +warn=noDEBUG_DEP +warn=noLCA_FEATURES_ENABLED
VCS_SYN_BAD_WARN = +warn=noTFIPC +warn=noENUMASSIGN

# the Verilog Compiler command and arguments
VCS = vcs -sverilog -xprop=tmerge +vc -Mupdate -line -full64 -kdb -lca -nc \
      -debug_access+all+reverse $(VCS_BAD_WARNINGS) +incdir+verilog/
# a SYNTH define is added when compiling for synthesis that can be used in testbenches

# a reference library of standard structural cells that we link against when synthesizing (DC only)
LIB = /usr/caen/misc/class/eecs470/lib/verilog/lec25dscc25.v

# ---- Verilator ---- #
# --binary builds a standalone executable; --timing is needed for the testbench's # delays.
# --trace lets the testbench's $dumpvars write output/<program>.vcd (set TRACE=0 to skip).
TRACE ?= 1
VERILATOR_WARN = -Wno-fatal -Wno-lint -Wno-style
VERILATOR = verilator --binary --timing -j 0 --timescale 1ns/100ps \
            $(if $(filter 1,$(TRACE)),--trace,) $(VERILATOR_WARN) \
            +incdir+verilog +incdir+test --top-module testbench \
            -CFLAGS "-I$(CURDIR)/test -w"

ifeq ($(SIM),vcs)
SIM_RUN_FLAGS = -suppress=ASLR_DETECTED_INFO
else
SIM_RUN_FLAGS =
endif

# ---- Yosys ---- #
YOSYS = yosys

#####################################
# ---- Sources ---- #
#####################################

HEADERS = $(wildcard verilog/*.svh) $(wildcard test/*.svh)

TESTBENCH = test/cpu_test.sv test/pipeline_print.c test/mem.sv
# Verilator compiles DPI code as C++: pipeline_print_dpi.cpp wraps pipeline_print.c in extern "C"
VTESTBENCH = test/cpu_test.sv test/mem.sv test/pipeline_print_dpi.cpp

CPU = verilog/cpu.sv
CPU_SYN = synth/cpu.vg

# Using the wildcard in case you want to add your own sv files.
SOURCES = $(wildcard verilog/*.sv)
STAGES = $(wildcard verilog/stage_*.sv)
COMMON = $(filter-out verilog/cpu.sv $(STAGES), $(SOURCES))
SYNTH_FILES = $(CPU_SYN)
SYNTH_STAGES = $(STAGES:verilog/%.sv=synth/%.vg)

# Gate-level drop-in (LUT-Lock Phase 2): the RTL cpu with only the control blocks
# replaced by their synthesized netlists. decoder.sv is flattened into ctrl_id.
# This proves the synthesis step itself is correct before Phase 3 locks these netlists.
GATE_BLOCKS = ctrl_id ctrl_com
GATE_RTL    = $(GATE_BLOCKS:%=verilog/%.sv) verilog/decoder.sv
GATE_FILES  = $(filter-out $(GATE_RTL), $(SOURCES)) $(GATE_BLOCKS:%=synth/%.vg)

# Locked build (LUT-Lock Phase 3): like the gate build, but ctrl_id/ctrl_com are the
# LOCKED netlists written by `make lock` (LUTs + key register), compiled with -DLOCKED so
# sys_defs.svh picks up build/lock/key_layout.svh. Run with the key: +KEY=<file>.
LOCK_DIR      = build/lock
LOCK_ID_N    ?= 8
LOCK_COM_N   ?= 4
LOCK_STRATEGY ?= lutlock_wide
LOCK_SEED    ?= 1
LOCKED_FILES  = $(filter-out $(GATE_RTL), $(SOURCES)) \
                $(GATE_BLOCKS:%=$(LOCK_DIR)/%_locked.v) $(GATE_BLOCKS:%=$(LOCK_DIR)/%.v)
# key used by the locked runs: default = the correct key; KEY=none = unprogrammed chip
KEY ?= $(LOCK_DIR)/key.hex
KEY_FLAG = $(if $(filter none,$(KEY)),,+KEY=$(abspath $(KEY)))

# DC netlists need the structural cell library; Yosys netlists are plain Verilog
SYN_LIB = $(if $(filter dc,$(SYNTH)),$(LIB),)

####################################
# ---- Synthesis ---- #
####################################

ifeq ($(SYNTH),dc)

$(CPU_SYN): $(SOURCES) $(HEADERS) 470synth.tcl cpu.clock | synth
	@$(call PRINT_COLOR, 3, synthesizing the cpu module with DC. This might take a while...)
	export CLOCK_PERIOD="$(CLOCK_PERIOD)" && \
	cd synth && \
	MODULE=cpu SOURCES="$(SOURCES)" \
	dc_shell-t -f ../470synth.tcl | tee cpu-synth.out
	@$(call PRINT_COLOR, 2, finished synthesizing $@ at $(CLOCK_PERIOD)ns. Slack results below:)
	@grep "slack" synth/cpu.rep

# a make pattern rule to generate the .vg synthesis files
# pattern rules use the % as a wildcard to match multiple possible targets
synth/%.vg: verilog/%.sv $(COMMON) $(HEADERS) 470synth.tcl cpu.clock | synth
	@$(call PRINT_COLOR, 3, synthesizing the $* module with DC. This might take a while...)
	export CLOCK_PERIOD="$(CLOCK_PERIOD)" && \
	cd synth && \
	MODULE=$* SOURCES="$< $(filter-out $<,$(COMMON))" \
	dc_shell-t -f ../470synth.tcl | tee $*-synth.out
	@$(call PRINT_COLOR, 2, finished synthesizing $@)

else # SYNTH=yosys

$(CPU_SYN): $(SOURCES) $(HEADERS) yosys/synth.sh cpu.clock | synth
	@$(call PRINT_COLOR, 3, synthesizing the cpu module with Yosys)
	cd synth && CLOCK_PERIOD="$(CLOCK_PERIOD)" MODULE=cpu SOURCES="$(SOURCES)" \
	YOSYS=$(YOSYS) ../yosys/synth.sh
	@$(call PRINT_COLOR, 2, finished synthesizing $@. Summary below:)
	@grep -E "cells$$|Longest topological path" synth/cpu.rep

synth/%.vg: verilog/%.sv $(COMMON) $(HEADERS) yosys/synth.sh cpu.clock | synth
	@$(call PRINT_COLOR, 3, synthesizing the $* module with Yosys)
	cd synth && CLOCK_PERIOD="$(CLOCK_PERIOD)" MODULE=$* SOURCES="$< $(filter-out $<,$(COMMON))" \
	YOSYS=$(YOSYS) ../yosys/synth.sh
	@$(call PRINT_COLOR, 2, finished synthesizing $@)

endif

.SECONDARY:

####################################
# ---- Executable Compilation ---- #
####################################

# NOTE: the executables are not the only things you need to compile
# you must also create a programs/build/*.mem file for each program you run
# which will be loaded into test/mem.sv by the testbench on startup
# This is done automatically with 'make <my_program>.out'

ifeq ($(SIM),vcs)

# the normal simulation executable will run your testbench on the original modules
build/simv: cpu.clock $(TESTBENCH) $(SOURCES) $(HEADERS) | build
	@$(call PRINT_COLOR, 3, compiling the simulation executable $@ with VCS)
	$(VCS) +lint=TFIPC-L $(filter-out $< $(HEADERS), $^) +define+CLOCK_PERIOD="$(CLOCK_PERIOD)" -o $@
	-rm -r csrc vc_hdrs.h
	@$(call PRINT_COLOR, 2, finished compiling $@)

# the half synthesis executable runs your testbench on the original cpu with synthesized stage modules
build/hsyn.simv: cpu.clock $(TESTBENCH) $(CPU) $(SYNTH_STAGES) $(HEADERS) | build
	@$(call PRINT_COLOR, 3, compiling the half synthesis executable $@ with VCS)
	$(VCS) $(VCS_SYN_BAD_WARN) $(filter-out $< $(HEADERS), $^) $(SYN_LIB) +define+CLOCK_PERIOD="$(CLOCK_PERIOD)" -o $@
	-rm -r csrc vc_hdrs.h
	@$(call PRINT_COLOR, 2, finished compiling $@)

# the gate executable runs the RTL cpu with gate-level ctrl_id/ctrl_com (LUT-Lock Phase 2)
build/gate.simv: cpu.clock $(TESTBENCH) $(GATE_FILES) $(HEADERS) | build
	@$(call PRINT_COLOR, 3, compiling the gate-level control executable $@ with VCS)
	$(VCS) $(VCS_SYN_BAD_WARN) $(filter-out $< $(HEADERS), $^) $(SYN_LIB) +define+CLOCK_PERIOD="$(CLOCK_PERIOD)" -o $@
	-rm -r csrc vc_hdrs.h
	@$(call PRINT_COLOR, 2, finished compiling $@)

# the synthesis executable runs your testbench on the synthesized versions of your cpu module
build/syn.simv: cpu.clock $(TESTBENCH) $(SYNTH_FILES) $(HEADERS) | build
	@$(call PRINT_COLOR, 3, compiling the synthesis executable $@ with VCS)
	$(VCS) $(VCS_SYN_BAD_WARN) $(filter-out $< $(HEADERS), $^) $(SYN_LIB) +define+CLOCK_PERIOD="$(CLOCK_PERIOD)" -o $@
	-rm -r csrc vc_hdrs.h
	@$(call PRINT_COLOR, 2, finished compiling $@)

else # SIM=verilator

build/simv: cpu.clock $(VTESTBENCH) test/pipeline_print.c $(SOURCES) $(HEADERS) | build
	@$(call PRINT_COLOR, 3, compiling the simulation executable $@ with Verilator)
	$(VERILATOR) -DCLOCK_PERIOD=$(CLOCK_PERIOD) --Mdir build/obj_simv -o ../simv \
	    $(VTESTBENCH) $(SOURCES) > build/simv.log 2>&1 || { cat build/simv.log; exit 1; }
	@$(call PRINT_COLOR, 2, finished compiling $@, log in build/simv.log)

build/hsyn.simv: cpu.clock $(VTESTBENCH) test/pipeline_print.c $(CPU) $(SYNTH_STAGES) $(HEADERS) | build
	@$(call PRINT_COLOR, 3, compiling the half synthesis executable $@ with Verilator)
	$(VERILATOR) -DCLOCK_PERIOD=$(CLOCK_PERIOD) --Mdir build/obj_hsyn -o ../hsyn.simv \
	    $(VTESTBENCH) $(CPU) $(SYNTH_STAGES) > build/hsyn.simv.log 2>&1 || { cat build/hsyn.simv.log; exit 1; }
	@$(call PRINT_COLOR, 2, finished compiling $@, log in build/hsyn.simv.log)

build/gate.simv: cpu.clock $(VTESTBENCH) test/pipeline_print.c $(GATE_FILES) $(HEADERS) | build
	@$(call PRINT_COLOR, 3, compiling the gate-level control executable $@ with Verilator)
	$(VERILATOR) -DCLOCK_PERIOD=$(CLOCK_PERIOD) --Mdir build/obj_gate -o ../gate.simv \
	    $(VTESTBENCH) $(GATE_FILES) > build/gate.simv.log 2>&1 || { cat build/gate.simv.log; exit 1; }
	@$(call PRINT_COLOR, 2, finished compiling $@, log in build/gate.simv.log)

# RTL build that also writes per-cycle input vectors of ctrl_id/ctrl_com (LUT-Lock rule 2)
build/trace.simv: cpu.clock $(VTESTBENCH) test/pipeline_print.c $(SOURCES) $(HEADERS) | build
	@$(call PRINT_COLOR, 3, compiling the control-trace executable $@ with Verilator)
	$(VERILATOR) -DCLOCK_PERIOD=$(CLOCK_PERIOD) -DCTRL_TRACE --Mdir build/obj_trace -o ../trace.simv \
	    $(VTESTBENCH) $(SOURCES) > build/trace.simv.log 2>&1 || { cat build/trace.simv.log; exit 1; }
	@$(call PRINT_COLOR, 2, finished compiling $@, log in build/trace.simv.log)

build/locked.simv: cpu.clock $(VTESTBENCH) test/pipeline_print.c $(LOCK_DIR)/key.hex $(LOCKED_FILES) $(HEADERS) | build
	@$(call PRINT_COLOR, 3, compiling the LOCKED executable $@ with Verilator)
	$(VERILATOR) -DCLOCK_PERIOD=$(CLOCK_PERIOD) -DLOCKED +incdir+$(LOCK_DIR) --Mdir build/obj_locked -o ../locked.simv \
	    $(VTESTBENCH) $(LOCKED_FILES) > build/locked.simv.log 2>&1 || { cat build/locked.simv.log; exit 1; }
	@$(call PRINT_COLOR, 2, finished compiling $@, log in build/locked.simv.log)

# Phase 5 Trojan study: RTL / locked CPU with trojan/trojan.sv spliced in (T1, T1B, T2)
build/trojan_%.simv: cpu.clock $(VTESTBENCH) test/pipeline_print.c $(SOURCES) trojan/trojan.sv $(HEADERS) | build
	$(VERILATOR) -DCLOCK_PERIOD=$(CLOCK_PERIOD) -DTROJAN -DTROJAN_$* --Mdir build/obj_trojan_$* -o ../trojan_$*.simv \
	    $(VTESTBENCH) $(SOURCES) trojan/trojan.sv > build/trojan_$*.simv.log 2>&1 || { cat build/trojan_$*.simv.log; exit 1; }
build/trojan_locked_%.simv: cpu.clock $(VTESTBENCH) test/pipeline_print.c $(LOCK_DIR)/key.hex $(LOCKED_FILES) trojan/trojan.sv $(HEADERS) | build
	$(VERILATOR) -DCLOCK_PERIOD=$(CLOCK_PERIOD) -DLOCKED +incdir+$(LOCK_DIR) -DTROJAN -DTROJAN_$* --Mdir build/obj_trojan_locked_$* \
	    -o ../trojan_locked_$*.simv $(VTESTBENCH) $(LOCKED_FILES) trojan/trojan.sv > build/trojan_locked_$*.simv.log 2>&1 \
	    || { cat build/trojan_locked_$*.simv.log; exit 1; }

build/syn.simv: cpu.clock $(VTESTBENCH) test/pipeline_print.c $(SYNTH_FILES) $(HEADERS) | build
	@$(call PRINT_COLOR, 3, compiling the synthesis executable $@ with Verilator)
	$(VERILATOR) -DCLOCK_PERIOD=$(CLOCK_PERIOD) --Mdir build/obj_syn -o ../syn.simv \
	    $(VTESTBENCH) $(SYNTH_FILES) > build/syn.simv.log 2>&1 || { cat build/syn.simv.log; exit 1; }
	@$(call PRINT_COLOR, 2, finished compiling $@, log in build/syn.simv.log)

endif

%.vg:	synth/%.vg ;
simv:	build/simv ;
%.simv: build/%.simv ;
.PHONY: %.vg simv %.simv

# full -Wall lint of the RTL (the simulation build hides lint/style warnings)
lint:
	PATH="$(PATH)" verilator --lint-only -Wall --timescale 1ns/100ps +incdir+verilog +incdir+test \
	    -DCLOCK_PERIOD=$(CLOCK_PERIOD) --top-module cpu $(SOURCES)
.PHONY: lint

########################################
# ---- LUT-Lock Phase 1 checks ---- #
########################################

# Opcode containment: only decoder.sv may interpret LC2K opcodes. Everything else
# uses CTRL bits, so the lock targets (decoder/ctrl_id/ctrl_com) hold all control.
CTRL_OPCODE_RE = LC2K_(ADD|NOR|LW|SW|BEQ|JALR|HALT|NOOP|ADDI|NAND)\b
check-ctrl:
	@hits="$$(grep -nE '$(CTRL_OPCODE_RE)' $(filter-out verilog/decoder.sv,$(SOURCES)) || true)"; \
	if [ -n "$$hits" ]; then echo "$$hits"; echo "check-ctrl: FAIL (opcode compare outside decoder.sv)"; exit 1; \
	else echo "check-ctrl: PASS (opcodes interpreted only in verilog/decoder.sv)"; fi

# Exhaustive decoder truth-table check against the baseline per-opcode lists
build/decoder_tb: test/decoder_tb.sv verilog/decoder.sv $(HEADERS) | build
	verilator --binary -Wno-fatal -Wno-lint -Wno-style --timescale 1ns/100ps \
	    +incdir+verilog +incdir+test --top-module decoder_tb --Mdir build/obj_decoder_tb \
	    -o ../decoder_tb test/decoder_tb.sv verilog/decoder.sv > build/decoder_tb.log 2>&1 \
	    || { cat build/decoder_tb.log; exit 1; }
test-decoder: build/decoder_tb
	@build/decoder_tb > build/decoder_tb.out; grep "@@@" build/decoder_tb.out
	@grep -q "decoder_tb PASSED" build/decoder_tb.out
.PHONY: check-ctrl test-decoder

########################################
# ---- LUT-Lock Phase 2 checks ---- #
########################################

# Formal proof (Yosys SAT on a miter) that each synthesized control block equals its RTL
EQUIV_BLOCKS = decoder $(GATE_BLOCKS)
equiv-gate: $(EQUIV_BLOCKS:%=synth/%.vg)
	@for m in $(EQUIV_BLOCKS); do \
	    (cd synth && MODULE=$$m SOURCES="verilog/$$m.sv verilog/decoder.sv" YOSYS=$(YOSYS) ../yosys/equiv.sh) \
	        || { echo "equiv-gate: FAIL for $$m (see synth/$$m-equiv.out)"; exit 1; }; \
	done

# Python tooling (tools/lutlock): netlist metrics and tests
PY = $(if $(wildcard .venv/bin/python),.venv/bin/python,python3)
block-metrics: $(EQUIV_BLOCKS:%=synth/%.vg) | results
	PATH="$(PATH)" PYTHONPATH=tools $(PY) -m lutlock.metrics $(EQUIV_BLOCKS:%=synth/%.json) \
	    --md results/block_metrics.md --csv results/block_metrics.csv
pytest: $(EQUIV_BLOCKS:%=synth/%.vg)
	PATH="$(PATH)" PYTHONPATH=tools $(PY) -m pytest -q tools/lutlock/tests
.PHONY: equiv-gate block-metrics pytest

########################################
# ---- LUT-Lock Phase 3: locking ---- #
########################################

# Lock ctrl_id/ctrl_com: placement from workload traces, then locked netlists, key.hex,
# key_layout.svh, .bench and lock.json in build/lock/. The tool verifies (sim + SAT)
# locked(correct key) == original before writing anything.
# Parameters: LOCK_ID_N, LOCK_COM_N, LOCK_STRATEGY (lutlock_wide = default, chosen by the Phase 4
# SAT-attack grid; also lutlock|lutlock_fill|random), LOCK_SEED.
# To re-lock with other parameters: make relock LOCK_ID_N=.. (overwrites build/lock files)
LUTLOCK_PY = $(wildcard tools/lutlock/*.py)
$(LOCK_DIR)/key.hex: $(GATE_BLOCKS:%=synth/%.vg) verilog/lut.sv $(PROGRAMS:programs/%=output_trace/%.out) $(LUTLOCK_PY) | build
	PATH="$(PATH)" PYTHONPATH=tools $(PY) -m lutlock.lock --out $(LOCK_DIR) --traces output_trace \
	    --strategy $(LOCK_STRATEGY) --seed $(LOCK_SEED) \
	    --block ctrl_id=$(LOCK_ID_N) --block ctrl_com=$(LOCK_COM_N) --report results/lock_report.md
lock: $(LOCK_DIR)/key.hex
$(GATE_BLOCKS:%=$(LOCK_DIR)/%_locked.v) $(GATE_BLOCKS:%=$(LOCK_DIR)/%.v): $(LOCK_DIR)/key.hex ;
relock:
	rm -f build/lock/key.hex
	$(MAKE) lock

# Formal (Yosys): RTL block == locked netlist with the correct key tied on
equiv-locked: $(LOCK_DIR)/key.hex
	@for m in $(GATE_BLOCKS); do \
	    (cd synth && MODULE=$$m SOURCES="verilog/$$m.sv verilog/decoder.sv" YOSYS=$(YOSYS) \
	        NETLIST="$(abspath $(LOCK_DIR))/$${m}_locked.v $(abspath $(LOCK_DIR))/$${m}_ck.v $(abspath verilog/lut.sv)" \
	        ../yosys/equiv.sh) || { echo "equiv-locked: FAIL for $$m"; exit 1; }; \
	done
.PHONY: lock relock equiv-locked

# ---- LUT-Lock Phase 4: SAT-attack grid ---- #
# Oracle-guided SAT attack (tools/lutlock/attack.py) on ISCAS-85 and the CPU control blocks,
# LUT-Lock placement vs random. Resumable: re-running skips rows already in ATTACK_CSV.
# The ISCAS LUT counts are the PDF's 1/2/3/5 % of gates. HEAVY: keep ATTACK_JOBS at 2-4 on a
# laptop, <= cores-2 on a desktop. The PDF comparison uses ATTACK_TIMEOUT=10800 (overnight).
ATTACK_CSV        ?= results/attack.csv
ATTACK_TIMEOUT    ?= 600
ATTACK_JOBS       ?= 4
ATTACK_SEEDS      ?= 5
ATTACK_STRATEGIES ?= lutlock lutlock_fill lutlock_wide random
ATTACK_GRID = c6288:24,48,72,120 c7552:35,70,105,175 decoder:2,4,8 ctrl_com:4,8,12 ctrl_id:8,16,30
ATTACK_RUN  = PATH="$(PATH)" PYTHONPATH=tools $(PY) -m lutlock.experiment
attack: $(EQUIV_BLOCKS:%=synth/%.vg) $(PROGRAMS:programs/%=output_trace/%.out) | results
	@for g in $(ATTACK_GRID); do \
	    c=$${g%%:*}; n=$$(echo $${g#*:} | tr , ' '); \
	    $(ATTACK_RUN) run --csv $(ATTACK_CSV) --timeout $(ATTACK_TIMEOUT) --jobs $(ATTACK_JOBS) \
	        --circuits $$c --luts $$n --strategies $(ATTACK_STRATEGIES) --random-seeds $(ATTACK_SEEDS) \
	        || exit 1; \
	done
	$(MAKE) attack-summary
attack-summary:
	$(ATTACK_RUN) summary --csv $(ATTACK_CSV) --md $(ATTACK_CSV:.csv=_summary.md)
	$(ATTACK_RUN) plot --csv $(ATTACK_CSV) --svg $(ATTACK_CSV:.csv=_times.svg)
.PHONY: attack attack-summary

# ---- LUT-Lock Phase 5: wrong-key study (walkthrough §6.3-6.4) ---- #
# Unprogrammed chip, WRONGKEY_N random keys (all 36 programs + block output Hamming distance)
# and every single-LUT-wrong key (equivalent / caught / silent). ~10 min at 8 jobs.
WRONGKEY_N    ?= 1000
WRONGKEY_JOBS ?= 4
wrongkey: build/locked.simv assemble_all $(LOCK_DIR)/key.hex | results
	PATH="$(PATH)" PYTHONPATH=tools $(PY) -m lutlock.wrongkey --random $(WRONGKEY_N) --jobs $(WRONGKEY_JOBS) \
	    --md results/wrongkey.md --csv results/wrongkey.csv
.PHONY: wrongkey

# ---- LUT-Lock Phase 5: Trojan study (walkthrough §6.5) ---- #
# Stealth (36 programs vs golden), triggering (trojan_trigger, trojan/beq_bomb), on the RTL
# and on the locked CPU with the correct key, plus the netlist probe (what a foundry holding
# only the locked netlist can identify). -> results/trojan.md
TROJANS = T1 T1B T2
build/trojan_mem/beq_bomb.mem: trojan/beq_bomb.lc2k
	@mkdir -p build/trojan_mem
	$(ASM) $< $@
trojan: build/simv build/locked.simv $(TROJANS:%=build/trojan_%.simv) $(TROJANS:%=build/trojan_locked_%.simv) \
        build/trojan_mem/beq_bomb.mem assemble_all $(LOCK_DIR)/key.hex | results
	PATH="$(PATH)" PYTHONPATH=tools $(PY) -m lutlock.trojan --trojans $(TROJANS) --md results/trojan.md
.PHONY: trojan

# ---- LUT-Lock Phase 5: one-command demo (walkthrough §6.7) ---- #
# Correct key / no key / 3 random keys on the locked CPU, the formal check, and one SAT
# attack on ctrl_id (20 LUTs, lutlock vs lutlock_wide vs random, 10-min cap). ~1 min.
demo: build/locked.simv assemble_all $(LOCK_DIR)/key.hex | results
	PATH="$(PATH)" PYTHONPATH=tools $(PY) -m lutlock.demo --md results/demo.md
.PHONY: demo

########################################
# ---- Program Memory Compilation ---- #
########################################

# this section will compile programs into .mem files to be loaded into memory
# you start with an LC2K assembly program in the programs/ directory
# then that file is assembled to a .mem hex file

ASSEMBLY = $(wildcard programs/*.lc2k)
PROGRAMS = $(ASSEMBLY:%.lc2k=%)

# The course assembler is a Linux x86-64 binary. Elsewhere (e.g. macOS) use the
# Python port tools/lc2k_asm.py, which reproduces golden/ byte-for-byte.
# Override with: make ASM=...
ASM ?= $(if $(filter Linux-x86_64,$(shell uname -s)-$(shell uname -m)),programs/assembler-lc2k.exe,python3 tools/lc2k_asm.py)

programs/build/%.mem: programs/%.lc2k | programs/build
	@$(call PRINT_COLOR, 5, assembling assembly file $<)
	$(ASM) $< $@

# compile all programs in one command (use 'make -j' to run multithreaded)
assemble_all: $(PROGRAMS:programs/%=programs/build/%.mem)
.PHONY: assemble_all

###############################
# ---- Program Execution ---- #
###############################

# e.g. 'make sampler.out' from a clean directory does the following:
#   1. compiles simv
#   2. assembles programs/sampler.lc2k into programs/build/sampler.mem
#   3. runs cd build && ./simv +MEMORY=../programs/build/sampler.mem +OUTPUT=../output/sampler
#   4. which creates the sampler.{out,fmem,cpi,wb,ppln,vcd} files in output/

output/%.out: programs/build/%.mem build/simv | output
	cd build && ./simv $(SIM_RUN_FLAGS) +MEMORY=../$< +OUTPUT=../output/$* > ../output/$*.log
	@$(call PRINT_COLOR, 2, finished running simv on $<, output is in output/$*.{out cpi wb fmem ppln})

output_hsyn/%.out: programs/build/%.mem build/hsyn.simv | output_hsyn
	cd build && ./hsyn.simv $(SIM_RUN_FLAGS) +MEMORY=../$< +OUTPUT=../output_hsyn/$* > ../output_hsyn/$*.log
	@$(call PRINT_COLOR, 2, finished running hsyn.simv on $<, output is in output_hsyn/$*.{out cpi wb fmem ppln})

output_syn/%.out: programs/build/%.mem build/syn.simv | output_syn
	cd build && ./syn.simv $(SIM_RUN_FLAGS) +MEMORY=../$< +OUTPUT=../output_syn/$* > ../output_syn/$*.log
	@$(call PRINT_COLOR, 2, finished running syn.simv on $<, output is in output_syn/$*.{out cpi wb fmem ppln})

output_gate/%.out: programs/build/%.mem build/gate.simv | output_gate
	cd build && ./gate.simv $(SIM_RUN_FLAGS) +MEMORY=../$< +OUTPUT=../output_gate/$* > ../output_gate/$*.log
	@$(call PRINT_COLOR, 2, finished running gate.simv on $<, output is in output_gate/$*.{out cpi wb fmem ppln})

# Locked runs are always re-run (the key may change between invocations)
output_locked/%.out: programs/build/%.mem build/locked.simv FORCE | output_locked
	@rm -f output_locked/$*.out output_locked/$*.fmem output_locked/$*.wb output_locked/$*.cpi output_locked/$*.ppln output_locked/$*.log
	cd build && { ./locked.simv $(SIM_RUN_FLAGS) +MEMORY=../$< +OUTPUT=../output_locked/$* $(KEY_FLAG) > ../output_locked/$*.log 2>&1 \
	    || echo "@@@ SIMULATION ABORTED (exit $$?)" >> ../output_locked/$*.log; }

output_trace/%.out: programs/build/%.mem build/trace.simv | output_trace
	cd build && ./trace.simv $(SIM_RUN_FLAGS) +MEMORY=../$< +OUTPUT=../output_trace/$* > ../output_trace/$*.log

# Allow us to type 'make <my_program>.out' instead of 'make output/<my_program>.out'
./%.out: output/%.out ;
./%.hsyn: output_hsyn/%.out ;
./%.syn: output_syn/%.out ;
./%.gate: output_gate/%.out ;
./%.locked: output_locked/%.out ;

.PHONY: ./%.out ./%.hsyn ./%.syn ./%.gate

.PRECIOUS: programs/build/%.mem output/%.out output_hsyn/%.out output_syn/%.out output_gate/%.out

# Declare that creating a %.out file also creates both %.cpi, %.wb, and %.ppln files
%.cpi %.wb %.fmem %.ppln: %.out ;

# run all programs in one command (use 'make -j' to run multithreaded)
simulate_all: build/simv assemble_all $(PROGRAMS:programs/%=output/%.out)
simulate_all.hsyn: build/hsyn.simv assemble_all $(PROGRAMS:programs/%=output_hsyn/%.out)
simulate_all.syn: build/syn.simv assemble_all $(PROGRAMS:programs/%=output_syn/%.out)
simulate_all.gate: build/gate.simv assemble_all $(PROGRAMS:programs/%=output_gate/%.out)
simulate_all.locked: build/locked.simv assemble_all $(PROGRAMS:programs/%=output_locked/%.out)
# control-block input traces for every program (output_trace/<prog>.ctrl_{id,com}.trace)
traces: build/trace.simv assemble_all $(PROGRAMS:programs/%=output_trace/%.out)
	@$(call PRINT_COLOR, 2, control traces written to output_trace/)
.PHONY: traces
.PHONY: simulate_all simulate_all.hsyn simulate_all.syn simulate_all.gate

########################
# ---- Regression ---- #
########################

# golden/ holds the reference outputs of the *baseline* design. It is committed to git.
GOLDEN_EXTS = wb fmem cpi ppln out

golden:
	@if [ -d golden ] && [ "$(FORCE)" != "1" ]; then \
	    echo "golden/ already exists; refusing to overwrite (use FORCE=1 if you really mean it)"; exit 1; fi
	$(MAKE) simulate_all
	rm -rf golden && mkdir -p golden
	for p in $(PROGRAMS:programs/%=%); do \
	    for e in $(GOLDEN_EXTS); do cp output/$$p.$$e golden/; done; done
	@grep -L "System halted after" golden/*.fmem | sed 's/^/WARNING: did not halt normally: /' || true
	@$(call PRINT_COLOR, 2, golden outputs written to golden/)

regress: simulate_all
	scripts/regress.sh output
regress.hsyn: simulate_all.hsyn
	scripts/regress.sh output_hsyn
regress.syn: simulate_all.syn
	scripts/regress.sh output_syn
regress.gate: simulate_all.gate
	scripts/regress.sh output_gate
# with the correct key this must pass 36/36; with KEY=none (or a wrong key) it must fail
regress.locked: simulate_all.locked
	@echo "key: $(KEY)"
	@scripts/failure_classes.sh output_locked
	scripts/regress.sh output_locked
.PHONY: golden regress regress.hsyn regress.syn regress.gate regress.locked simulate_all.locked FORCE
FORCE:

########################
# ---- Waveforms ---- #
########################

ifeq ($(WAVE),verdi)

# Options to launch Verdi when running the executable
RUN_VERDI_OPTS = -gui=verdi -verdi_opts "-ultra" -no_save
# Not sure why no_save is needed right now. Otherwise prints an error
VERDI_DIR = /tmp/$(USER)470
VERDI_TEMPLATE = /usr/caen/misc/class/eecs470/verdi-config/initialnovas.rc

# verdi hates us: we must use the /tmp folder for all verdi files or it will crash
# A directory for verdi, specified in the build/novas.rc file.
$(VERDI_DIR) $(VERDI_DIR)/verdiLog:
	mkdir -p $@
# Symbolic link from the build folder to VERDI_DIR in /tmp
build/verdiLog: $(VERDI_DIR) build
	ln --force -s $(VERDI_DIR)/verdiLog build
# make a custom novas.rc for your username matching VERDI_DIR
build/novas.rc: $(VERDI_TEMPLATE) | build
	sed s/UNIQNAME/$${USER}/ $< > $@

%.verdi: programs/build/%.mem build/simv build/novas.rc build/verdiLog $(VERDI_DIR) | output
	cd build && ./simv $(RUN_VERDI_OPTS) +MEMORY=../$< +OUTPUT=../output/verdi_output

%.hsyn.verdi: programs/build/%.mem build/hsyn.simv build/novas.rc build/verdiLog $(VERDI_DIR) | output_hsyn
	cd build && ./hsyn.simv $(RUN_VERDI_OPTS) +MEMORY=../$< +OUTPUT=../output_hsyn/verdi_output

%.syn.verdi: programs/build/%.mem build/syn.simv build/novas.rc build/verdiLog $(VERDI_DIR) | output_syn
	cd build && ./syn.simv $(RUN_VERDI_OPTS) +MEMORY=../$< +OUTPUT=../output_syn/verdi_output

%.wave: output/%.out
	verdi -ssf output/$*.vcd &

else # WAVE=gtkwave: run the program (the testbench always dumps a VCD), then open it

%.hsyn.verdi: output_hsyn/%.out
	gtkwave output_hsyn/$*.vcd &
%.syn.verdi: output_syn/%.out
	gtkwave output_syn/$*.vcd &
%.verdi: output/%.out
	gtkwave output/$*.vcd &
%.wave: output/%.out
	gtkwave output/$*.vcd &

endif

.PHONY: %.verdi %.hsyn.verdi %.syn.verdi %.wave

###############################
# ---- Build Directories ---- #
###############################

# Targets that need these directories should add them after a pipe.
# ex: "target: dep1 dep2 ... | build"
build synth output output_hsyn output_syn output_gate output_trace output_locked results programs/build:
	mkdir -p $@

#####################
# ---- Cleanup ---- #
#####################

# 'make clean' removes output files including VCDs
# 'make burn' removes all generated files except synthesis and assembled tests
# 'make nuke' removes all generated files (never touches golden/)

clean:
	@$(call PRINT_COLOR, 2, removing per-run output files)
	-rm -rf output output_hsyn output_syn output_gate output_trace output_locked *.vcd

burn: clean
	@$(call PRINT_COLOR, 3, removing compiled executable files)
	-rm -rf build *simv *.daidir csrc *.key vcdplus.vpd vc_hdrs.h unifiedInference.log xprop.log  # created by simv
	-rm -rf verdi* novas* *fsdb* dve* inter.vpd DVEfiles  # verdi & DVE files

nuke: burn
	@$(call PRINT_COLOR, 1, removing synthesis files and assembled programs)
	-rm -rf programs/build *.mem
	rm -rf synth *.vg *_svsim.sv *.res *.rep *.ddc *.chk *.syn *-synth.out *.db *.svf *.mr *.pvl command.log cksum_dir

.PHONY: clean burn nuke

#########################
# ---- Environment ---- #
#########################

tools:
	@echo "SIM   = $(SIM)    SYNTH = $(SYNTH)    WAVE = $(WAVE)"
	@echo "--"
	@if [ "$(SIM)" = vcs ]; then vcs -ID 2>/dev/null | head -2 || true; else verilator --version; fi
	@if [ "$(SYNTH)" = dc ]; then echo "dc_shell-t: $$(command -v dc_shell-t)"; else yosys -V; \
	    yosys -q -p 'plugin -i slang' && echo "yosys-slang plugin: ok"; fi
	@echo "$(WAVE): $$(command -v $(WAVE) || echo 'NOT FOUND')"
	@if [ -x .venv/bin/python ]; then .venv/bin/python -c "import pysat, numpy; print('python venv: pysat', pysat.__version__, '| numpy', numpy.__version__)"; \
	    else echo "python venv: missing (run scripts/install_oss_tools.sh)"; fi
	@echo "assembler: $(ASM)"
.PHONY: tools

######################
# ---- Printing ---- #
######################

# this is a GNU Make function with two arguments: PRINT_COLOR(color: number, msg: string)
PRINT_COLOR = if [ -t 0 ]; then tput setaf $(1) ; fi; echo $(2); if [ -t 0 ]; then tput sgr0; fi
# colors: 0:black, 1:red, 2:green, 3:yellow, 4:blue, 5:magenta, 6:cyan, 7:white
