set f [sx_open_sim_file_read noise.s2p]
sx_equation_precision 14
proc record {label e} {
 set group [sx_equation $e]
 foreach part {real imag} {
  set h [sx_equation "${part}($group)"];set i 0
  foreach curve [sx_wave_to_list $h -out xy] {
   incr i;set flat {}
   foreach k {0 45 90 180 270 end} {lappend flat {*}[lindex $curve $k]}
   puts "C\t$label $part $i\t[llength $curve]\t[join $flat ,]"
  }
 }
}
record noise_gain {rf('nc_gain',1e9,2,4,1)}
record noise_freq {rf('nc_freq',3,1e9,3e9,1e9)}
foreach op {real imag} {
 set h [sx_equation "${op}(rf('gmin'))"]
 set xy {}
 foreach point [sx_wave_to_list $h -out xy] {lappend xy {*}$point}
 puts "C\tgmin $op\t3\t[join $xy ,]"
}
exit
