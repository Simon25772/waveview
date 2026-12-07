* Waveform Studio authored passive networks for native HSPICE comparisons
.option post=2 measdgt=10
.param base=500
.subckt Rpath a b factor=1
R1 a n 'base*factor'
R2 n b '2*base*factor'
R3 a b '3*base*factor'
.ends
.subckt Cpath a b
C1 a n 2p
C2 n b 6p
C3 a b 3p
.ends
VsR res 0 dc 1 ac 1
Xr res 0 Rpath factor=2
VsC cap 0 dc 0 ac 1
Xc cap 0 Cpath
VsM mix 0 dc 1 ac 1
Rma mix n 1k
Rmb n 0 2k
Rmc mix 0 3k
Cma mix n 2p
Cmb n 0 6p
Cmc mix 0 3p
.dc VsR 0.9 1.1 0.1
.ac lin 3 9meg 11meg
.meas dc rin_i find i(VsR) at=1
.meas ac capac_i find ii(VsC) at=10meg
.meas ac mixed_r find ir(VsM) at=10meg
.meas ac mixed_i find ii(VsM) at=10meg
.end
