proc record {key value} {puts "PANEL $key $value"}
set f [sx_open_sim_file_read [sx_get_cmd_arg]]
set w [sx_first_wave $f]
sx_load_signal $w
set v [sx_new_wv]
set p [sx_new_panel linear 1:1]
set l [sx_append_line $p $w]
foreach axis {x y} {
    set cmd sx_${axis}axis_attribute
    record $axis-default [list [string trim [$cmd $p -scale]] [string trim [$cmd $p -grid]] [string trim [$cmd $p -range]]]
    record $axis-set [list [string trim [$cmd $p -scale log]] [string trim [$cmd $p -grid off]] [string trim [$cmd $p -label Test]]]
    record $axis-get [list [string trim [$cmd $p -scale]] [string trim [$cmd $p -grid]] [string trim [$cmd $p -label]]]
}
record logtype [sx_get_panel_type $p]
sx_xaxis_attribute $p -scale linear
sx_yaxis_attribute $p -scale linear
foreach spec {{acrms} {baseline} {topline} {amplitude} {yrange} {mean3stddev} {mean_3stddev} {data -x 2n} {slope -x 1.5n} {data -x 1.5n} {slope -x 3.5n} {freq -x 6n -y 2} {width -x 6n -y 2} {risefall -x 6n} {slewrate -x 6n}} {
    set op [lindex $spec 0]
    set args [lrange $spec 1 end]
    set m [sx_gmeas_$op $l {*}$args]
    record $op [sx_query_gmeas $m]
    sx_gmeas_delete $m
}
foreach type {histogram eyediag} {
    set v [sx_new_wv]
    set p [sx_append_panel $v $type 1:1]
    set l [sx_append_line $p $w]
    if {$type eq "histogram"} {sx_set_panel_parm $p bin_count 4} else {sx_set_panel_parm $p eye_width 4n}
    sx_update_wv $v
    record $type [list [sx_get_panel_type $p] [sx_get_x_full_range $p] [sx_get_y_full_range $p]]
}
