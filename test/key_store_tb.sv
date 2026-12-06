/////////////////////////////////////////////////////////////////////////
//                                                                     //
//   Modulename :  key_store_tb.sv                                     //
//                                                                     //
//  Description :  Self-checking test of key_store.sv (OTP share +     //
//                 board blob). Run with `make test-key-store`.        //
//                                                                     //
/////////////////////////////////////////////////////////////////////////

module key_store_tb;
    localparam int BITS = 48;

    logic            clock = 1'b0;
    logic            reset = 1'b1;
    logic            key_shift_en = 1'b0;
    logic            key_si = 1'b0;
    logic            otp_burn = 1'b0;
    logic            key_load = 1'b0;
    logic [BITS-1:0] key;

    key_store #(.KEY_BITS(BITS)) dut (.*);

    always #5 clock = ~clock;

    int checks = 0, errors = 0;

    task automatic check(string what, logic passed);
        checks++;
        if (passed === 1'b1) begin
            $display("ok   %s", what);
        end else begin
            errors++;
            $display("FAIL %s", what);
        end
    endtask

    // Inputs change 1 time unit after a rising edge.
    task automatic step();
        @(posedge clock);
        #1;
    endtask

    function automatic logic [BITS-1:0] random_share();
        return BITS'({$urandom, $urandom});
    endfunction

    // Shift a share in MSB first. key_was_zero: the key read 0 after every shift.
    task automatic shift_in(logic [BITS-1:0] share, output logic key_was_zero);
        key_was_zero = 1'b1;
        key_shift_en = 1'b1;
        for (int i = BITS-1; i >= 0; i--) begin
            key_si = share[i];
            step();
            key_was_zero &= (key == '0);
        end
        key_shift_en = 1'b0;
    endtask

    task automatic pulse(ref logic signal);
        signal = 1'b1;
        step();
        signal = 1'b0;
    endtask

    logic [BITS-1:0] secret, device_share, blob;
    logic            key_was_zero;

    initial begin
        step();
        check("unprogrammed chip: key is 0", key == '0);

        blob = random_share();
        shift_in(blob, key_was_zero);
        check("key stays 0 while a share shifts in", key_was_zero);
        pulse(key_load);
        check("blank OTP: key = blob", key == blob);
        step();
        check("reset without key_load clears the key", key == '0);

        secret       = random_share();
        device_share = random_share();
        blob         = secret ^ device_share;
        shift_in(device_share, key_was_zero);
        pulse(otp_burn);
        check("burning the OTP does not load a key", key == '0);
        shift_in(blob, key_was_zero);
        pulse(key_load);
        check("programmed chip: key = blob XOR device share", key == secret);

        shift_in(random_share(), key_was_zero);
        pulse(otp_burn);
        shift_in(blob, key_was_zero);
        pulse(key_load);
        check("the OTP can be burned only once", key == secret);

        reset = 1'b0;
        step();
        shift_in(random_share(), key_was_zero);
        pulse(key_load);
        check("outside reset the key cannot be changed", key == secret);

        if (errors == 0) $display("@@@ key_store_tb PASSED: %0d/%0d checks", checks, checks);
        else             $display("@@@ key_store_tb FAILED: %0d/%0d checks wrong", errors, checks);
        $finish;
    end
endmodule
