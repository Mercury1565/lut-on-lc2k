/////////////////////////////////////////////////////////////////////////
//                                                                     //
//   Modulename :  key_store.sv                                        //
//                                                                     //
//  Description :  LUT-Lock key storage. The key is split into two     //
//                 shares that reveal nothing on their own:            //
//                 - device share: random per chip, burned into the    //
//                   on-chip OTP in the trusted lab;                    //
//                 - blob = key XOR device share: kept in board flash   //
//                   and shifted in at every power-up.                  //
//                 The key itself never crosses a pin.                  //
//                                                                     //
//                 key_shift_en/key_si : shift a share in, MSB first    //
//                 otp_burn            : burn the shifted-in share into //
//                                       the OTP (works once per chip)  //
//                 key_load            : while reset is held, load      //
//                                       blob XOR OTP; otherwise reset  //
//                                       clears the key to 0            //
//                                                                     //
//                 The key register changes only during reset, stays 0 //
//                 while a share is shifted in, and takes the whole key //
//                 in one cycle.                                        //
//                                                                     //
/////////////////////////////////////////////////////////////////////////

module key_store #(
    parameter int KEY_BITS = 1
) (
    input  logic                clock,
    input  logic                reset,
    input  logic                key_shift_en,
    input  logic                key_si,
    input  logic                otp_burn,
    input  logic                key_load,
    output logic [KEY_BITS-1:0] key
);
    logic [KEY_BITS-1:0] share;
    logic [KEY_BITS-1:0] device_share;

    otp #(.BITS(KEY_BITS)) device_otp (
        .clock,
        .burn (otp_burn),
        .data (share),
        .bits (device_share)
    );

    always_ff @(posedge clock) begin
        if (key_shift_en) begin
            share <= KEY_BITS'({share, key_si});
        end
        if (reset) begin
            key <= key_load ? share ^ device_share : '0;
        end
    end
endmodule // key_store
