/////////////////////////////////////////////////////////////////////////
//                                                                     //
//   Modulename :  ctrl_com.sv                                         //
//                                                                     //
//  Description :  Commit-stage control: branch resolution (mispredict //
//                 and redirect select), memory command, load          //
//                 completion, commit valids, register write enables,  //
//                 write-data selects and the exception status.        //
//                 Purely combinational; a LUT-Lock target ("branch    //
//                 logic"). Moved unchanged (cycle-exact) out of       //
//                 stage_com.sv; driven only by CTRL bits.             //
//                                                                     //
/////////////////////////////////////////////////////////////////////////

`include "sys_defs.svh"

module ctrl_com (
    input  CTRL  [1:0] ctrl,
    input  logic [1:0] valid,
    input  logic [1:0] pred_taken,
    input  logic [1:0] eq,             // valA == valB per slot (from the ALUs)
    input  logic       mem_valid,      // mem2proc_valid[0]
    input  logic       addr_match,     // mem2proc_addr[0] == ls2mem_addr
    input  logic       addr_fault,     // slot-1 address has bits [31:20] set
    // LUT-Lock key slice. Unused by this RTL; the locked netlist that replaces
    // this module in locked builds programs its LUTs from it.
    /* verilator lint_off UNUSEDSIGNAL */
    input  logic [`KEY_COM_BITS-1:0] key,
    /* verilator lint_on UNUSEDSIGNAL */

    output MEM_COMMAND ls2mem_command,
    output logic       load_complete,
    output logic [2:0] commit_valid,
    output logic [1:0] wr_en,
    output logic       wd0_jalr,       // write_data[0] = pc+1 (else ALU result)
    output logic       wd1_jalr,       // write_data[1] = pc+1 ...
    output logic       wd1_load,       // ... else load data (else ALU result)
    output logic       mispredict,     // redirect fetch this cycle
    output logic [1:0] redirect,       // which slot's branch target (one-hot, slot 0 wins)
    output EXCEPTION_CODE error_status
);

    logic [1:0] slot_mispredict;

    genvar i;
    generate
    for (i = 0; i <= 1; ++i) begin : branch_determine
        assign slot_mispredict[i] = valid[i]
            && (ctrl[i].is_jalr
                || (ctrl[i].is_beq && (pred_taken[i] != eq[i])));
    end
    endgenerate

    // Memory (LS unit is slot 1)
    assign ls2mem_command
        = (valid[1] && ctrl[1].is_load)  ? MEM_LOAD
        : (valid[1] && ctrl[1].is_store) ? MEM_STORE
        : MEM_NONE;

    assign load_complete = !valid[1] || !ctrl[1].is_load
        || (valid[1] && ctrl[1].is_load && mem_valid && addr_match);

    // Don't commit if waiting on load
    // BEQ in slot 0 only invalidates i1 if it's not a memory op
    assign commit_valid[0] = load_complete && valid[0];
    assign commit_valid[1] = load_complete && valid[1] &&
        (ctrl[1].is_load || ctrl[1].is_store || !slot_mispredict[0]);
    assign commit_valid[2] = `FALSE;

    always_comb begin
        if (ls2mem_command != MEM_NONE && addr_fault) begin
            error_status = MEM_ACCESS_FAULT;
        end else if ((valid[0] && ctrl[0].is_illegal)
                || (valid[1] && ctrl[1].is_illegal)) begin
            error_status = ILLEGAL_INST;
        end else if (load_complete && ((valid[0] && ctrl[0].is_halt)
                || (valid[1] && !slot_mispredict[0] && ctrl[1].is_halt))) begin
            error_status = HALTED;
        end else begin
            error_status = NO_ERROR;
        end
    end

    // Write back
    assign wr_en[0] = commit_valid[0] && ctrl[0].writes_reg;
    assign wr_en[1] = commit_valid[1] && ctrl[1].writes_reg;
    assign wd0_jalr = ctrl[0].is_jalr;
    assign wd1_jalr = ctrl[1].is_jalr;
    assign wd1_load = ctrl[1].is_load;

    // Redirect: the oldest committing mispredicted branch wins
    assign redirect[0] = commit_valid[0] && slot_mispredict[0];
    assign redirect[1] = !redirect[0] && commit_valid[1] && slot_mispredict[1];
    assign mispredict  = redirect[0] || redirect[1];
endmodule // ctrl_com
