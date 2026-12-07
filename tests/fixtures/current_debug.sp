* authored branch-current reference
.option post=2 numdgt=12
Vsrc in 0 PWL(0 0 1n 2 2n 2)
R1 in tap 1k
R2 tap 0 1k
C1 tap 0 1p
.tran 5p 2n
.probe tran v(in) v(tap) i(r1) i(r2) i(c1)
.meas tran rin find i(r1) at=1.5n
.meas tran rout find i(r2) at=1.5n
.meas tran cap find i(c1) at=1.5n
.end
