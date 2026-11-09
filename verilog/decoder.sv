/////////////////////////////////////////////////////////////////////////
//                                                                     //
//   Modulename :  decoder.sv                                          //
//                                                                     //
//  Description :  LC2K opcode -> CTRL bundle. The ONLY place in the   //
//                 design that interprets opcodes (`make check-ctrl`). //
//                 Purely combinational; a LUT-Lock target ("the       //
//                 instruction decoder" / "ALU control").              //
//                                                                     //
/////////////////////////////////////////////////////////////////////////

`include "sys_defs.svh"

module decoder (
    input  LC2K_OPCODE opcode,
    output CTRL        ctrl
);
    always_comb begin
        ctrl        = '0;
        ctrl.alu_op = ALU_ADDOFF;
        case (opcode)
            LC2K_ADD: begin
                ctrl.reads_regA = 1'b1; ctrl.reads_regB = 1'b1; ctrl.writes_reg = 1'b1;
                ctrl.alu_op     = ALU_ADD;
            end
            LC2K_NOR: begin
                ctrl.reads_regA = 1'b1; ctrl.reads_regB = 1'b1; ctrl.writes_reg = 1'b1;
                ctrl.alu_op     = ALU_NOR;
            end
            LC2K_NAND: begin
                ctrl.reads_regA = 1'b1; ctrl.reads_regB = 1'b1; ctrl.writes_reg = 1'b1;
                ctrl.alu_op     = ALU_NAND;
            end
            LC2K_LW: begin
                ctrl.reads_regA = 1'b1; ctrl.writes_reg = 1'b1; ctrl.dest_is_regB = 1'b1;
                ctrl.is_load    = 1'b1;
            end
            LC2K_SW: begin
                ctrl.reads_regA = 1'b1; ctrl.reads_regB = 1'b1;
                ctrl.is_store   = 1'b1;
            end
            LC2K_BEQ: begin
                ctrl.reads_regA = 1'b1; ctrl.reads_regB = 1'b1;
                ctrl.is_beq     = 1'b1;
            end
            LC2K_JALR: begin
                ctrl.reads_regA = 1'b1; ctrl.writes_reg = 1'b1; ctrl.dest_is_regB = 1'b1;
                ctrl.is_jalr    = 1'b1;
            end
            LC2K_ADDI: begin
                ctrl.reads_regA = 1'b1; ctrl.writes_reg = 1'b1; ctrl.dest_is_regB = 1'b1;
            end
            LC2K_HALT: ctrl.is_halt = 1'b1;
            LC2K_NOOP: ;
            default:   ctrl.is_illegal = 1'b1;  // opcodes 0xA-0xF
        endcase
    end
endmodule // decoder
