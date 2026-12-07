set f [sx_open_sim_file_read [sx_get_cmd_arg]]
puts "CHECK catalog [join [sx_wdf_info $f -waveforms] ,]"
set lane [sx_find_wave_in_file $f {top/lane[2:0]}]
sx_load_signal $lane
foreach style {{<#>} {_#_}} {
 sx_export_bus_index_style $style
 sx_export_pwl bus-out.sp $lane
 set fd [open bus-out.sp]
 set active 0
 foreach line [split [read $fd] "\n"] {
  if {[regexp {^V(\S+)\s} $line -> net]} {puts "CHECK bit $net"; set active 1}
  if {$active && [string match "+*" $line]} {
    set numbers [regexp -all -inline {[-+]?[0-9]+\.[0-9]+[Ee][-+]?[0-9]+} $line]
    foreach {x y} $numbers {puts [format "CHECK point %.5g %.5g" $x $y]}
  }
 }
 close $fd
}
exit
