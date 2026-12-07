proc record {key value} {puts "GRAPH $key $value"}
set f [sx_open_sim_file_read [sx_get_cmd_arg]]
set first [sx_first_wave $f]
set second [sx_next_wave $first]
sx_load_signal [list $first $second]
set v [sx_new_wv]
set p [sx_new_panel linear 1:1]
set w [sx_append_line $p $first]
set b [sx_append_line $p $second]
foreach spec {
    {diff -x1 1n -x2 2n}
    {diff -x1 2n -x2 3n}
    {diff -x1 2n -x2 1n}
    {cpk -y1 1.2 -y2 2.5}
    {cpk -y1 20 -y2 80 -ytype percentage}
    {yield -y1 1 -y2 2}
    {yield -y1 2 -y2 3}
    {dpu -y1 0 -y2 4}
    {overshoot -y1 2.4 -y2 1.2}
    {undershoot -y1 2.4 -y2 1.2}
    {overshoot -y1 2.4 -y2 1.2 -result percentage}
    {undershoot -y1 2.4 -y2 1.2 -result percentage}
    {duty -x 6n -y 2.5}
    {lowpass -y 2}
    {highpass -y 2}
} {
    set op [lindex $spec 0]
    record $spec [sx_query_gmeas [sx_gmeas_$op $w {*}[lrange $spec 1 end]]]
}
record diff-reference [sx_query_gmeas [sx_gmeas_diff $w -refline $b -x1 1n -x2 3n]]
set sf [sx_open_sim_file_read [file join [file dirname [sx_get_cmd_arg]] settle.raw]]
set sw [sx_first_wave $sf]
sx_load_signal $sw
set sp [sx_append_panel $v linear 2:1]
set sl [sx_append_line $sp $sw]
foreach spec {{-y 1} {-y 1 -band .25 -bandtype absolute} {-y 1 -band .25 -bandtype settlelevel}} {
    record "settle $spec" [sx_query_gmeas [sx_gmeas_settletime $sl {*}$spec]]
}
foreach a {x y} {
    foreach mode {log10 db10 db20 dbm10 linear} {
        sx_set_panel_${a}_type $p $mode
        sx_update_wv $v
        record "$a-$mode" [list [string trim [sx_${a}axis_attribute $p -scale]] [sx_get_${a}_range $p]]
    }
}
