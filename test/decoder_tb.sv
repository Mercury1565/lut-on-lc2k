/////////////////////////////////////////////////////////////////////////
//                                                                     //
//   Modulename :  decoder_tb.sv                                       //
//                                                                     //
//  Description :  Exhaustive check of decoder.sv over all 16 opcode   //
//                 values against the per-opcode lists used by the     //
//                 ORIGINAL (baseline) stage_id.sv / stage_com.sv.     //
//                 This truth table is the reference the LUT-Lock      //
//                 tool must reproduce. Run with `make test-decoder`.  //
//                                                                     //
/////////////////////////////////////////////////////////////////////////

`include "sys_defs.svh"

module decoder_tb;
    LC2K_OPCODE opcode;
    CTRL        ctrl;
    decoder dut (.opcode, .ctrl);

    // Reference: the original expressions, written against raw opcode values
    function automatic CTRL ref_ctrl(logic [3:0] op);
        CTRL c;
        logic regB_is_dest, reads_2_regs, dest_is_dest;
        // stage_id.sv (baseline) lines 51-69
        regB_is_dest = (op == 4'h2 || op == 4'h5 || op == 4'h8);                 // LW JALR ADDI
        reads_2_regs = (op == 4'h0 || op == 4'h1 || op == 4'h3 || op == 4'h4 || op == 4'h9); // ADD NOR SW BEQ NAND
        dest_is_dest = reads_2_regs && op != 4'h3 && op != 4'h4;
        c.reads_regA   = reads_2_regs || regB_is_dest;
        c.reads_regB   = reads_2_regs;
        c.dest_is_regB = regB_is_dest;
        c.writes_reg   = dest_is_dest || regB_is_dest;
        c.is_load      = (op == 4'h2);
        c.is_store     = (op == 4'h3);
        c.is_beq       = (op == 4'h4);
        c.is_jalr      = (op == 4'h5);
        c.is_halt      = (op == 4'h6);
        // stage_com.sv (baseline): illegal = opcode > NAND
        c.is_illegal   = (op > 4'h9);
        // stage_com.sv (baseline) alu case
        c.alu_op       = (op == 4'h0) ? ALU_ADD : (op == 4'h1) ? ALU_NOR
                       : (op == 4'h9) ? ALU_NAND : ALU_ADDOFF;
        return c;
    endfunction

    // COM's write-enable list must equal ID's "writes a register" set
    function automatic logic ref_wr_en(logic [3:0] op);
        return op == 4'h0 || op == 4'h1 || op == 4'h2 || op == 4'h5 || op == 4'h8 || op == 4'h9;
    endfunction

    int errors = 0;
    initial begin
        for (int op = 0; op < 16; op++) begin
            opcode = LC2K_OPCODE'(op);
            #1;
            if (ctrl !== ref_ctrl(op[3:0]) || ctrl.writes_reg !== ref_wr_en(op[3:0])) begin
                $display("FAIL opcode %h: got %b expected %b", op, ctrl, ref_ctrl(op[3:0]));
                errors++;
            end else begin
                $display("ok   opcode %h -> %b", op, ctrl);
            end
        end
        if (errors == 0) $display("@@@ decoder_tb PASSED: 16/16 opcodes");
        else             $display("@@@ decoder_tb FAILED: %0d/16 opcodes wrong", errors);
        $finish;
    end
endmodule
