* Input stimuli for waveform inspection
Vdata in 0 PWL(0 0 1n 0 2n 1 3n .5)
Vclk clk 0 PULSE(0 1 1n .1n .1n .8n 2n)
Idc 0 out DC .001
Rsrc in out 1000
Rclk clk 0 100k
.measure tran avg_in avg v(in) from=0 to=3n
.tran .1n 5n
.end
