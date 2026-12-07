proc rec {e} {
 set h [sx_equation $e]
 if {![string match "*wave*" $h] && ![string match "*void_p" $h]} {puts "V\t$e\t$h";return}
 set p {};foreach point [sx_wave_to_list $h -out xy] {lappend p {*}$point}
 puts "W\t$e\t[join $p ,]"
}
set f [sx_open_sim_file_read stepresp.raw];sx_equation_precision 14
foreach e {{overshoot(v(out),0,1)} {overshoot(v(out),.2,1)} {overshoot(v(out),.2,.8)} {overshoot(v(out),20,80,1)}
 {overshoot(v(out),.2,.8,0,y,y,single,time,absolute)} {overshoot(v(out),.2,.8,0,y,y,single,time,percentage)}
 {overshoot(v(out),.2,.8,0,y,y,multiple,time,absolute)} {overshoot(v(out),.2,.8,0,y,y,multiple,idx,percentage)}
 {overshoot(v(out),1,.2)} {settling_t(v(out),0,9n,4)} {settling_t(v(out),2n,9n,4)}
 {settling_t(v(out),0,22n,4)} {settling_t(v(out),0,9n,4,9n)} {settling_t(v(out),2n,9n,4,9n,x,x,true)}
 {settling_t(v(out),.2,1,4,9n,y,y,false)} {settling_t(v(out),.2,1,4,24n,y,y,true,multiple,time)}
 {settling_t(v(out),.2,1,4,24n,y,y,false,multiple,cycle)} {settling_t(v(out),.2,1,4,24n,y,y,false,single)}} {rec $e}
set f [sx_open_sim_file_read timing.raw]
foreach e {{delay(v(c),v(d),.5,.5,1,1)} {delay(v(c),v(d),.5,.5,2,3)} {delay(v(c),v(d),.5,.5,-1,-1)}
 {delay(v(c),v(d),.5,.5,1,1,2n)} {delay(v(c),v(d),.5,.5,1,1,4n,0,0,time,24n,rise,rise)}
 {delay(v(c),v(d),.5,.5,1,1,4n,0,1n,time,24n,rise,rise)}
 {delay(v(c),v(d),.5,.5,1,2,0,0,0,time,24n,rise,fall)}
 {delay(v(c),v(d),.5,.5,1,1,0,0,0,time,24n,rise,rise,1,1,0,0,multiple,time)}
 {delay(v(c),v(d),.5,.5,1,1,0,0,0,time,24n,fall,fall,1,1,0,0,multiple,cycle)}
 {delay(v(c),v(d),.5,.5,1,1,0,0,0,time,24n,either,either,2,2,0,0,multiple,time)}} {rec $e}
exit
