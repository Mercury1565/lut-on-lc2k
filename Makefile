# LUT-Lock on the LC2K pipeline. Toolchain: Verilator, Yosys, GTKWave, Python (.venv).
# See README.md for the target list.

.DEFAULT_GOAL = walkthrough.out
SHELL := /bin/bash
.SHELLFLAGS := -o pipefail -c
.SECONDARY:

# macOS ships GNU Make 3.81: no $(file <), and simple recipes don't see the exported PATH.
CLOCK_PERIOD := $(shell cat cpu.clock)
OSS_CAD_SUITE ?= $(HOME)/tools/oss-cad-suite
ifneq ($(wildcard $(OSS_CAD_SUITE)/bin),)
export PATH := $(OSS_CAD_SUITE)/bin:$(PATH)
unexport VERILATOR_ROOT
endif

PY  = $(if $(wildcard .venv/bin/python),.venv/bin/python,python3)
RUN = PATH="$(PATH)" PYTHONPATH=tools $(PY)

# Course assembler on Linux x86-64, the Python port elsewhere (same output).
ASM ?= $(if $(filter Linux-x86_64,$(shell uname -s)-$(shell uname -m)),programs/assembler-lc2k.exe,python3 tools/lc2k_asm.py)

# ---- sources ----

HEADERS  = $(wildcard verilog/*.svh) $(wildcard test/*.svh)
SOURCES  = $(wildcard verilog/*.sv)
STAGES   = $(wildcard verilog/stage_*.sv)
COMMON   = $(filter-out verilog/cpu.sv $(STAGES),$(SOURCES))
PROGRAMS = $(patsubst programs/%.lc2k,%,$(wildcard programs/*.lc2k))

TESTBENCH = test/cpu_test.sv test/mem.sv test/pipeline_print_dpi.cpp
TB_DEPS   = cpu.clock $(TESTBENCH) test/pipeline_print.c $(HEADERS)

# Lock targets: ctrl_id/ctrl_com (decoder.sv is flattened into ctrl_id).
BLOCKS       = ctrl_id ctrl_com
BLOCK_RTL    = $(BLOCKS:%=verilog/%.sv) verilog/decoder.sv
GATE_FILES   = $(filter-out $(BLOCK_RTL),$(SOURCES)) $(BLOCKS:%=synth/%.vg)
LOCK_DIR     = build/lock
LOCKED_FILES = $(filter-out $(BLOCK_RTL),$(SOURCES)) $(BLOCKS:%=$(LOCK_DIR)/%_locked.v) $(BLOCKS:%=$(LOCK_DIR)/%.v)
LOCKED_FLAGS = -DLOCKED +incdir+$(LOCK_DIR)

# Key for locked runs (see verilog/key_store.sv):
#   KEY=chip (default)  a provisioned chip: OTP device share burned, board blob loaded
#   KEY=none            an unprogrammed chip
#   KEY=<file>          that key, loaded as the blob of a chip whose OTP is blank
KEY ?= chip
CHIP_FLAGS = +OTP=$(abspath $(LOCK_DIR)/chip_otp.hex) +BLOB=$(abspath $(LOCK_DIR)/chip_blob.hex)
KEY_FLAG = $(if $(filter none,$(KEY)),,$(if $(filter chip,$(KEY)),$(CHIP_FLAGS),+BLOB=$(abspath $(KEY))))

TROJANS = T1 T1B T2  # keep in sync with tools/lutlock/studies/trojans.py

# ---- synthesis (Yosys) ----

synth/cpu.vg: $(SOURCES) $(HEADERS) yosys/synth.sh cpu.clock | synth
	cd synth && CLOCK_PERIOD=$(CLOCK_PERIOD) MODULE=cpu SOURCES="$(SOURCES)" ../yosys/synth.sh

synth/%.vg: verilog/%.sv $(COMMON) $(HEADERS) yosys/synth.sh cpu.clock | synth
	cd synth && CLOCK_PERIOD=$(CLOCK_PERIOD) MODULE=$* SOURCES="$< $(filter-out $<,$(COMMON))" ../yosys/synth.sh

# Scaling study: the whole CPU cut at its flip-flops, and W-bit ALU / W x W multiplier benchmarks.
synth/cpu_scan.vg: $(SOURCES) $(HEADERS) yosys/synth.sh cpu.clock | synth
	cd synth && CLOCK_PERIOD=$(CLOCK_PERIOD) MODULE=cpu NAME=cpu_scan SCAN_CUT=1 SOURCES="$(SOURCES)" ../yosys/synth.sh
synth/alu%.vg: benchmarks/scaling/alu.sv yosys/synth.sh | synth
	cd synth && MODULE=scaled_alu NAME=alu$* PARAMS="-G W=$*" SOURCES="$<" ../yosys/synth.sh
synth/mult%.vg: benchmarks/scaling/mult.sv yosys/synth.sh | synth
	cd synth && MODULE=scaled_mult NAME=mult$* PARAMS="-G W=$*" SOURCES="$<" ../yosys/synth.sh

# ---- simulators (Verilator) ----

VFLAGS = -Wno-fatal -Wno-lint -Wno-style --timescale 1ns/100ps +incdir+verilog +incdir+test

# $(call verilate,<exe>,<extra flags>,<design files>)
verilate = verilator --binary --timing -j 0 --trace $(VFLAGS) --top-module testbench -CFLAGS "-I$(CURDIR)/test -w" \
           -DCLOCK_PERIOD=$(CLOCK_PERIOD) $(2) --Mdir build/obj_$(1) -o ../$(1) $(TESTBENCH) $(3) \
           > build/$(1).log 2>&1 || { cat build/$(1).log; exit 1; }

build/simv: $(TB_DEPS) $(SOURCES) | build
	$(call verilate,simv,,$(SOURCES))
build/hsyn.simv: $(TB_DEPS) verilog/cpu.sv $(STAGES:verilog/%.sv=synth/%.vg) | build
	$(call verilate,hsyn.simv,,verilog/cpu.sv $(STAGES:verilog/%.sv=synth/%.vg))
build/syn.simv: $(TB_DEPS) synth/cpu.vg | build
	$(call verilate,syn.simv,,synth/cpu.vg)
build/gate.simv: $(TB_DEPS) $(GATE_FILES) | build
	$(call verilate,gate.simv,,$(GATE_FILES))
build/trace.simv: $(TB_DEPS) $(SOURCES) | build
	$(call verilate,trace.simv,-DCTRL_TRACE,$(SOURCES))
build/locked.simv: $(TB_DEPS) $(LOCK_DIR)/key.hex $(LOCKED_FILES) | build
	$(call verilate,locked.simv,$(LOCKED_FLAGS),$(LOCKED_FILES))
# trojan_locked_% must come first: Make 3.81 takes the first matching pattern, and trojan_% matches it too.
build/trojan_locked_%.simv: $(TB_DEPS) $(LOCK_DIR)/key.hex $(LOCKED_FILES) trojan/trojan.sv | build
	$(call verilate,trojan_locked_$*.simv,$(LOCKED_FLAGS) -DTROJAN -DTROJAN_$*,$(LOCKED_FILES) trojan/trojan.sv)
build/trojan_%.simv: $(TB_DEPS) $(SOURCES) trojan/trojan.sv | build
	$(call verilate,trojan_$*.simv,-DTROJAN -DTROJAN_$*,$(SOURCES) trojan/trojan.sv)

# ---- programs ----

programs/build/%.mem: programs/%.lc2k | programs/build
	$(ASM) $< $@
build/trojan_mem/beq_bomb.mem: trojan/beq_bomb.lc2k
	@mkdir -p build/trojan_mem
	$(ASM) $< $@
assemble_all: $(PROGRAMS:%=programs/build/%.mem)

output/%.out: programs/build/%.mem build/simv | output
	cd build && ./simv +MEMORY=../$< +OUTPUT=../output/$* > ../output/$*.log
output_hsyn/%.out: programs/build/%.mem build/hsyn.simv | output_hsyn
	cd build && ./hsyn.simv +MEMORY=../$< +OUTPUT=../output_hsyn/$* > ../output_hsyn/$*.log
output_syn/%.out: programs/build/%.mem build/syn.simv | output_syn
	cd build && ./syn.simv +MEMORY=../$< +OUTPUT=../output_syn/$* > ../output_syn/$*.log
output_gate/%.out: programs/build/%.mem build/gate.simv | output_gate
	cd build && ./gate.simv +MEMORY=../$< +OUTPUT=../output_gate/$* > ../output_gate/$*.log
output_trace/%.out: programs/build/%.mem build/trace.simv | output_trace
	cd build && ./trace.simv +MEMORY=../$< +OUTPUT=../output_trace/$* > ../output_trace/$*.log

# Locked runs always re-run, since KEY may change between invocations.
output_locked/%.out: programs/build/%.mem build/locked.simv FORCE | output_locked
	@rm -f output_locked/$*.*
	cd build && { ./locked.simv +MEMORY=../$< +OUTPUT=../output_locked/$* $(KEY_FLAG) > ../output_locked/$*.log 2>&1 \
	    || echo "@@@ SIMULATION ABORTED (exit $$?)" >> ../output_locked/$*.log; }

%.cpi %.wb %.fmem %.ppln: %.out ;

# make <prog>.out | .hsyn | .syn | .gate | .locked | .wave
./%.out:    output/%.out ;
./%.hsyn:   output_hsyn/%.out ;
./%.syn:    output_syn/%.out ;
./%.gate:   output_gate/%.out ;
./%.locked: output_locked/%.out ;
%.wave: output/%.out
	gtkwave output/$*.vcd &

simulate_all:        $(PROGRAMS:%=output/%.out)
simulate_all.hsyn:   $(PROGRAMS:%=output_hsyn/%.out)
simulate_all.syn:    $(PROGRAMS:%=output_syn/%.out)
simulate_all.gate:   $(PROGRAMS:%=output_gate/%.out)
simulate_all.locked: $(PROGRAMS:%=output_locked/%.out)
traces:              $(PROGRAMS:%=output_trace/%.out)

# ---- regression against golden/ (golden comes only from scripts/golden_from_ref.sh) ----

regress: simulate_all
	scripts/regress.sh output
regress.hsyn: simulate_all.hsyn
	scripts/regress.sh output_hsyn
regress.syn: simulate_all.syn
	scripts/regress.sh output_syn
regress.gate: simulate_all.gate
	scripts/regress.sh output_gate
regress.locked: simulate_all.locked
	@echo "key: $(KEY)"
	@scripts/failure_classes.sh output_locked
	scripts/regress.sh output_locked

# ---- checks ----

lint:
	PATH="$(PATH)" verilator --lint-only -Wall --timescale 1ns/100ps +incdir+verilog +incdir+test \
	    -DCLOCK_PERIOD=$(CLOCK_PERIOD) --top-module cpu $(SOURCES)

# Only decoder.sv may interpret opcodes.
check-ctrl:
	@hits="$$(grep -nE 'LC2K_(ADD|NOR|LW|SW|BEQ|JALR|HALT|NOOP|ADDI|NAND)\b' $(filter-out verilog/decoder.sv,$(SOURCES)) || true)"; \
	if [ -n "$$hits" ]; then echo "$$hits"; echo "check-ctrl: FAIL"; exit 1; else echo "check-ctrl: PASS"; fi

build/decoder_tb: test/decoder_tb.sv verilog/decoder.sv $(HEADERS) | build
	verilator --binary $(VFLAGS) --top-module decoder_tb --Mdir build/obj_decoder_tb -o ../decoder_tb \
	    test/decoder_tb.sv verilog/decoder.sv > build/decoder_tb.log 2>&1 || { cat build/decoder_tb.log; exit 1; }
test-decoder: build/decoder_tb
	@build/decoder_tb > build/decoder_tb.out; grep "@@@" build/decoder_tb.out
	@grep -q "decoder_tb PASSED" build/decoder_tb.out

build/key_store_tb: test/key_store_tb.sv verilog/key_store.sv verilog/otp.sv | build
	verilator --binary $(VFLAGS) --top-module key_store_tb --Mdir build/obj_key_store_tb -o ../key_store_tb \
	    test/key_store_tb.sv verilog/key_store.sv verilog/otp.sv > build/key_store_tb.log 2>&1 || { cat build/key_store_tb.log; exit 1; }
test-key-store: build/key_store_tb
	@build/key_store_tb > build/key_store_tb.out; grep "@@@" build/key_store_tb.out
	@grep -q "key_store_tb PASSED" build/key_store_tb.out

# Formal proofs (Yosys): each block netlist == its RTL; the locked netlist with the correct key == RTL.
equiv-gate: $(BLOCKS:%=synth/%.vg) synth/decoder.vg
	@for m in decoder $(BLOCKS); do \
	    (cd synth && MODULE=$$m SOURCES="verilog/$$m.sv verilog/decoder.sv" ../yosys/equiv.sh) \
	        || { echo "equiv-gate: FAIL for $$m"; exit 1; }; \
	done
equiv-locked: $(LOCK_DIR)/key.hex
	@for m in $(BLOCKS); do \
	    (cd synth && MODULE=$$m SOURCES="verilog/$$m.sv verilog/decoder.sv" \
	        NETLIST="$(abspath $(LOCK_DIR))/$${m}_locked.v $(abspath $(LOCK_DIR))/$${m}_ck.v $(abspath verilog/lut.sv)" \
	        ../yosys/equiv.sh) || { echo "equiv-locked: FAIL for $$m"; exit 1; }; \
	done

# ---- LUT-Lock tools (settings at the top of each Python module) ----

LUTLOCK_PY = $(filter-out tools/lutlock/tests/%,$(wildcard tools/lutlock/*/*.py))
TRACES     = $(PROGRAMS:%=output_trace/%.out)

