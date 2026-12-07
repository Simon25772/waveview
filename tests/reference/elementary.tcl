# Scalar and sampled arguments with finite real inputs; collect every sampled ordinate.
set f [sx_open_sim_file_read dsp.raw]
sx_load_signal [sx_first_wave $f]
sx_equation_precision 14
proc check {e} {
    set r [sx_equation $e]
    if {[string is double -strict $r]} {
        puts "S\t$e\t[format %.10g $r]"
    } else {
        set rows {}
        foreach p [sx_wave_to_list $r -out xy] {
            lappend rows [format %.10g [lindex $p 0]] [format %.10g [lindex $p 1]]
        }
        puts "W\t$e\t[join $rows ,]"
    }
}
foreach op {acos asin asinh atan atanh cos cosh exp floor ln log10 sinh sqrt tan tanh} {
    check "${op}(.37)"
    check "${op}(.1+.12*v(p))"
}
foreach e {{acosh(1.37)} {acosh(1.1+.12*v(p))} {max(1.25,3)} {min(1.25,3)}
           {max(v(p),1.25)} {min(v(p),1.25)} {root(v(p),3,1)} {root(v(p),3,2)}
           {cross(v(p),3,1)} {cross(v(p),3,2)} {cross(v(p),3,1,4n)}} {check $e}
exit
