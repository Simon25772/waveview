proc check {condition label} {if {![uplevel 1 [list expr $condition]]} {error $label}}
proc series {wave xs ys} {
    set points [sx_wave_to_list $wave -out xy]
    check {[llength $points]==[llength $xs]} samples
    foreach pair $points t $xs y $ys {
        lassign $pair a b
        check {abs($a-$t) <= 1e-13 && abs($b-$y) <= 2e-5} "sample at $t: expected $y, got $b"
    }
}
set ac [sx_open_sim_file_read ift_spectrum.raw]
set network [sx_open_sim_file_read channel_sparam.s2p]
foreach {sig ys} {1 {1 1 1} 2 {1 -0.809017 0} 3 {0 -0.587785 1} 4 {1 0.309017 -1}} {
    # Each physical AC channel has a real and imaginary spectrum.
    set label [lindex {{} v(dc) v(cos) v(sin) v(cos2)} $sig]
    set wave [sx_find_wave_in_file $ac $label]
    set output [sx_wf_totimedomain $wave -range 0,0.75 -interval .4]
    check {[sx_get_wave_fullname $output] eq "IFT.0|$label"} name
    series $output {0 .4 .75} $ys
}
set w [sx_first_wave $network]
set converted [sx_wf_totimedomain $w -interval 1n -range 0,4n]
check {[sx_get_wave_fullname $converted] eq "IFT.1|S-Par.S(1,1)"} touchstone
series $converted {0 1e-9 2e-9 3e-9 4e-9} {.79883 .446201 1.30647 .105769 .532323}
set derived [lindex [sx_wdf_info opened] end]
check {[sx_wdf_info $derived -path] eq "derived waveforms"} result_file
set tran [sx_open_sim_file_read ramp.raw]
check {[catch {sx_wf_totimedomain [sx_first_wave $tran] -range 0,1 -interval .1}]} transient
sx_close_wdf $network
series $converted {0 1e-9 2e-9 3e-9 4e-9} {.79883 .446201 1.30647 .105769 .532323}
set script [sx_create_signal tone complex 1]
sx_append_complex $script 0 2 1
sx_append_complex $script 1 1 0
series [sx_wf_totimedomain $script -range 0,1 -interval .5] {0 .5 1} {3 1 3}
puts "IFT passed"
exit
