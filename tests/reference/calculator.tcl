set f [sx_open_sim_file_read [sx_get_cmd_arg]]
proc scalar {expr} {
    puts [format "CHECK %s %.6g" $expr [sx_equation $expr]]
}
proc wave {expr} {
    set r [sx_equation $expr]
    set out {}
    foreach v [sx_wave_to_list $r -out xy] {
        lassign $v x y
        lappend out [list [format %.6g $x] [format %.6g $y]]
    }
    puts "CHECK $expr $out"
}
foreach op {xmin xmax avgdev stddev variance median_val globalmin globalmax globalmean x_at_ymax x_at_ymin p2p} {
    scalar "${op}(v(in))"
}
foreach op {average integral derivative xval flip sgn phase mag real imag conjugate} {
    wave "${op}(v(in))"
}
foreach expr {{yvalue(v(in),1.25n)} {db10(100)} {db20(10)} {dbm(10)} {round(-2.5)} {int(-2.7)} {pwr(2,4)} {sgn(0)} {mag(complex(3,4))} {phase(complex(0,1))} {real(complex(3,4))} {imag(complex(3,4))} {mean(v(in),1n,3n)}} {
    scalar $expr
}
foreach expr {{xscale(v(in),2)} {xshift(v(in),1n)} {sample(v(in),0,0.5n,5)} {clip(v(in),1n,2n)}} {
    wave $expr
}
exit
