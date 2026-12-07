proc record {key value} {puts "NAV $key $value"}
set f [sx_open_sim_file_read [sx_get_cmd_arg]]
set w [sx_first_wave $f]
sx_load_signal $w
set base [sx_current_wv]
set v [sx_new_wv]
record initial [sx_current_panel]
set p [sx_new_panel linear 1:1]
record first [expr {[sx_current_panel] eq $p}]
set q [sx_new_panel linear 2:1]
record second [expr {[sx_current_panel] eq $q}]
record setter [expr {[sx_current_panel $p] eq $p}]
sx_append_line $p $w
sx_append_line $q $w
record select [expr {[sx_select_panel $v 1:1] eq $p}]
record target [expr {[sx_current_panel] eq $p}]
record deselect [sx_wv_dsel $v]
record target-after-deselect [expr {[sx_current_panel] eq $p}]
record range-set [sx_set_x_ranges $p 4n 9n]
record x-range [sx_get_x_range $p]
record independent [sx_get_x_range $q]
foreach mode {row column tile stack rowcolumn} {
    record mode-$mode [sx_set_wv_mode $v $mode]
}
sx_current_wv $base
record empty [sx_current_panel]
