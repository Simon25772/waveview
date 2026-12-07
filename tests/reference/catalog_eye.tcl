set f [sx_open_sim_file_read eye.raw]
sx_load_signal [sx_first_wave $f]
sx_equation_precision 14
foreach creation {{create_eye(v(d),0,'user',2n,1n,phase=-.5n)} {create_eye(v(d),0,'user',2n,1n)} {create_eye(v(d))}} {
 set e [sx_equation $creation]
 puts "CREATE $creation [expr {$e ne {} && $e ne {NULL}}]"
 foreach spec {{measure_eyesize(.5,0,0,'CenterX')} {measure_eyesize(.5,0,0,'WH')} {measure_aperture(.5,0,0,'Jitter_RMS')} {eye_mask(.3,.2,.1,center=1)} {eye_mask(.99,.99,.1,center=1)} {measure_eyeopen('rectangle',1,.5,'width')}} {
  set expr [string map [list "(" "($e,"] $spec]
  if {[catch {sx_equation $expr} r]} {set r ERROR}
  puts "RES $spec <$r>"
 }
}
set z [sx_equation {text2wave('adc_text_columns.dat',1,3,1,1,'x','potential','s','V')}]
puts "TEXT [expr {$z eq {} || $z eq {NULL} ? {} : [sx_wave_to_list $z -out xy]}]"
exit
