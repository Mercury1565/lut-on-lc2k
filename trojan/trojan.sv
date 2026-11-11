/////////////////////////////////////////////////////////////////////////
//                                                                     //
//   Modulename :  trojan.sv                                           //
//                                                                     //
//  Description :  Phase 5 Trojan study (walkthrough §6.5). NOT part   //
//                 of the design: lives outside verilog/ so no normal  //
//                 build, synthesis, lint or check-ctrl ever sees it.  //
//                 cpu.sv splices it into the commit path only when    //
//                 TROJAN is defined (`make trojan`).                  //
//                                                                     //
//   TROJAN_T1   targeted, rare trigger, built on the DECODER OUTPUT   //
//               (the net a foundry must find in the netlist): slot 0  //
//               commits a nand with regA == regB == 7 -> flip bit 0   //
//               of its write data.                                    //
//   TROJAN_T1B  the same Trojan built on the RAW opcode bits carried  //
//               down the pipe (its own comparator): the bypass of     //
//               the locked decoder (threat model §2.4).               //
//   TROJAN_T2   time bomb: after 2^16 committed BEQs, force HALTED.   //
//                                                                     //
/////////////////////////////////////////////////////////////////////////

`include "sys_defs.svh"

module trojan (
    input clock,
    input reset,
    input  ID_PACKET  id2ex_pipe,   // the instructions now in COM
    input  COM_PACKET wb2rf_in,     // stage_com's real output
    output COM_PACKET wb2rf_out     // what the rest of the CPU sees
);
    logic t1_fire, t2_fire;
    logic slot0_r77;
    assign slot0_r77 = id2ex_pipe.valid[0]
        && id2ex_pipe.regA[0] == 4'd7 && id2ex_pipe.regB[0] == 4'd7;

`ifdef TROJAN_T1
    assign t1_fire = slot0_r77 && id2ex_pipe.ctrl[0].alu_op == ALU_NAND;     // decoder output
`elsif TROJAN_T1B
    assign t1_fire = slot0_r77 && id2ex_pipe.opcode[0] == LC2K_NAND;         // raw bits
`else
    assign t1_fire = 1'b0;
`endif

`ifdef TROJAN_T2
    logic [16:0] beqs;   // saturates once bit 16 (= 2^16 BEQs) is set
    always_ff @(posedge clock) begin
        if (reset) begin
            beqs <= '0;
        end else if (!beqs[16]) begin
            beqs <= beqs + 17'(wb2rf_in.valid[0] && id2ex_pipe.ctrl[0].is_beq)
                         + 17'(wb2rf_in.valid[1] && id2ex_pipe.ctrl[1].is_beq);
        end
    end
    assign t2_fire = beqs[16];
`else
    assign t2_fire = 1'b0;
`endif

    always_comb begin
        wb2rf_out = wb2rf_in;
        if (t1_fire) begin
            wb2rf_out.write_data[0][0] = ~wb2rf_in.write_data[0][0];
        end
        if (t2_fire) begin
            wb2rf_out.error_status = HALTED;
        end
    end
endmodule // trojan
