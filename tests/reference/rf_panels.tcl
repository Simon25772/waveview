proc record {key value} {puts "RF $key $value"}
set f [sx_open_sim_file_read [sx_get_cmd_arg]]
set w [sx_first_wave $f]
sx_load_signal $w
set v [sx_new_wv]
set p [sx_new_panel linear 1:1]
set l [sx_append_line $p $w]
foreach mode {mag db db10 phase real imag} {
    sx_set_line_yview $l $mode
    sx_update_wv $v
    record projection-$mode [sx_get_y_full_range $p]
}
sx_set_line_yview $l mag
foreach name {phase_m gain_m} {
    record $name [sx_query_gmeas [sx_gmeas_$name $l -basedeg -180]]
}
foreach kind {polar smith} {
    set v [sx_new_wv]
    set p [sx_new_panel $kind 1:1]
    set l [sx_append_line $p $w]
    sx_update_wv $v
    record $kind [list [sx_get_panel_type $p] [sx_get_x_range $p] [sx_get_y_range $p]]
    if {$kind eq "polar"} {
        foreach op {nyfreq quality dampratio naturalfreq} {
            record $op [sx_query_gmeas [sx_gmeas_$op $l -real -0.0217060222083663 -imag 0.123100969126526]]
        }
    }
}
