/////////////////////////////////////////////////////////////////////////
//                                                                     //
//   Modulename :  stage_id.sv                                         //
//                                                                     //
//  Description :  instruction decode (ID) stage of the pipeline;      //
//                 select the two instructions, read registers, and    //
//                 register the ID/EX packet. Decode/issue control     //
//                 lives in ctrl_id.sv.                                //
//                                                                     //
/////////////////////////////////////////////////////////////////////////

`include "sys_defs.svh"

module stage_id (
    input   clock,          // system clock
    input   reset,          // system reset
    input   mispredict,
    input   load_complete,
    input   [`KEY_ID_BITS-1:0] key,     // LUT-Lock key slice for ctrl_id

    input COM_PACKET    wb2rf_pipe,

    input IF_PACKET     if2id_pipe,
    output ID_PACKET    id2ex_pipe,
    output logic    [1:0] insts_dispatched
);

    ID_PACKET next_id2ex_pipe;

    INST [3:0] insts;
    assign insts = if2id_pipe.insts;

    logic [`CACHE_BLOCK_OFFSET_BITS-1:0] line_buf_offset;
    assign line_buf_offset = if2id_pipe.pc[`CACHE_BLOCK_OFFSET_BITS-1:0];

    REG_IDX [1:0] dest_field;

    genvar i;
    generate
    for (i = 0; i <= 1; ++i) begin : inst_select
        assign next_id2ex_pipe.pc[i] = if2id_pipe.pc + i;
        assign next_id2ex_pipe.pred_taken[i] = if2id_pipe.pred_taken[i];
        assign next_id2ex_pipe.opcode[i] = insts[i+line_buf_offset].opcode;
        assign next_id2ex_pipe.regA[i] = insts[i+line_buf_offset].regA;
        assign next_id2ex_pipe.regB[i] = insts[i+line_buf_offset].regB;
        assign next_id2ex_pipe.offset[i] = insts[i+line_buf_offset].arg2.i.offset;
        assign dest_field[i] = insts[i+line_buf_offset].arg2.r.destReg;
    end
    endgenerate

    // All decode and issue control (LUT-Lock target)
    logic swizzle;
    logic stall;
    ctrl_id id_ctrl (
        .opcode          (next_id2ex_pipe.opcode),
        .regA            (next_id2ex_pipe.regA),
        .regB            (next_id2ex_pipe.regB),
        .dest_field      (dest_field),
        .line_buf_offset (line_buf_offset),
        .if_valid        (if2id_pipe.valid),
        .mispredict      (mispredict),
        .load_complete   (load_complete),
        .ex_valid1       (id2ex_pipe.valid[1]),
        .ex_is_load1     (id2ex_pipe.ctrl[1].is_load),
        .key             (key),
        .ctrl            (next_id2ex_pipe.ctrl),
        .destReg         (next_id2ex_pipe.destReg),
        .valid           (next_id2ex_pipe.valid),
        .swizzle         (swizzle),
        .stall           (stall),
        .insts_dispatched(insts_dispatched)
    );

    // Instantiate the register file
    regfile regs (
        .clock, // .name connects a port to a net of the same name
        .reset,
        .write_en   (wb2rf_pipe.wr_en),
        .write_idx  (wb2rf_pipe.destReg),
        .write_data (wb2rf_pipe.write_data),

        .read_idx   ({next_id2ex_pipe.regA, next_id2ex_pipe.regB}),
        .read_out   ({next_id2ex_pipe.valA, next_id2ex_pipe.valB})
    );

    always_ff @(posedge clock) begin
        if (reset) begin
            id2ex_pipe <= '0;
        end else if (!stall) begin
            if (swizzle) begin
                id2ex_pipe.valid      <= {next_id2ex_pipe.valid[0],       next_id2ex_pipe.valid[1]};
                id2ex_pipe.pred_taken <= {next_id2ex_pipe.pred_taken[0],  next_id2ex_pipe.pred_taken[1]};
                id2ex_pipe.opcode     <= {next_id2ex_pipe.opcode[0],      next_id2ex_pipe.opcode[1]};
                id2ex_pipe.ctrl       <= {next_id2ex_pipe.ctrl[0],        next_id2ex_pipe.ctrl[1]};
                id2ex_pipe.pc         <= {next_id2ex_pipe.pc[0],          next_id2ex_pipe.pc[1]};
                id2ex_pipe.regA       <= {next_id2ex_pipe.regA[0],        next_id2ex_pipe.regA[1]};
                id2ex_pipe.regB       <= {next_id2ex_pipe.regB[0],        next_id2ex_pipe.regB[1]};
                id2ex_pipe.destReg    <= {next_id2ex_pipe.destReg[0],     next_id2ex_pipe.destReg[1]};
                id2ex_pipe.offset     <= {next_id2ex_pipe.offset[0],      next_id2ex_pipe.offset[1]};
                id2ex_pipe.valA       <= {next_id2ex_pipe.valA[0],        next_id2ex_pipe.valA[1]};
                id2ex_pipe.valB       <= {next_id2ex_pipe.valB[0],        next_id2ex_pipe.valB[1]};
            end else begin
                id2ex_pipe <= next_id2ex_pipe;
            end
        end // else leave id2ex_pipe as-is
    end
endmodule // stage_id
