`timescale 1ns/1ps
module toggle;
reg drive=0;
initial begin
  $dumpfile("mixed_bridge.vcd");
  $dumpvars(0, toggle);
  #1 drive=1;
  #3 drive=0;
  #4 $finish;
end
endmodule
