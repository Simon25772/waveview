set f [sx_open_sim_file_read eye.raw]
set w [sx_first_wave $f]
set eye [sx_create_eye $w ui=2n trigger=1n phase=-.5n]
set v [sx_new_wv]
set p [sx_new_panel eyediag 1:1]
sx_measure_eye $eye type=opening vref=.5 vdc=.05 vac=.1
set shown [sx_display_eye $eye $p RESULT_ON]
puts "CHECK panel [sx_get_panel_type $p] [expr {$shown eq $p}] [expr {[sx_get_eye $p] eq $eye}]"
foreach k {wh wl mh ml oh ol fuss xval_center height_center oheight_center} {puts "CHECK opening $k [format %.7g [sx_query_eye $eye $k]]"}
set c [sx_add_eye_hcursor $p -type vm -y .4]
foreach y {.4 .7} {
 sx_set_eye_hcursor_level $c $y
 foreach k {mh ml oh ol} {puts "CHECK cursor $y $k [format %.7g [sx_get_eye_hcursor_vm $c $k]]"}
}
exit
