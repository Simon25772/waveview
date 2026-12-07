# The second script argument is a writable, temporary SX path.
lassign [sx_get_cmd_arg] input session
proc record {key value} {puts "VIEW $key $value"}
set f [sx_open_sim_file_read $input]
set w [sx_first_wave $f]
set b [sx_next_wave $w]
record preload [list [sx_load_signal {v(*)}] [sx_load_signal [list $w $b]] [sx_load_signal {missing*}]]
set v [sx_add_wv]
sx_wv_name $v Driver
record addmode [sx_signal_add_mode]
record overlap [sx_signal_add_mode overlap]
record currentmode [sx_signal_add_mode]
set lines [sx_display [list $w $b]]
set p [sx_first_panel $v]
record lines [list [llength $lines] [sx_next_panel $p] [sx_get_name [sx_next_line [sx_first_line $p]]]]
set v2 [sx_add_wv]
sx_wv_name $v2 Response
sx_set_wv_title $v2 {Measured response}
sx_display_wave $v2 $b
set p2 [sx_first_panel $v2]
set l [sx_first_line $p2]
sx_set_x_range $p2 1n 2.5n
sx_set_line_alias $l output
sx_set_line_width $l thick
sx_set_line_color $l 17:200:77
sx_set_line_style $l 3
sx_add_cursor $p2 2n
record save [sx_save_session $session -relpath]
record clear [sx_clear_wv]
record cleared [sx_first_panel $v2]
record load [sx_load_session $session]
set v [sx_current_wv]
set p [sx_first_panel $v]
set l [sx_first_line $p]
record restored [list [sx_wv_name $v] [sx_get_name $l] [sx_get_x_range $p] [sx_get_wave_alias $l] [sx_get_line_color $l] [sx_set_line_style $l]]
