set f [sx_open_sim_file_read [sx_get_cmd_arg]]
set w [sx_find_wave_in_file $f {v(in)}]
foreach expr [list {v(in)+v(out)} {dv=v(in)-v(out)} {abs(v(in))} {sin(v(in))} {v(in)>1.1} {twice=dv*2} "by_handle=$w/2"] {
    set v [sx_equation $expr]
    set values {}
    foreach p [sx_wave_to_list $v] {lappend values [format %.6g $p]}
    puts "CHECK [sx_get_name $v] [join $values ,]"
}
foreach expr {{2+3*4} {integ(v(in))} {mean(v(in))} {peak2peak(v(in))} {rmsval(v(in))} {ymin(v(in))} {ymax(v(in))} {log(100)}} {
    puts [format "CHECK %s %.6g" $expr [sx_equation $expr]]
}
foreach dir {LEFT RIGHT} {
    foreach y {0.5 1.5 4} {
        set x [sx_get_x_from_y $w $y $dir]
        puts [format "CHECK CROSS %s %s %.9g" $y $dir $x]
    }
}
exit
