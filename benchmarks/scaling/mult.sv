// W x W unsigned multiplier, synthesized at several widths for the scaling study.
// LC2K has no multiplier; full-scale processors do, and c6288 (a 16 x 16 multiplier) is
// where LUT-Lock placement made the SAT attack hard.
module scaled_mult #(
    parameter int W = 16
) (
    input  logic [W-1:0]   a,
    input  logic [W-1:0]   b,
    output logic [2*W-1:0] product
);
    assign product = a * b;
endmodule
