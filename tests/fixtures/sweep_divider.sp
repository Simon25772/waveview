* Waveform Studio authored conditional sweep reference
.option post=1 accurate=1
.param loadval=1000
Vin in 0 dc 1
Rupper in out 1k
Rlower out 0 'loadval'
.dc Vin 0 2 0.5 sweep loadval poi 3 500 1000 2000
.probe dc v(in) v(out)
.end
