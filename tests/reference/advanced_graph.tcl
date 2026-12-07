proc record {tag args} {puts "ADV $tag [join $args |]"}
set f [sx_open_sim_file_read [file join [file dirname [info script]] power-linear.raw]]
set a [sx_first_wave $f];set b [sx_next_wave $a];set c [sx_next_wave $b];set i [sx_next_wave $c]
sx_load_signal [list $a $b $c $i]
set v [sx_new_wv];set p [sx_new_panel linear 1:1]
foreach w [list $a $b $c $i] name {aa bb cc ii} {set $name [sx_append_line $p $w]}
sx_update_wv $v
foreach spec [list [list ip2 -refline $bb] [list ipn -refline $bb -termorder 2] [list ipn -refline $cc -termorder 4] [list ip3_sfdr -refline $cc] [list ip3_sfdr -refline $cc -sfdr -nf 5 -bw 1e6 -snr 10] [list ip3_sfdr -refline $cc -sfdr -useintegnf -inf -114 -snr 10] {p1db} {dbcp -gaindec 2}] {
    set op [lindex $spec 0];set args [lrange $spec 1 end];set pos [lsearch -exact $args -refline];if {$pos>=0} {set args [linsert $args 2 -x 2]} else {lappend args -x 2};set m [sx_gmeas_$op $aa {*}$args]
    record $op [sx_query_gmeas $m]
}
sx_set_x_ranges $p 2 11
sx_set_x_full_range $p 0 40
sx_set_y_full_range $p -5 99
record full [sx_get_x_full_range $p] [sx_get_x_range $p] [sx_get_y_full_range $p] [sx_get_y_range $p]
sx_set_x_ranges $p 2 9
sx_set_y_ranges $p 3 16
sx_toggle_right_axis $p show
record axes [sx_get_x_range $p] [sx_get_y_range $p] [sx_set_y2axis_label $p Current] [sx_set_y2axis_label $p]
set f [sx_open_sim_file_read [file join [file dirname [info script]] timing.raw]]
set a [sx_first_wave $f];set b [sx_next_wave $a]
sx_load_signal [list $a $b]
set v [sx_new_wv];set p [sx_new_panel linear 1:1]
set aa [sx_append_line $p $a];set bb [sx_append_line $p $b]
sx_update_wv $v
foreach from [list $aa $bb] to [list $bb $aa] {
    foreach trig {rise fall} {
        set m [sx_gmeas_delay $from -refline $to -x1 1n -x2 1n -y1 .5 -y2 .5 -trigger $trig -reftrigger same]
        record delay-$trig [sx_query_gmeas $m]
    }
}
set m [sx_gmeas_fvst $aa -x1 0 -x2 20n -y .5]
record frequency [sx_query_gmeas $m]
set m [sx_gmeas_jitter $aa -x 1.2n -y .5 -width 3n -crosstype rising -ylock]
record jitter [sx_query_gmeas $m]
set f [sx_open_sim_file_read [file join [file dirname [info script]] steprc.tr0]]
set w [sx_next_wave [sx_next_wave [sx_first_wave $f]]]
sx_load_signal $w
set v [sx_new_wv];set p [sx_new_panel linear 1:1];set l [sx_append_line $p $w];sx_update_wv $v
foreach spec {{max} {mean} {data -x 1n}} {
    set op [lindex $spec 0];set m [sx_gmeas_$op $l {*}[lrange $spec 1 end]]
    set r [sx_gmeas_vs_parm $m load -wv new]
    set scan [sx_create_scan $r POINT];sx_scan_first $scan
    set values {}
    for {set j 0} {$j<3} {incr j} {lappend values [format "%g,%.5g" [sx_fetch_x $scan] [sx_fetch_real $scan]];sx_scan_next $scan}
    sx_free_scan $scan
    record sweep-$op {*}$values
    sx_current_wv $v
}
flush stdout
