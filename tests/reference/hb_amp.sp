Cubic RF amplifier power sweep at one megahertz
.option post=2
.param drive=10m
V1 inp 0 DC=0 HB='drive',0,1
Esignal out 0 VOL='2*v(inp)-0.22*v(inp)*v(inp)*v(inp)'
Rout out 0 50
.hb tones=1meg nharms=5 sweep drive lin 8 10m 1
.probe hb v(inp) v(out)
.end
