/////////////////////////////////////////////////////////////////////////
//                                                                     //
//   Modulename :  sys_defs.svh                                        //
//                                                                     //
//  Description :  This file defines pipeline register data structures //
//                                                                     //
/////////////////////////////////////////////////////////////////////////

`ifndef __SYS_DEFS_SVH__
`define __SYS_DEFS_SVH__

`include "../test/mem.svh"

/* "Packets" are used to move many variables between modules with
 * just one datatype, but can be cumbersome in some circumstances.
 * Modify these or define new ones in this file at your own discretion.
*/

// ---- LUT-Lock key layout (Phase 3) ----
// The key register holds {ID key, COM key}: the ID block's key in the upper
// KEY_ID_BITS bits, the COM block's key in the lower KEY_COM_BITS bits.
// Locked builds (-DLOCKED) take the widths from build/lock/key_layout.svh, which
// tools/lutlock writes together with the locked netlists and key.hex. Unlocked
// builds use 1-bit placeholders: the key ports exist but nothing reads them.
`ifdef LOCKED
`include "key_layout.svh"
`endif
`ifndef KEY_ID_BITS
`define KEY_ID_BITS 1
`endif
`ifndef KEY_COM_BITS
`define KEY_COM_BITS 1
`endif
`define KEY_BITS (`KEY_ID_BITS + `KEY_COM_BITS)

// ---- Control bundle (LUT-Lock Phase 1) ----
// All opcode interpretation happens in decoder.sv, which turns an LC2K opcode into
// this bundle. The rest of the pipeline uses only these bits, never the opcode.
// That keeps the lock targets (decoder / ctrl_id / ctrl_com) small and purely
// combinational.

// ALU operation select. ALU_ADD must stay 0: after reset id2ex_pipe is all zeros,
// i.e. opcode ADD with ctrl '0, and both must select the same ALU function.
typedef enum logic [1:0] {
    ALU_ADD    = 2'd0,  // valA + valB             (add)
    ALU_NOR    = 2'd1,  // ~(valA | valB)          (nor)
    ALU_NAND   = 2'd2,  // ~(valA & valB)          (nand)
    ALU_ADDOFF = 2'd3   // valA + sext(offset)     (lw, sw, addi; others don't care)
} ALU_OP;

typedef struct packed {
    logic  reads_regA;   // regA is a source       (add nor lw sw beq jalr addi nand)
    logic  reads_regB;   // regB is a source       (add nor sw beq nand)
    logic  writes_reg;   // writes a register      (add nor lw jalr addi nand)
    logic  dest_is_regB; // destination is regB    (lw jalr addi), else arg2.r.destReg
    logic  is_load;      // lw
    logic  is_store;     // sw
    logic  is_beq;       // beq
    logic  is_jalr;      // jalr
    logic  is_halt;      // halt
    logic  is_illegal;   // opcode not in the ISA (> nand)
    ALU_OP alu_op;
} CTRL;

// IF Packet: Data exchanged from IF to the next stage
typedef struct packed {
    logic valid;
    logic [1:0] pred_taken;
    ADDR pc;
    MEM_BLOCK insts;
} IF_PACKET;

// ID Packet: Data exchanged from ID to the next stage
typedef struct packed {
    logic       [1:0] valid;
    logic       [1:0] pred_taken;
    LC2K_OPCODE [1:0] opcode;  // debug only (dbg_ex_opcd / .ppln); logic uses ctrl
    CTRL        [1:0] ctrl;
    ADDR        [1:0] pc;
    REG_IDX     [1:0] regA;
    REG_IDX     [1:0] regB;
    REG_IDX     [1:0] destReg;
    ADDR        [1:0] offset;
    WORD        [1:0] valA;
    WORD        [1:0] valB;
} ID_PACKET;

// COM Packet: Tracking info from the writeback stage back to the register file
typedef struct packed {
    logic   [2:0] valid;
    logic   [1:0] wr_en;
    EXCEPTION_CODE error_status;
    logic       mispredict;
    ADDR        next_pc;
    REG_IDX [1:0] destReg;
    WORD    [1:0] write_data;
} COM_PACKET;

`endif // __SYS_DEFS_SVH__