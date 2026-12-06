/////////////////////////////////////////////////////////////////////////
//                                                                     //
//   Modulename :  otp.sv                                              //
//                                                                     //
//  Description :  Model of a one-time-programmable (antifuse) array   //
//                 holding this chip's device share of the LUT-Lock    //
//                 key. In silicon this is a hard macro.                //
//                                                                     //
//                 - Blank fuses read 0.                               //
//                 - burn writes `data` once; later burns are ignored. //
//                 - Non-volatile: reset does not clear it.            //
//                 - No read-out port: the bits only reach key_store.  //
//                                                                     //
/////////////////////////////////////////////////////////////////////////

module otp #(
    parameter int BITS = 1
) (
    input  logic            clock,
    input  logic            burn,
    input  logic [BITS-1:0] data,
    output logic [BITS-1:0] bits
);
    // Blank state of a non-volatile array: an initial value, not a reset.
    /* verilator lint_off PROCASSINIT */
    logic [BITS-1:0] fuses      = '0;
    logic            programmed = 1'b0;
    /* verilator lint_on PROCASSINIT */

    always_ff @(posedge clock) begin
        if (burn && !programmed) begin
            fuses      <= data;
            programmed <= 1'b1;
        end
    end

    assign bits = fuses;
endmodule // otp
