* Waveform Studio single-ended channel
.option post=2 numdgt=12 measdgt=10 accurate=1
.option delmax=3.90625e-12
VIN input 0 PWL(
+ 0 0
+ 5e-10 0
+ 5.625e-10 1
+ 1e-09 1
+ 1.0625e-09 0
+ 1.5e-09 0
+ 1.5625e-09 1
+ 2.5e-09 1
+ 2.5625e-09 0
+ 3e-09 0
+ 3.0625e-09 1
+ 3.5e-09 1
+ 3.5625e-09 0
+ 4e-09 0
+ )
Rsource input drv 50
R1 drv n1 4
C1 n1 0 0.5p
R2 n1 n2 25
C2 n2 0 2p
R3 n2 n3 4
C3 n3 0 0.5p
Rload n3 0 1000
.tran 3.90625e-12 4e-09
.probe tran v(input) v(n1) v(n2) v(n3)
.meas tran s0 find v(n3) at=0.625n
.meas tran s1 find v(n3) at=0.75n
.meas tran s2 find v(n3) at=1.125n
.meas tran s3 find v(n3) at=2.0n
.meas tran s4 find v(n3) at=2.6n
.meas tran s5 find v(n3) at=3.4n
.end
