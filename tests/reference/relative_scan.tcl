set f [sx_open_sim_file_read curves.raw]
set w [sx_first_wave $f]
set s [sx_create_scan $w POINT]
proc loc {s} {return [format %.8g [sx_fetch_x $s]]}
puts "CHECK start [loc $s]"
foreach i {1 1 2 -1 0} {puts "CHECK jump $i [sx_scan_jump $s $i] [loc $s]"}
puts "CHECK first [sx_scan_first $s] [loc $s]"
puts "CHECK next [sx_scan_jump $s 1] [loc $s]"
sx_release $s
puts "CHECK released [sx_is_obj $s] [loc $s]"
puts "CHECK next2 [sx_scan_next $s] [loc $s]"
exit
