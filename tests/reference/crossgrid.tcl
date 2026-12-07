sx_open_sim_file_read ramp.raw
sx_open_sim_file_read curves.raw
foreach expr {{'0|v(out)'+'1|v(t)'} {'1|v(t)'+'0|v(out)'} {clip('0|v(out)',1n,2n)+'1|v(t)'}} {
 set w [sx_equation $expr]
 set ps {}
 foreach pair [sx_wave_to_list $w -out xy] {lappend ps [format "%.8g/%.8g" {*}$pair]}
 puts "CHECK $expr [join $ps ,]"
}
exit
