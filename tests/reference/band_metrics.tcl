set f [sx_open_sim_file_read [sx_get_cmd_arg]]
set a [sx_first_wave $f]
set b [sx_next_wave $a]
sx_load_signal [list $a $b]
set v [sx_new_wv]
set p [sx_new_panel linear 1:1]
set l [sx_append_line $p $a]
set q [sx_append_line $p $b]
sx_update_wv $v
foreach obj [list $l $q] label {peak notch} {
    foreach spec {{bandpass -y 8 -offset -4} {stopband -y 1 -offset 3} {bandpass -y 4 -offset 0} {stopband -y 4 -offset 0} {lowpass -y 4} {highpass -y 4}} {
        set op [lindex $spec 0]
        set m [sx_gmeas_$op $obj {*}[lrange $spec 1 end]]
        puts "BANDS $label $spec 0 <[sx_query_gmeas $m]>"
    }
}
