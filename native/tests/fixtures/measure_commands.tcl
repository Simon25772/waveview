proc check {a expected} {
    if {abs($a-$expected)>1.e-7*max(abs($expected),1e-15)} {error "expected $expected, got $a at [info frame -1]"}
}
proc same {a b} {if {$a ne $b} {error "expected <$b>, got <$a> at [info frame -1]"}}
proc series {a expected} {
    same [llength $a] [llength $expected]
    foreach x $a y $expected {check $x $y}
}
sx_equation_precision 12
set f [sx_open_sim_file_read pulse.csv]
set a [sx_find_wave_in_file $f VIN]
set b [sx_find_wave_in_file $f v(out)]
set drops [sx_meas_threshold $a -y 1 -trigger fall -outstyle list xy]
same [llength $drops] 6
series [lindex $drops 0] {6e-9 1}
series [sx_meas_threshold $a -y 1 -trigger rise -outstyle list x] {2e-9 12e-9 22e-9}
series [sx_meas_period $a -outstyle list y] {1e-8 1e-8}
series [sx_meas_period $a -y 75 -ytype percent -outstyle list xy -count 1] {12.5e-9 1e-8}
series [sx_meas_width $a -outstyle list y] {4e-9 6e-9 4e-9 6e-9 4e-9}
series [sx_meas_width $a -pulsetype up -outstyle list y] {4e-9 4e-9 4e-9}
check [sx_meas_duty $a -outstyle list -count 1] 40
check [sx_meas_duty $a -negative -outstyle list -count 1] 60
series [sx_meas_slewrate $a -edgetype down -outstyle list] {-1e9 -1e9 -1e9}
series [sx_meas_risefall $a -edgetype up -outstyle list] {1.6e-9 1.6e-9 1.6e-9}
check [sx_meas_delay $a $b 1 1 0,20ns 0,20ns] 1e-9
series [sx_meas_delay2 $a -refwave $b -trigger rise -reftrigger same -y1 1 -y2 1 -outstyle list] {-1e-9 -1e-9 -1e-9}
series [sx_meas_delay2 $a -refwave $b -trigger rise -reftrigger same -premise positive -y1 1 -y2 1 -outstyle list] {9e-9 9e-9}
check [sx_meas_max $a -xrange 0 2ns] 1
check [sx_meas_min $a -xrange 3ns,5ns] 2
check [sx_meas_baseline $a -xrange 2ns,5ns] 1
check [sx_meas_topline $a] 2
check [sx_meas_peak2peak $a] 2
check [sx_meas_average $a] [expr {6./7}]
set wave [sx_meas_freq $a]
same [sx_is_obj $wave] 1
series [sx_wave_to_list $wave -out y] {1e8 1e8}
check [sx_meas_freq $a -outstyle list y -count last] 1e8
set crossA [sx_create_signal crossA analog 1]
set crossB [sx_create_signal crossB analog 1]
foreach t {0 1 2} y {0 2 1} {sx_append_real $crossA $t $y; sx_append_real $crossB $t 1}
series [sx_meas_crossing $crossA -refwave $crossB -outstyle list x] {.5 2}
same [catch {sx_meas_threshold $a -y 99}] 1
same [sx_meas_threshold $a -y 99 -outstyle list] {}
sx_meas_fail_return_NULL
same [sx_meas_threshold $a -y 99] NULL
same [catch {sx_meas_delay2 $a}] 1
set real_name "v(loop) \u00b7 Re"
set imag_name "v(loop) \u00b7 Im"
set fp [open loop.csv w]
fconfigure $fp -encoding utf-8
puts $fp [join [list {frequency [Hz]} $real_name $imag_name] ,]
foreach t {1000 2000 3000 4000 5000} mag {10 2 .5 .2 .1} deg {-90 -140 -170 -190 -240} {
    set phase [expr {$deg*acos(-1)/180}]
    puts $fp [join [list $t [expr {$mag*cos($phase)}] [expr {$mag*sin($phase)}]] ,]
}
close $fp
set ac [sx_open_sim_file_read loop.csv]
set c [sx_find_wave_in_file $ac $real_name]
check [sx_meas_lowpass $c -y 1] [expr {8000./3}]
check [sx_meas_lowpass $c -y 1 -offset 1] 2000
check [sx_meas_gain_m $c] [expr {-20*log10(.35)}]
check [sx_meas_phase_m $c] 20
check [sx_meas_phase_m $c -phase radians] [expr {20*acos(-1)/180}]
check [sx_meas_highpass $crossA -y 1 -yview real] .5
set d [sx_wf_derivative $crossA]
series [sx_wave_to_list $d -out y] {2 .5 -1}
set curve [sx_create_signal curve real 1]
foreach x {0 1 2 3 4 5} y {0 1 2 3.1 4 5} {sx_append_real $curve [expr {$x*1e-9}] $y}
foreach tolerance {0 .01 .1 .2} expected {{0 1 2 3.1 4 5} {0 2 3.1 4 5} {0 3.1 5} {0 5}} {
    set r [sx_reduce $curve $tolerance]
    same [expr {$curve ne $r}] 1
    series [sx_wave_to_list $r -out y] $expected
    same [expr {[sx_get_wdf $curve] ne [sx_get_wdf $r]}] 1
    sx_close_sim_file [sx_get_wdf $r]
    same [sx_is_obj $r] 0
}
series [sx_wave_to_list $curve -out y] {0 1 2 3.1 4 5}
set sw [sx_open_sim_file_read sweep.dat]
set y [sx_find_wave_in_file $sw Y]
set percentage [sx_meas_yield $y -y1 1 -y2 1 -outstyle list yield]
same [llength $percentage] 1
series [lindex $percentage 0] [list [expr {2./3}] 0]
series [lindex [sx_meas_yield $y -y1 1 -y2 1 -trace 1 -outstyle list npass] 0] {2 0}
series [lindex [sx_meas_yield $y -y1 1 -y2 1 -outstyle list nfail] 0] {1 3}
set summary [sx_meas_yield $y -y1 1 -y2 1 -outstyle waveform xval index yval yield]
series [sx_wave_to_list $summary -out x] {20 40}
series [sx_wave_to_list $summary -out y] [list [expr {2./3}] 0]
check [sx_meas_max $y -trace 1] 2
same [catch {sx_meas_yield $y -trace 2}] 1
check [lindex [sx_meas_yield $crossA -y1 0 -y2 2 -outstyle list cpk] 0 0] [expr {1./3}]
check [lindex [sx_meas_yield $crossA -y1 0 -y2 2 -outstyle list dpu] 0 0] 0.31731050786291415
check [lindex [sx_meas_yield $crossA -y1 -7 -y2 9 -outstyle list dpu] 0 0] 1.2441921148543639e-15
set logic [sx_create_signal logic digital 1]
foreach x {0 3 4 7 8 10 12 13 15 16} v {0 1 0 1 0 x 0 1 0 1} {sx_append_vector $logic $x $v}
check [sx_meas_average $logic -xrange {0 8}] .25
series [sx_meas_width $logic -pulsetype up -outstyle list] {1 1 2}
series [sx_meas_period $logic -outstyle list y] {4 3}
set unchanged [sx_reduce $logic 10]
same [sx_wave_to_list $unchanged -out y] [sx_wave_to_list $logic -out y]
puts {all measurement commands passed}
