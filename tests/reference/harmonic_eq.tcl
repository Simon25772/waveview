sx_equation_precision 14
proc scalar {label e} {puts "V\t$label\t[sx_equation $e]"}
proc record {label e {family 0}} {
 set xy [sx_wave_to_list [sx_equation $e] -out xy]
 if {!$family} {set xy [list $xy]}
 set k 0
 foreach row $xy {
  incr k; set flat {}
  foreach pair $row {lappend flat {*}$pair}
  puts "W\t$label $k\t[join $flat ,]"
 }
}
foreach deck {hb_amp hb_dbm} {
 set f [sx_open_sim_file_read $deck.hb0]
 foreach e {{imProd(v(out),1meg)} {imProd(v(out),2.5meg)} {imProd(v(out),3meg)}
            {real(signalAtFreq(v(out),1.5meg))} {real(signalAtFreq(v(out),3meg))}
            {imag(signalAtFreq(v(out),3meg))} {get_harmonic_freq(v(out),3)}} {record "$deck $e" $e}
 scalar "$deck ipn" "ipnhVRI(v(out),1,3)"
 record "$deck compression" "dBCPVRICurves(v(out),1)" 1
 record "$deck intercept" "ipnhVRICurves(v(out),1,3)" 1
}
foreach e {{ipnhVRI(v(out),1,3,i(rload),100,1,3,.0001,.0001,w,input)}
           {ipnhVRI(v(out),1,3,i(rload),100,1,3,.0001,.0001,w,output)}
           {ipnhVRI(v(out),1,3,i(rload),50,1,3,-20,-20,dbm,input)}
           {ipnhVRI(v(out),1,3,i(rload),50,1,3,-20,-20,dbm,output)}
           {dBCPhVRI(v(out),1,i(rload),50,1,.0001,w,power,input)}
           {dBCPhVRI(v(out),1,i(rload),50,1,.0001,w,power,output)}
           {dBCPhVRI(v(out),1,i(rload),50,1,.01,w,power,input)}
           {dBCPhVRI(v(out),1,i(rload),50,1,.01,w,gain,input)}
           {dBCPhVRI(v(out),1,i(rload),50,1,-20,dbm,power,input)}
           {dBCPhVRI(v(out),1,i(rload),50,1,-20,dbm,power,output)}} {scalar $e $e}
foreach e {{dBCPVRICurves(v(out),1,i(rload),50,1,.0001,w,power)}
           {dBCPVRICurves(v(out),1,i(rload),50,1,.0001,w,gain)}
           {dBCPVRICurves(v(out),1,i(rload),50,2,-20,dbm,power)}
           {ipnhVRICurves(v(out),1,3,i(rload),100,1,3,.0001,.0001,w)}
           {ipnhVRICurves(v(out),1,3,i(rload),50,1,3,-20,-20,dbm)}} {record $e $e 1}
exit
