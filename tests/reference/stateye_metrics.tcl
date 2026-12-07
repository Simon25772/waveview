set f [sx_open_sim_file_read [sx_get_cmd_arg]]
set w [sx_find_wave_in_file $f stateye-2]
sx_load_signal $w
foreach pair {{.22 .02} {.28 .08}} {
    lassign $pair v a
    set result [sx_measure_stateye $w type=ddr4 subtype=VIHL_AC vref=$v vac=$a]
    regexp {VIHL_AC=([^ ]+)} $result unused gap
    puts "STAT [format %.5g $gap]"
}
flush stdout
