//////////////////////////////////////////////////////////////////
//                                                              //
//   Modulename :  stage_com.sv                                 //
//                                                              //
//  Description :  Commit (COM) stage of the pipeline:          //
//                 Update PC, registers, and memory.            //
//                 Datapath only (ALUs, branch targets,         //
//                 addresses, write data); all control comes    //
//                 from ctrl_com.sv, driven by CTRL bits.       //
//                                                              //
//////////////////////////////////////////////////////////////////

`include "sys_defs.svh"

module stage_com (
    input   ID_PACKET id2ex_pipe,
    input   [`KEY_COM_BITS-1:0] key,    // LUT-Lock key slice for ctrl_com

    // Memory inputs and outputs
    input MEM_BLOCK [`BUS_WIDTH-1:0] mem2proc_data,  // Data coming back from memory
    input ADDR      [`BUS_WIDTH-1:0] mem2proc_addr,  // Address of data coming back from memory
    input           [`BUS_WIDTH-1:0] mem2proc_valid, // Indicator that memory is sending data

    output WORD         proc2mem_data,  // Data sent to memory
    output ADDR         ls2mem_addr,    // Address sent to memory
    output MEM_COMMAND  ls2mem_command, // Command sent to memory

    output COM_PACKET wb2rf_pipe
);
    genvar i;

    ////////////////////////////////////////////////
    //                  EX Stage                  //
    ////////////////////////////////////////////////

    logic [1:0] eq;
    ADDR  [1:0] branch_target;
    WORD  [1:0] result;
    alu alus [1:0] (
        .alu_op({id2ex_pipe.ctrl[1].alu_op, id2ex_pipe.ctrl[0].alu_op}),
        .valA(id2ex_pipe.valA),
        .valB(id2ex_pipe.valB),
        .offset(id2ex_pipe.offset),
        .eq(eq),
        .result(result)
    );

    generate
    for (i = 0; i <= 1; ++i) begin : branch_target_calc
        assign branch_target[i] =
            id2ex_pipe.ctrl[i].is_jalr
            ? ((id2ex_pipe.regA[i] == id2ex_pipe.regB[i])
                ? (id2ex_pipe.pc[i] + 1) : id2ex_pipe.valA[i][19:0])
            : (id2ex_pipe.pred_taken[i]
                ? (id2ex_pipe.pc[i] + 1)
                : (id2ex_pipe.pc[i] + id2ex_pipe.offset[i] + 1));
    end
    endgenerate

    ////////////////////////////////////////////////
    //                 MEM Stage                  //
    ////////////////////////////////////////////////

    WORD load_data;
    logic [1:0] block_offset;

    assign ls2mem_addr[19:2] = result[1][19:2];
    assign ls2mem_addr[1:0] = id2ex_pipe.ctrl[1].is_store ? result[1][1:0] : '0;
    assign block_offset = result[1][1:0];
    assign load_data = mem2proc_data[0][block_offset];
    assign proc2mem_data = id2ex_pipe.valB[1];

    ////////////////////////////////////////////////
    //       Commit control (LUT-Lock target)     //
    ////////////////////////////////////////////////

    logic       wd0_jalr, wd1_jalr, wd1_load;
    logic [1:0] redirect;

    ctrl_com com_ctrl (
        .ctrl          (id2ex_pipe.ctrl),
        .valid         (id2ex_pipe.valid),
        .pred_taken    (id2ex_pipe.pred_taken),
        .eq            (eq),
        .mem_valid     (mem2proc_valid[0]),
        .addr_match    (mem2proc_addr[0] == ls2mem_addr),
        .addr_fault    (result[1][31:20] != '0),
        .key           (key),
        .ls2mem_command(ls2mem_command),
        /* verilator lint_off PINCONNECTEMPTY */
        .load_complete (),               // only used inside ctrl_com (cpu.sv uses wb2rf_pipe.valid[1])
        /* verilator lint_on PINCONNECTEMPTY */
        .commit_valid  (wb2rf_pipe.valid),
        .wr_en         (wb2rf_pipe.wr_en),
        .wd0_jalr      (wd0_jalr),
        .wd1_jalr      (wd1_jalr),
        .wd1_load      (wd1_load),
        .mispredict    (wb2rf_pipe.mispredict),
        .redirect      (redirect),
        .error_status  (wb2rf_pipe.error_status)
    );

    ////////////////////////////////////////////////
    //                  WB Stage                  //
    ////////////////////////////////////////////////

    generate
    for (i = 0; i <= 1; ++i) begin : write_dest
        assign wb2rf_pipe.destReg[i] = id2ex_pipe.destReg[i];
    end
    endgenerate

    assign wb2rf_pipe.write_data[0] =
        wd0_jalr ? {12'b0, id2ex_pipe.pc[0] + 1}
        : result[0];
    assign wb2rf_pipe.write_data[1] =
        wd1_jalr ? {12'b0, id2ex_pipe.pc[1] + 1}
        : wd1_load ? load_data
        : result[1];

    // Redirect target (don't care when not mispredicting, as in the baseline)
    always_comb begin
        if (redirect[0]) begin
            wb2rf_pipe.next_pc = branch_target[0];
        end else if (redirect[1]) begin
            wb2rf_pipe.next_pc = branch_target[1];
        end else begin
            wb2rf_pipe.next_pc = 'x;
        end
    end
endmodule // stage_com
