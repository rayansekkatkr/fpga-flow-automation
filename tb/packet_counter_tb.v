// Self-checking testbench: prints "TEST PASSED" or "TEST FAILED".
// The flow tool reads that line to decide the simulation result.
`timescale 1ns/1fs

module packet_counter_tb #(parameter real CLOCK_PERIOD_NS = 10.0);

    reg clk = 0;
    reg rst_n = 0;
    reg clear = 0;
    reg in_valid = 0;
    reg in_last = 0;
    reg in_error = 0;

    wire [31:0] pkt_count;
    wire [31:0] beat_count;
    wire [15:0] err_count;

    integer errors = 0;

    packet_counter dut (
        .clk(clk), .rst_n(rst_n), .clear(clear),
        .in_valid(in_valid), .in_last(in_last), .in_error(in_error),
        .pkt_count(pkt_count), .beat_count(beat_count), .err_count(err_count)
    );

    always #(CLOCK_PERIOD_NS / 2.0) clk = ~clk;

    initial begin : measure_clock
        realtime first_edge;
        @(posedge clk);
        first_edge = $realtime;
        @(posedge clk);
        $display("Clock period: %0.3f ns", $realtime - first_edge);
    end

    // Send one packet of `beats` beats, with a one-cycle gap afterwards.
    task send_packet(input integer beats, input bad);
        integer i;
        begin
            for (i = 0; i < beats; i = i + 1) begin
                @(negedge clk);
                in_valid = 1;
                in_last  = (i == beats - 1);
                in_error = (i == beats - 1) ? bad : 1'b0;
            end
            @(negedge clk);
            in_valid = 0; in_last = 0; in_error = 0;
        end
    endtask

    task check(input [31:0] exp_pkt, input [31:0] exp_beat, input [15:0] exp_err);
        begin
            @(negedge clk);
            if (pkt_count !== exp_pkt || beat_count !== exp_beat || err_count !== exp_err) begin
                $display("MISMATCH: pkt=%0d (exp %0d) beat=%0d (exp %0d) err=%0d (exp %0d)",
                         pkt_count, exp_pkt, beat_count, exp_beat, err_count, exp_err);
                errors = errors + 1;
            end
        end
    endtask

    initial begin
        repeat (3) @(negedge clk);
        rst_n = 1;

        check(0, 0, 0);                 // after reset
        send_packet(4, 0);
        send_packet(1, 0);
        send_packet(3, 1);              // bad packet
        check(2, 8, 1);

        @(negedge clk) in_valid = 0;    // idle cycles must not count
        repeat (5) @(negedge clk);
        check(2, 8, 1);

        @(negedge clk) clear = 1;       // synchronous clear
        @(negedge clk) clear = 0;
        check(0, 0, 0);

        send_packet(2, 0);
        check(1, 2, 0);

        if (errors == 0) $display("TEST PASSED");
        else             $display("TEST FAILED (%0d errors)", errors);
        $finish;
    end

    initial begin
        #(10000 * CLOCK_PERIOD_NS);
        $display("TEST FAILED (timeout)");
        $finish;
    end

endmodule
