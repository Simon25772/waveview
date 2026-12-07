sx_equation_precision 14
foreach f {hb_noise.pn0 pn_scaled.pn0} {
 set h [sx_open_sim_file_read $f]
 set s [sx_first_wave $h]
 foreach op {dBc2V2 v2todBc} {
  set q [sx_equation "${op}($s)"];set p {}
  foreach point [sx_wave_to_list $q -out xy] {lappend p {*}$point}
  puts "W\t$f $op\t[join $p ,]"
 }
}
exit
