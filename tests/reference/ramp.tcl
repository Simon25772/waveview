set f [sx_open_sim_file_read [sx_get_cmd_arg]]
puts "CHECK file_count [llength [sx_wdf_info opened]]"
puts "CHECK waveforms [join [sx_wdf_info $f -waveforms] ,]"
for {set w [sx_first_wave $f]} {$w ne "NULL"} {set w [sx_next_wave $w]} {
    set name [sx_get_wave_fullname $w]
    puts "CHECK $name analog [sx_wave_is_analog $w] logic [sx_wave_is_logic $w]"
    foreach pair [sx_wave_to_list $w -out xy] {
        lassign $pair x y
        puts [format "CHECK %s xy %.9g %.9g" $name $x $y]
    }
    foreach op {min max average peak2peak} {
        puts [format "CHECK %s %s %.9g" $name $op [sx_meas_$op $w]]
    }
    puts [format "CHECK %s clipped_max %.9g" $name [sx_meas_max $w -xrange 0 1.5e-9]]
    puts [format "CHECK %s interpolated %.9g" $name [sx_get_real_at_x $w 1.5e-9]]
    puts [format "CHECK %s slope %.9g" $name [sx_get_deriv_at_x $w 1.5e-9]]
}
sx_close_sim_file $f
puts "CHECK closed [sx_first_wdf]"
exit 0
