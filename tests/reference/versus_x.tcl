set f [sx_open_sim_file_read [sx_get_cmd_arg]]
set w [sx_first_wave $f]
sx_load_signal $w
set v [sx_new_wv]
set p [sx_new_panel linear 1:1]
set l [sx_append_line $p $w]
sx_update_wv $v
foreach op {freq duty} {
    set m [sx_gmeas_$op $l -x 7n -y 2.5]
    set out [sx_gmeas_vs_x $m -wv new]
    set target [sx_current_wv]
    puts "VS $op [list $out [expr {$v ne $target}]]"
    for {set panel [sx_first_panel $target]} {$panel ne "NULL"} {set panel [sx_next_panel $panel]} {
        for {set line [sx_first_line $panel]} {$line ne "NULL"} {set line [sx_next_line $line]} {
            set signal [sx_get_wave $line]
            set scan [sx_create_scan $signal POINT]
            set xy {}
            for {set valid [sx_scan_first $scan]} {$valid} {set valid [sx_scan_next $scan]} {
                lappend xy [format %.9g [sx_fetch_x $scan]] [format %.9g [sx_fetch_real $scan]]
            }
            sx_free_scan $scan
            puts "VS $op [sx_get_name $signal] $xy"
        }
    }
}
