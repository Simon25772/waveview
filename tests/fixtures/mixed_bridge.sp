* Simulate an RC response to the imported VCS VCD stimulus.
.include "digital_drive.inc"
.option post=1 accurate=1
R1 in out 1k
C1 out 0 1p
.tran 0.02n 8n
.probe tran v(in) v(out)
.end
