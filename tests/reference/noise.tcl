set f [sx_open_sim_file_read noise.s2p]
sx_equation_precision 14
foreach e {{rf('nfmin')} {rf('nf')} {rf('Rn')} {real(rf('noisec',1.2,1e9))}
           {imag(rf('noisec',3,1e9))} {real(rf('noisec',2,2e9))}} {
    set h [sx_equation $e]
    set xy [sx_wave_to_list $h -out xy]
    set flat {}
    foreach idx {0 1 2 45 90 180 270 end} {
        set pair [lindex $xy $idx]
        if {$pair ne ""} {lappend flat {*}$pair}
    }
    puts "C\t$e\t[llength $xy]\t[join $flat ,]"
}
exit
