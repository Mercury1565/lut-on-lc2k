/////////////////////////////////////////////////////////////////////////
//                                                                     //
//   Modulename :  ctrl_id.sv                                          //
//                                                                     //
//  Description :  Decode + issue control for the ID stage. Two        //
//                 decoders, destination select, RAW/WAW checks, the   //
//                 dual-issue rules, swizzle and the load stall.       //
//                 Purely combinational; a LUT-Lock target. Moved      //
//                 unchanged (cycle-exact) out of stage_id.sv.         //
//                                                                     //
/////////////////////////////////////////////////////////////////////////

`include "sys_defs.svh"

module ctrl_id (
    // the two instructions selected from the IF line buffer
    input  LC2K_OPCODE [1:0] opcode,
    input  REG_IDX     [1:0] regA,
    input  REG_IDX     [1:0] regB,
    input  REG_IDX     [1:0] dest_field,      // arg2.r.destReg (R-type destination)
    input  [`CACHE_BLOCK_OFFSET_BITS-1:0] line_buf_offset,
    input                    if_valid,
    input                    mispredict,
    input                    load_complete,
    // slot 1 of the instruction currently in COM (the LS slot)
    input                    ex_valid1,
    input                    ex_is_load1,
    // LUT-Lock key slice. Unused by this RTL; the locked netlist that replaces
    // this module in locked builds programs its LUTs from it.
    /* verilator lint_off UNUSEDSIGNAL */
    input  [`KEY_ID_BITS-1:0] key,
    /* verilator lint_on UNUSEDSIGNAL */

    output CTRL        [1:0] ctrl,
    output REG_IDX     [1:0] destReg,
    output logic       [1:0] valid,
    output logic             swizzle,          // memory op in slot 0 -> move it to slot 1
    output logic             stall,            // hold ID/EX: COM is waiting on a load
    output logic       [1:0] insts_dispatched
);

    logic [1:0] accs_mem;

    genvar i;
    generate
    for (i = 0; i <= 1; ++i) begin : dec
        decoder decoder_i (.opcode(opcode[i]), .ctrl(ctrl[i]));
        assign destReg[i]  = ctrl[i].dest_is_regB ? regB[i] : dest_field[i];
        assign accs_mem[i] = ctrl[i].is_load || ctrl[i].is_store;
    end
    endgenerate

    // Validity/issue logic
    logic RAW, WAW;
    assign RAW = ctrl[0].writes_reg
        && ((ctrl[1].reads_regA && regA[1] == destReg[0])
         || (ctrl[1].reads_regB && regB[1] == destReg[0]));
    assign WAW = ctrl[0].writes_reg && ctrl[1].writes_reg && destReg[0] == destReg[1];

    // LS unit always uses slot 1. A branch in slot 0 is not paired with a memory op.
    assign swizzle  = accs_mem[0];
    assign valid[0] = !mispredict && if_valid;
    assign valid[1] = !mispredict && !ctrl[0].is_halt
        && (!(ctrl[0].is_beq || ctrl[0].is_jalr) || !accs_mem[1])
        && if_valid && !RAW && !WAW
        && !(accs_mem[0] && accs_mem[1])
        && (line_buf_offset + 1) < `CACHE_BLOCK_SIZE_IN_WORDS;

    assign stall = !load_complete && ex_valid1 && ex_is_load1;

    assign insts_dispatched =
        stall              ? 2'd0 :
        (valid == 2'b00)   ? 2'd0 :
        (valid == 2'b11)   ? 2'd2 : 2'd1;
endmodule // ctrl_id
