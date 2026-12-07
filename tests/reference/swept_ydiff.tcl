set f [sx_open_sim_file_read [file join [file dirname [info script]] steprc.tr0]]
set w [sx_next_wave [sx_next_wave [sx_first_wave $f]]]
sx_load_signal $w
set v [sx_new_wv];set p [sx_append_panel $v linear];set l [sx_append_line $p $w]
sx_update_wv $v
set m [sx_gmeas_ydiff $l -x 1n]
set r [sx_gmeas_vs_parm $m load -wv new]
set scan [sx_create_scan $r POINT];sx_scan_first $scan
set points {}
for {set j 0} {$j<3} {incr j} {
    lappend points [format "%g,%.5g" [sx_fetch_x $scan] [sx_fetch_real $scan]]
    sx_scan_next $scan
}
sx_free_scan $scan
puts "YDIFF [join $points |]"
flush stdout
