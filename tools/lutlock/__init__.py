"""LUT-Lock tooling for the VeriSimple2K (LC2K) control blocks.

Modules:
  netlist  - Yosys JSON gate netlist -> gate DAG, bit-parallel simulation
  metrics  - per-block metrics (gate mix, depth, PI/PO, PO cones, po_reach)
  vcheck   - cross-check the Python simulator against Verilator on the .vg netlist

Later phases add place / emit / equiv / attack (see docs/LUT_LOCK_WALKTHROUGH.md §4 #16).
"""