$(LOCK_DIR)/key.hex: $(BLOCKS:%=synth/%.vg) verilog/lut.sv $(TRACES) $(LUTLOCK_PY) | build
	$(RUN) -m lutlock.locking.lock_cpu
$(BLOCKS:%=$(LOCK_DIR)/%_locked.v) $(BLOCKS:%=$(LOCK_DIR)/%.v) $(LOCK_DIR)/chip_otp.hex $(LOCK_DIR)/chip_blob.hex: $(LOCK_DIR)/key.hex ;
lock: $(LOCK_DIR)/key.hex

block-metrics: $(BLOCKS:%=synth/%.vg) synth/decoder.vg | results
	$(RUN) -m lutlock.locking.metrics
pytest: $(BLOCKS:%=synth/%.vg) synth/decoder.vg
	$(RUN) -m pytest -q tools/lutlock/tests

# Heavy: keep JOBS (attack_grid.py) at 2-4 on the Mac.
attack: $(BLOCKS:%=synth/%.vg) $(TRACES) | results
	$(RUN) -m lutlock.attack.attack_grid
attack-summary:
	$(RUN) -c 'from lutlock.attack.attack_grid import print_summary; print_summary()'

# Scaling study (heavy; settings in tools/lutlock/attack/scaling.py, netlists in sync with SERIES there).
SCALING_NETLISTS = $(BLOCKS:%=synth/%.vg) synth/stage_com.vg synth/cpu_scan.vg \
                   $(foreach w,8 16 32,synth/alu$(w).vg) $(foreach w,4 8 12 16,synth/mult$(w).vg)
