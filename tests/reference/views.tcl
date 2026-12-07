# Authored two-panel GUI regression. Opaque handles are checked by identity.
proc record {key value} {puts "VIEW $key $value"}
set f [sx_open_sim_file_read [sx_get_cmd_arg]]
set w [sx_first_wave $f]
set b [sx_next_wave $w]
record preload [list [sx_load_signal $w] [sx_load_signal $b]]
set base [sx_current_wv]
set v [sx_new_wv]
record gui [expr {$v ne "NULL"}]
record initial [expr {$base eq [sx_first_wv]}]
if {$v ne "NULL"} {
    record names [list [sx_wv_name $base] [sx_wv_name $v] [sx_wv_name $v Bench]]
    sx_set_wv_title $v {Transfer response}
    record active [expr {$v eq [sx_get_active_wv]}]
    record blank [sx_first_panel $v]
    set p [sx_new_panel linear 1:1]
    set p2 [sx_append_panel $v linear 2:1]
    record panels [list [expr {$p eq [sx_first_panel $v]}] [expr {$p2 eq [sx_next_panel $p]}] [sx_next_panel $p2] [expr {$v eq [sx_get_wv_of_panel $p]}] [expr {$p2 eq [sx_get_last_panel $v]}] [sx_get_panel_type $p]]
    record pick [list [expr {$p eq [sx_pick_panel $v 1:1]}] [expr {$p2 eq [sx_select_panel $v 2:1]}]]
    record title [sx_set_panel_title $p Input]
    set l [sx_append_line $p $w]
    set l2 [sx_append_line $p2 $b]
    record trace [list [sx_get_name $l] [sx_get_name $w] [expr {$l eq [sx_first_line $p]}] [sx_next_line $l] [expr {$p eq [sx_get_panel_of_line $l]}] [expr {$w eq [sx_get_wave $l]}]]
    record full [list [sx_get_x_full_range $p] [sx_get_y_full_range $p] [sx_get_y_range $p2 -max]]
    sx_set_x_range $p 1n 2n
    sx_set_y_range $p -1 4
    record zoom [list [sx_get_x_range $p] [sx_get_y_range $p] [sx_get_x_range $p2 -min] [sx_get_x_range $p2 -max]]
    record initialcolor [sx_get_line_color $l -dec]
    sx_set_line_color $l 255:125:0
    sx_set_line_width $l thick
    record style [list [sx_get_line_color $l -hex] [sx_set_line_style $l] [sx_set_line_style $l 2] [sx_set_line_style $l]]
    sx_set_line_alias $l source
    record alias [list [sx_get_wave_alias $l] [sx_get_wave_alias $w] [sx_get_name $l] [sx_get_line_str $l]]
    sx_set_wave_alias $w drive
    record wavealias [sx_get_wave_alias $l]
    sx_reset_line_alias $l
    record reset [sx_get_line_str $l]
    set c [sx_add_cursor $p 1.2n]
    record cursor [sx_set_cursor_value $c 1.5n]
    set mon [sx_add_monitor $p -atype MAX -range FULL]
    foreach op {min max average mean stddev rms peak2peak xatmin xatmax} {
        set m [sx_gmeas_$op $l]
        record $op [sx_query_gmeas $m]
        record iter-$op [list [expr {$m eq [sx_first_gmeas $v]}] [sx_next_gmeas $m]]
        sx_gmeas_delete $m
    }
    sx_update_wv $v
    sx_delete_cursors $v
    sx_delete_monitor $mon
    sx_delete_line $l
    sx_delete_panel $p
    record removed [list [expr {$p2 eq [sx_first_panel $v]}] [sx_next_panel $p2]]
    sx_delete_wv $v
    record last [sx_next_wv $base]
}
