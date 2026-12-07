set w [sx_create_signal z complex 1]
foreach {x re im} {0 3 4 1 5 -12} {
    sx_append_complex $w $x $re $im
}
sx_append_data $w 2 {6 8}
sx_append_real $w 2 4
puts "CHECK type [sx_wave_is_analog $w] [sx_wave_is_complex $w]"
puts [format "CHECK at0 %g %g" [sx_get_real_at_x $w 0] [sx_get_imag_at_x $w 0]]
puts [format "CHECK max %g" [sx_get_waveform_prop $w max]]
set pairs {}
foreach pair [sx_wave_to_list $w -out xy] {
    lassign $pair x value
    lappend pairs [list [format %g $x] $value]
}
puts "CHECK xy $pairs"
set scan [sx_create_scan $w POINT]
if {[sx_scan_first $scan]} {
    while {1} {
        puts [format "CHECK scan %g %g %g <%s>" [sx_fetch_x $scan] [sx_fetch_real $scan] [sx_fetch_imag $scan] [sx_fetch_vector $scan]]
        if {![sx_scan_next $scan]} break
    }
}
sx_free_scan $scan
puts "CHECK attrs [sx_signal_attribute $w -name] <[sx_signal_attribute $w -yunit]>"
sx_set_signal_attribute $w -yunit V
puts "CHECK yunit [sx_signal_attribute $w -yunit]"
exit