scaling: $(SCALING_NETLISTS) $(TRACES) | results
	$(RUN) -m lutlock.attack.scaling
scaling-plot:
	$(RUN) -m lutlock.attack.plot_scaling
scaling-summary:
	$(RUN) -c 'from lutlock.attack.scaling import print_summary; print_summary()'

# Area and depth of every lock in attack.csv and scaling.csv, measured by Yosys (~minutes; JOBS in area.py).
area: | results
	$(RUN) -m lutlock.attack.area
area-summary:
	$(RUN) -c 'from lutlock.attack.area import print_summary; print_summary()'
area-plot:
	$(RUN) -m lutlock.attack.plot_area

wrongkey: build/locked.simv assemble_all $(LOCK_DIR)/key.hex | results
	$(RUN) -m lutlock.studies.wrong_keys
trojan: build/simv build/locked.simv $(TROJANS:%=build/trojan_%.simv) $(TROJANS:%=build/trojan_locked_%.simv) \
        build/trojan_mem/beq_bomb.mem assemble_all $(LOCK_DIR)/key.hex | results
	$(RUN) -m lutlock.studies.trojans

# ---- housekeeping ----

build synth output output_hsyn output_syn output_gate output_trace output_locked results programs/build:
	mkdir -p $@

clean:
	rm -rf output output_hsyn output_syn output_gate output_trace output_locked
burn: clean
	rm -rf build
nuke: burn
	rm -rf synth programs/build

tools:
	@verilator --version; yosys -V; yosys -q -p 'plugin -i slang' && echo "yosys-slang: ok"
	@echo "gtkwave: $$(command -v gtkwave || echo 'not found')"
	@$(PY) -c "import pysat, numpy; print('pysat', pysat.__version__, '| numpy', numpy.__version__)"
	@echo "assembler: $(ASM)"

FORCE:
.PHONY: assemble_all simulate_all simulate_all.hsyn simulate_all.syn simulate_all.gate simulate_all.locked traces \
        regress regress.hsyn regress.syn regress.gate regress.locked lint check-ctrl test-decoder test-key-store equiv-gate \
        equiv-locked lock block-metrics pytest attack attack-summary scaling scaling-summary scaling-plot area area-summary area-plot wrongkey trojan clean burn nuke tools FORCE
