proc check {expression reason} {if {![uplevel 1 [list expr $expression]]} {error $reason}}
set f [sx_open_sim_file_read [sx_get_cmd_arg]]
set w [sx_first_wave $f]
set v [sx_new_wv]
set p [sx_new_panel linear 1:1]
set l [sx_append_line $p $w]
sx_expand_hierarchy $w
check {[llength [.body.library.list curselection]]==1} "signal browser did not reveal source"
check {$l in [sx_get_plot_lines $w]} "source and plotted line are disconnected"
sx_set_wv_testbench $v divider
sx_set_wv_userinfo $v {run seven}
sx_save_session saved.sx
sx_load_session saved.sx
set v [sx_current_wv]
set p [sx_first_panel $v];set l [sx_first_line $p]
check {[sx_set_wv_testbench $v] eq "divider" && [sx_set_wv_userinfo $v] eq "run seven"} "metadata did not survive SX reload"
set limit [sx_append_spec_line $p threshold 2.5]
set samples [sx_wave_to_list [sx_get_wave $limit] -out y]
check {[llength $samples]==2 && [lindex $samples 0]==2.5 && [lindex $samples 1]==2.5} "reference line is not a measured waveform"
for {set i 0} {$i<7} {incr i} {sx_add_cursor_pair $p $i [expr {$i+.5}]}
check {[sx_cursor_value]==6.5} "cursor order changed after 10 IDs"
sx_resize_window 930 650
sx_show_maximized
sx_show_minimized
sx_show_normal
sx_raise_app
update
sx_resize_window 930 650
sx_display_message {Report ready}
sx_update_wv $v
check {[winfo width .]==930 && [.status cget -text] eq "Report ready"} "window geometry/status failed"
set c .body.plot.$p
set item [lindex [$c find withtag legend] 0]
lassign [$c bbox $item] x1 y1 x2 y2
set click [list event generate $c <ButtonPress-1> -x [expr {($x1+$x2)/2}] -y [expr {($y1+$y2)/2}]]
after 50 $click
set timeout [after 2000 {set ::waveformstudio::desktop::picked NULL}]
set picked [sx_select_line $v];after cancel $timeout
check {$picked eq $l && [sx_get_sel_line $p] eq {}} "one-shot pick altered permanent selection"
{*}$click;update
check {[sx_get_sel_line $p] eq $l && [sx_get_sel_panel $v] eq $p} "legend click did not select line/panel"
sx_wv_dsel $v
check {[sx_get_sel_line $p] eq {}} "deselect retained a line"
sx_register_cmd my_completion_test
::waveformstudio::console::show
.console.cmd insert 0 my_completion_t
focus -force .console.cmd;update
event generate .console.cmd <Tab>;update
check {[.console.cmd get] eq "my_completion_test "} "registered command is absent from Tab completion"
destroy .console
sx_dump_png $v regular.png
sx_dump_jpeg $v regular.jpg
sx_print_ps $v regular.ps
sx_dump_wv $v tiny.output -maxheight 140 -noheader
check {[catch {sx_dump_png $v output.jpg}]} "unexpected file extension was silently accepted"
set busfile [sx_open_sim_file_read [file join [file dirname [sx_get_cmd_arg]] bus.vcd]]
set wire [sx_first_wave $busfile]
sx_expand_hierarchy $wire
set scope [.body.library.tree selection]
check {[.body.library.tree item $scope -text] eq "top" && [.body.library.tree item $scope -open]} "VCD hierarchy did not expand"
set index [lindex [.body.library.list curselection] 0]
check {[lindex $::waveformstudio::signals $index] eq $wire} "VCD signal row selection was lost"
set paths [file dirname [sx_get_cmd_arg]]
set vector [sx_next_wave [sx_next_wave $wire]]
set bp [sx_append_panel [sx_current_wv] logic]
set source [sx_append_line $bp $vector]
sx_expand_bus $bp
sx_expand_bus $bp
set waves {}
for {set line [sx_next_line $source]} {$line ne "NULL"} {set line [sx_next_line $line]} {
    set bit [sx_get_wave $line]
    lappend waves [list [sx_get_name $bit] [join [sx_wave_to_list $bit -out y] {}]]
}
check {[llength $waves]==3 && [lmap item $waves {lindex $item 1}] eq {1x0z 0010 1100}} "four-state expansion failed: $waves"
check {[string match {*lane\[2\]} [lindex $waves 0 0]]} "lost bit index: $waves"
set constructed [sx_create_bus ab [list $wire [sx_next_wave $wire]]]
set bp [sx_append_panel [sx_current_wv] logic];set source [sx_append_line $bp $constructed]
sx_expand_bus $bp
check {[sx_get_name [sx_next_line $source]] eq {ab[1]} && [sx_get_name [sx_next_line [sx_next_line $source]]] eq {ab[0]}} "user bus bits were not added to the plot"

set ef [sx_open_sim_file_read [file join $paths eye.raw]]
set ev [sx_new_wv]; set ep [sx_append_panel $ev eyediag]
set eye [sx_create_eye [sx_first_wave $ef] ui=2n trigger=1n phase=-.5n]
sx_display_eye $eye $ep
sx_config_eye $eye $ep NULL -centermask -showmask -maskw .3 -maskh .2 -maskx .1 -maskcolor cyan -maskontop
sx_update_wv $ev
set c .body.plot.$ep;set i [lindex [$c find withtag eye_mask] 0]
check {$i ne {} && [$c itemcget $i -fill] eq "#60dfe7" && [llength [$c coords $i]]==14} "mask was not drawn on eye"
check {[sx_query_eye $eye mask_pass]==1} "small centered mask must pass"
set m [sx_add_cursor $ep 1.1n]
check {abs([sx_get_eye_cursor_height $m]-1)<1e-10} "wrong vertical eye opening"
check {abs([sx_get_eye_cursor_width $m]-7.7e-10)<1e-18} "wrong horizontal eye opening: [sx_get_eye_cursor_width $m]"
sx_config_eye $eye $ep NULL -hidemask
sx_update_wv $ev
check {![llength [$c find withtag eye_mask]]} "mask is still visible"
sx_config_eye $eye $ep NULL -hidemask false -maskw .99 -maskh .99
check {[sx_query_eye $eye mask_pass]==0} "the large mask must collide with traces"

set hf [sx_open_sim_file_read [file join $paths curves.raw]]
set hp [sx_append_panel $ev histogram]
sx_append_line $hp [sx_first_wave $hf]
sx_set_panel_parm $hp hist_bin=4
sx_export_hist_meas hist-report.txt $hp
sx_exit
