Load pull across a resistance and reactance grid
.option post=2
.param rload=50 lload=1u
Vosc src 0 HB=1,0,1
Rsource src out 50
Vsense out probe 0
Rload probe reactive rload
Lload reactive cap lload
Cload cap 0 3.18309886184n
.hb tones=1meg nharms=3 sweep rload lin 5 10 160 sweep lload lin 5 1u 16u
.probe hb v(out) i(Vsense)
.end
