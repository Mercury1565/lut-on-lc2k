// W-bit version of the LC2K ALU (verilog/alu.sv): add, nor, nand, add an offset, and the
// equality test used for branches. Synthesized at several widths for the scaling study.
module scaled_alu #(
    parameter int W = 32
) (
    input  logic [1:0]   op,
    input  logic [W-1:0] a,
    input  logic [W-1:0] b,
    input  logic [W-1:0] offset,
    output logic         eq,
    output logic [W-1:0] result
);
    assign eq = a == b;
    always_comb begin
        case (op)
            2'd0:    result = a + b;
            2'd1:    result = ~(a | b);
            2'd2:    result = ~(a & b);
            default: result = a + offset;
        endcase
    end
endmodule
