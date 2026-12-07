set f [sx_open_sim_file_read rf.s2p]
sx_equation_precision 14
proc coordinates {label handle} {
    set lines {}
    foreach component {real imag} {
        set h [sx_equation "${component}($handle)"]
        set xy [sx_wave_to_list $h -out xy]
        set coordinates {}
        foreach idx {0 45 90 180 270 end} {
            set pair [lindex $xy $idx]
            if {$pair ne ""} {lappend coordinates {*}$pair}
        }
        puts "C\t$label-$component\t[llength $xy]\t[join $coordinates ,]"
    }
}
set ports "'S-Par.S(1,1)','S-Par.S(1,2)','S-Par.S(2,1)','S-Par.S(2,2)'"
foreach op {stabc_in stabc_out vswrc_in vswrc_out apgc opgc} {
    foreach f {1e9 4e9} {
        set args [expr {$op in {stabc_in stabc_out} ? "$ports,$f" :
                        $op in {vswrc_in vswrc_out} ? "$ports,2,$f" : "$ports,0,$f"}]
        coordinates "$op-$f" [sx_equation "${op}($args)"]
    }
}
exit
