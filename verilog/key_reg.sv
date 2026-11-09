/////////////////////////////////////////////////////////////////////////
//                                                                     //
//   Modulename :  key_reg.sv                                          //
//                                                                     //
//  Description :  LUT-Lock key register: a serial-in shift register   //
//                 programmed after fabrication (in the trusted lab)    //
//                 through two pins, key_shift_en and key_si.           //
//                                                                     //
//                 - Reset clears it to all zeros (an unprogrammed chip //
//                   = every LUT outputs 0). It never resets to the key;//
//                   the key is never a constant in the design.        //
//                 - Shifting has priority over reset, so the key can   //
//                   be loaded while the core is held in reset.         //
//                 - MSB first: after KEY_BITS shifts, the first bit    //
//                   shifted in is key[KEY_BITS-1].                     //
//                                                                     //
/////////////////////////////////////////////////////////////////////////

module key_reg #(
    parameter int KEY_BITS = 1
) (
    input  logic                clock,
    input  logic                reset,
    input  logic                key_shift_en,
    input  logic                key_si,
    output logic [KEY_BITS-1:0] key
);
    logic [KEY_BITS-1:0] shifted;
    generate
        if (KEY_BITS == 1) begin : one_bit
            assign shifted = key_si;
        end else begin : multi_bit
            assign shifted = {key[KEY_BITS-2:0], key_si};
        end
    endgenerate

    always_ff @(posedge clock) begin
        if (key_shift_en) begin
            key <= shifted;
        end else if (reset) begin
            key <= '0;
        end
    end
endmodule // key_reg
