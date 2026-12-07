set f [sx_open_sim_file_read [file join [file dirname [info script]] timing.raw]]
set a [sx_first_wave $f];set b [sx_next_wave $a];sx_load_signal [list $a $b]
set v [sx_new_wv];set p [sx_new_panel linear 1:1]
set aa [sx_append_line $p $a];set bb [sx_append_line $p $b];sx_update_wv $v
set m [sx_gmeas_delay $aa -refline $bb -x1 1n -x2 1n -y1 .5 -y2 .5 -trigger rise -reftrigger same]
sx_gmeas_vs_x $m -wv new
set pp [sx_first_panel [sx_current_wv]]
set w [sx_get_wave [sx_first_line $pp]]
set sc [sx_create_scan $w POINT];sx_scan_first $sc
set entries {}
for {set j 0} {$j<3} {incr j} {
    lappend entries [format "%.5g,%.5g" [sx_fetch_x $sc] [sx_fetch_real $sc]]
    sx_scan_next $sc
}
sx_free_scan $sc
puts "GRAPH [sx_get_name $w] [join $entries |]"
sx_current_wv $v
set m [sx_gmeas_length $aa]
set ok [regexp {LEN:0$} [sx_query_gmeas $m]]
puts "GRAPH zero-length $ok"
flush stdout
