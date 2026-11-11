/////////////////////////////////////////////////////////////////////////
//                                                                     //
//   Modulename :  lut.sv                                              //
//                                                                     //
//  Description :  Blank N-input look-up table (LUT-Lock primitive).   //
//                 Its function is entirely set by cfg, which comes    //
//                 from the secret key; the fabricated netlist shows   //
//                 only "some N-input function" here.                  //
//                                                                     //
//  Bit order    :  out = cfg[{c,b,a}] with in = {c,b,a}; `a` (in[0])  //
//                 is the first pin of the gate the LUT replaced. The  //
//                 same order is used by tools/lutlock (truth_table,   //
//                 .bench writer) and the key file. Tested by          //
//                 `make pytest` (test_lut_bit_order_verilog).         //
//                                                                     //
/////////////////////////////////////////////////////////////////////////

module lut #(
    parameter int N = 2                 // number of inputs (2 or 3 in this project)
) (
    input  logic [N-1:0]      in,
    input  logic [(1<<N)-1:0] cfg,
    output logic              out
);
    assign out = cfg[in];
endmodule // lut
