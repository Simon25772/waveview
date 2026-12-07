# Capture annotation/axis command output and emit an interoperable labeled chart.
lassign [sx_get_cmd_arg] input saved
proc record {key value} {puts "NOTE $key $value"}
set f [sx_open_sim_file_read $input]
set w [sx_first_wave $f]
sx_load_signal $w
set v [sx_new_wv]
sx_wv_name $v Notes
set p [sx_new_panel linear 1:1]
set l [sx_append_line $p $w]
record axes [list [sx_set_xaxis_label $p] [sx_set_yaxis_label $p] [sx_xaxis_label $p]]
record editaxes [list [sx_set_xaxis_label $p Timing] [sx_set_yaxis_label $p {Input V}]]
record labelaxes [list [sx_set_xaxis_label $p] [sx_set_yaxis_label $p]]
set a [sx_add_label $p {Input corner} 1n 1 color=red anchor=on border=off font=large orient=vert]
record color [sx_set_label_color $a yellow]
set s [sx_add_label $p {Screen text} 120 70 coordinate=screen]
record horizontal [sx_add_h_cursor $p $w 1.7 label lock signame filename]
record points [sx_set_line_parm $l -show_point on]
record highlight [sx_highlight_line $l]
record unhighlight [sx_highlight_line clear $l]
sx_update_wv $v
record save [sx_save_session $saved -relpath]
record remove [sx_clear_label $s]
record clear [sx_clear_all_labels $v]
