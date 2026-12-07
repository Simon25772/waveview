* Authored resistor degradation scenarios. The parameter is elapsed years.
.option post=1 accurate=1
.param age=0
Vin in 0 DC 1
Raging in out '1000*(1+age*0.02)'
Rload out 0 1000
.tran .2n 4n sweep age poi 3 0 1 5
.probe tran v(out)
.end
