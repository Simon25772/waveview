Cubic amplifier with a sinusoidal drive stepped in dBm
.option post=2
.param pin_dbm=-30
V1 inp 0 HB='sqrt(.1*pwr(10,pin_dbm/10))',0,1
Eamp out 0 VOL='2*v(inp)-.22*v(inp)*v(inp)*v(inp)'
Rload out 0 50
.hb tones=1meg nharms=5 sweep pin_dbm lin 11 -30 20
.probe hb v(inp) v(out) i(Rload)
.end
