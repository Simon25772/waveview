lassign [sx_get_cmd_arg] source horizontal session
proc record {key value} {puts "XVAR $key $value"}
set f [sx_open_sim_file_read $source]
set w [sx_first_wave $f]
set b [sx_next_wave $w]
sx_load_signal [list $w $b]
set v [sx_new_wv]
sx_wv_name $v Transfer
set p [sx_new_panel linear 1:1]
set l [sx_append_line $p $w]
sx_set_x_variable $p {v(bias)}
record param [list [sx_get_x_full_range $p] [sx_get_y_full_range $p] [sx_set_xaxis_label $p] [sx_next_line $l]]
sx_set_x_variable $p
record reset [sx_get_x_full_range $p]
set f2 [sx_open_sim_file_read $horizontal]
set xwave [sx_next_wave [sx_first_wave $f2]]
sx_load_signal $xwave
sx_set_x_variable $p $xwave
record external [list [sx_get_x_full_range $p] [sx_get_y_full_range $p]]
sx_save_session $session -relpath
sx_load_session $session
set p [sx_first_panel [sx_current_wv]]
record restored [list [sx_get_x_full_range $p] [sx_get_y_full_range $p] [sx_get_name [sx_first_line $p]]]
