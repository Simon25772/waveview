Noise of a resistor near one-megahertz LO drive
.option post=2
Vosc src 0 HB=.2,0,1
Rsrc src out 100
Rload out 0 50
Cload out 0 1p
.hb tones=1meg nharms=5
.hbnoise v(out) Rsrc lin 11 100 10k
.probe hb v(out)
.end
