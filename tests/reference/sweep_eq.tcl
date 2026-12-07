set f [sx_open_sim_file_read [sx_get_cmd_arg]]
puts "CHECK params [sx_get_sweep_parameters $f] [sx_get_sweep_conditions $f]"
puts "CHECK names [join [sx_wdf_info $f -waveforms] ,]"
proc show {expr} {
 if {[catch {sx_equation $expr} obj] || $obj eq ""} {puts "BAD $expr <$obj>";return}
 if {[string is double -strict $obj]} {puts "S $expr $obj";return}
 set out {}
 foreach pair [sx_wave_to_list $obj -out xy] {lappend out [format "%.6g/%.6g" {*}$pair]}
 puts "W $expr [join $out ,]"
}
foreach expr {{sweepavg(v(out))} {sweepmax(v(out))} {sweepmin(v(out))} {trace(v(out),"loadval=1000")} {trace(v(out),"loadval=2k")} {swapsweep(v(out),'loadval',1)} {parametric(ymax(v(out)),'loadval')} {yvsi(trace(v(out),"loadval=500"))}} {show $expr}
exit
