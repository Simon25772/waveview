set f [sx_open_sim_file_read transfer.raw]
sx_load_signal [sx_first_wave $f]
sx_equation_precision 14
foreach e {{dcgain(v(o),.5)} {dcgain(v(o),1)} {dcgain(v(o),2)}
           {dcswing(v(o),.5)} {dcswing(v(o),1)} {dcswing(v(o),2)}
           {dcgamos(v(o),1)} {dcgamos(v(o),2)} {dcgamos(v(o),3)} {dcgamos(v(o),4)} {dcgamos(v(o),6)} {dcgamos(v(o),9)} {dcgamos(v(o),50,1)}
           {signalcompare(v(o),v(q),2.5,0)} {signalcompare(v(o),v(o))}
           {pareto_s(v(o),'transfer.raw')} {pareto_s(v(o),'transfer.raw','un-normalized')}
           {pareto_r(v(o),'transfer.raw')} {pareto_r2(v(o),'transfer.raw')}
           {pareto_r(v(q),'transfer.raw')} {pareto_r2(v(q),'transfer.raw')}} {
 set z [sx_equation $e]
 if {[string is double -strict $z]} {
   set val [format %.7g $z]
 } else {
   set rows {}
   foreach pair [sx_wave_to_list $z -out xy] {lappend rows [format %.6g/%.7g {*}$pair]}
   set val [join $rows ,]
 }
 puts "CHECK $e $val"
}
exit
