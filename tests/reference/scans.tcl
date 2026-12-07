set f [sx_open_sim_file_read [sx_get_cmd_arg]]
set w [sx_find_wave_in_file $f {v(in)}]
set s [sx_create_scan $w POINT]
set ok [sx_scan_first $s]
while {$ok} {
    puts [format "CHECK POINT %.9g %.9g" [sx_fetch_x $s] [sx_fetch_real $s]]
    set ok [sx_scan_next $s]
}
puts [format "CHECK LAST %d %.9g" [sx_scan_last $s] [sx_fetch_real $s]]
puts [format "CHECK PREV %d %.9g" [sx_scan_prev $s] [sx_fetch_real $s]]
sx_free_scan $s
set s [sx_create_scan $w RISE]
sx_set_threshold $s 1.5
puts [format "CHECK RISE %d %.9g %.9g" [sx_scan_first $s] [sx_fetch_x $s] [sx_fetch_real $s]]
sx_free_scan $s
foreach prop {min max pp avg rms} {
    puts [format "CHECK PROP %s %.9g" $prop [sx_get_waveform_prop $w $prop]]
}
set a [sx_create_signal adc analog 1]
foreach {x y} {0 0.5 2e-9 1.25 4e-9 -1} {sx_append_real $a $x $y}
foreach pair [sx_wave_to_list $a -out xy] {puts [format "CHECK CREATED %.9g %.9g" {*}$pair]}
set b [sx_create_signal bus logic 3]
foreach {x y} {0 000 1e-9 001 2e-9 11x} {sx_append_vector $b $x $y}
puts "CHECK BUS [sx_number_of_bits $b] [join [sx_wave_to_list $b] ,]"
exit
