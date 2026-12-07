set f [sx_open_sim_file_read eye.raw]
set w [sx_first_wave $f]
foreach columns {{0} {-5e-10}} {
    set phase [lindex $columns 0]
    set eye [sx_create_eye $w ui=2e-9 trigger=1e-9 phase=$phase]
    puts "CHECK eye [expr {$eye ne {} && $eye ne {NULL}}]"
    foreach {mode names} {crossing {phase x1 x2 x3 x4 cross_xall} opening {phase wh wl mh ml oh ol fuss skew1 skew2 xval_center height_center oheight_center} aperture {xmin xmax aper jitter_p2p jitter_rms skew}} {
        puts "MEASURE $mode [sx_measure_eye $eye type=$mode vref=0.5 vdc=0 vac=0]"
        foreach key $names {
            set err [catch {sx_query_eye $eye $key} val]
            if {$err} {error $val}
            set fields {}
            foreach n $val {lappend fields [format "%.6g" $n]}
            puts "CHECK $phase $mode $key [join $fields ,]"
        }
    }
}
exit
