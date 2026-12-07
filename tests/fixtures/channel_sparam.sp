* Waveform Studio RLC / lossless line S-parameter validation
.option post=2 numdgt=10
.param rs=12 cpad=1.5p lser=2n
P1 input 0 PORT=1 Z0=50
P2 output 0 PORT=2 Z0=50
Xpk input link package r=rs c=cpad l=lser
Tpcb link 0 output 0 Z0=63 TD=225p
.subckt package a b r=10 c=1p l=1n
Rlead a m r
Cpad m 0 c
Llead m b l
.ends
.ac dec 4 1meg 10g
.lin sparcalc=1 format=touchstone dataformat=ri filename=channel_sparam
.end
