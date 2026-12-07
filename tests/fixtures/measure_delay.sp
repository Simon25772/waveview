* Authored delayed pulse pair for independent HSPICE .MEASURE comparisons.
.option post=2 measdgt=10 numdgt=10
.param mid=0.5
Vin in 0 pulse(0 1 1n 200p 200p 1n 3n)
Vout out 0 pulse(0 1 1.4n 200p 200p 1n 3n)
R1 in 0 2k
R2 out 0 2k
.tran 5p 10n
.probe tran v(in) v(out)
.measure tran edge2 when v(out)=mid rise=2
.meas tran delay trig v(in) val=mid rise=2
+ targ v(out) val=mid rise=2
.meas tran pwidth trig v(out) val=mid rise=2 targ v(out) val=mid fall=2
.meas tran neg_delay trig v(out) val=mid rise=1 targ v(in) val=mid rise=1
.meas tran lastfall when v(out)=0.5 fall=last
.meas tran aftertd when v(out)=0.5 td=5n cross=1
.meas tran atval find v(out) at=4.5n
.meas tran sample_edge find v(in) when v(out)=mid rise=2
.meas tran meanval avg v(out) from=2n to=8n
.meas tran rmsvalue rms v(out) from=2n to=8n
.meas tran charge_v integ v(out) from=2n to=8n
.meas tran maxval max v(out) from=2n to=8n
.meas tran minval min v(out) from=2n to=8n
.meas tran peakpeak pp v(out) from=2n to=8n
.meas tran scaled param='delay*1e9+meanval'
* additional explicit TD semantics
.meas tran inherited trig v(in) val=.5 td=4n rise=1 targ v(out) val=.5 rise=1
.meas tran reltd trig v(in) val=.5 rise=2 targ v(out) val=.5 td=trig rise=1
.end
