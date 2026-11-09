/////////////////////////////////////////////////////////////////////////
//                                                                     //
//   Modulename :  alu.sv                                              //
//                                                                     //
//  Description :  ALU datapath (moved out of stage_com.sv). The       //
//                 operation is selected by CTRL.alu_op from the       //
//                 decoder; the ALU never sees the opcode.             //
//                                                                     //
/////////////////////////////////////////////////////////////////////////

`include "sys_defs.svh"

// This module is purely combinational
module alu (
    input ALU_OP      alu_op,
    input WORD        valA,
    input WORD        valB,
    input ADDR        offset,
    output logic      eq,
    output WORD       result
);

    assign eq = valA == valB;
    always_comb begin
        case (alu_op)
            ALU_ADD:    result = valA + valB;
            ALU_NOR:    result = ~(valA | valB);
            ALU_NAND:   result = ~(valA & valB);
            default:    result = valA + signed'(offset);   // ALU_ADDOFF
        endcase
    end
endmodule // alu
