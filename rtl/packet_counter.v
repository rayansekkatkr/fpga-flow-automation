// Network packet statistics counter.
//
// Watches a simple streaming interface (valid / last / error, AXI-Stream style)
// and keeps three counters a driver could read over a register bus:
//   pkt_count  - packets that ended without error
//   beat_count - data beats seen (one beat = one bus word)
//   err_count  - packets that ended with the error flag set
//
// Synchronous active-low reset, synchronous clear.

module packet_counter #(
    parameter CNT_WIDTH = 32,
    parameter ERR_WIDTH = 16
) (
    input  wire                 clk,
    input  wire                 rst_n,
    input  wire                 clear,       // zero all counters
    input  wire                 in_valid,    // a data beat is present
    input  wire                 in_last,     // this beat ends the packet
    input  wire                 in_error,    // packet is bad (checked on last beat)
    output reg  [CNT_WIDTH-1:0] pkt_count,
    output reg  [CNT_WIDTH-1:0] beat_count,
    output reg  [ERR_WIDTH-1:0] err_count
);

    wire end_of_packet = in_valid & in_last;

    always @(posedge clk) begin
        if (!rst_n || clear) begin
            pkt_count  <= {CNT_WIDTH{1'b0}};
            beat_count <= {CNT_WIDTH{1'b0}};
            err_count  <= {ERR_WIDTH{1'b0}};
        end else begin
            if (in_valid)
                beat_count <= beat_count + 1'b1;

            if (end_of_packet) begin
                if (in_error)
                    err_count <= err_count + 1'b1;
                else
                    pkt_count <= pkt_count + 1'b1;
            end
        end
    end

endmodule
