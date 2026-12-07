sx_equation_precision 14
proc scalar {label e} {puts "V\t$label\t[sx_equation $e]"}
proc coords {label e} {
    set values {}
    foreach pair [sx_wave_to_list [sx_equation $e] -out xy] {lappend values {*}$pair}
    puts "W\t$label\t[join $values ,]"
}
foreach domain {real complex} {
    set f [sx_open_sim_file_read "linear_${domain}.raw"]
    sx_load_signal [sx_first_wave $f]
    foreach e {{dBCP(v(p),1,1)} {dBCP(v(p),1,1,input)} {dBCP(v(p),2,1,output)}
               {dBCP(v(p),1,1.5,input)} {dBCP(v(p),1,3.3,input)} {dBCP(v(p),-1,3,input)}
               {dBCP(v(p),0,3.3,input)}
               {ipn(v(p),v(h),3,4)} {ipn(v(p),v(h),2,4,input)} {ipn(v(p),v(h),0,3,input)}
               {get_harmonic_freq(v(n),0)} {get_harmonic_freq(v(n),5)} {get_harmonic_freq(v(n),2.9)}
               {snr_f(v(n),2,3,0,9)} {snr_f(v(n),2,2,4,9)} {snr_f(v(n),2,3,4,9)}
               {snr_f(v(n),2.5,4.5,5.1,8.1)} {snr_f(v(n),0,1,2,3)} {snr_f(v(n),2,3,3,7)}
               {snr_f(v(n),1,3,5,5)}} {scalar "$domain $e" $e}
    foreach e {{real(signalAtFreq(v(n)))} {real(signalAtFreq(v(n),2.5))} {real(signalAtFreq(v(n),2.6))}
               {real(signalAtFreq(v(n),99))}} {coords "$domain $e" $e}
}
foreach e {{gain_m(v(loop))} {gain_m(v(loop),0)} {gain_m(v(loop),1)}
           {phase_m(v(loop))} {phase_m(v(loop),0)} {phase_m(v(loop),-90)} {phase_m(v(n))}
           {ipn(v(p),v(h),3,1.5,input)} {ipn(v(p),v(h),3,1.5,output)}
           {ipn(v(h),v(p),3,1,input)}} {scalar $e $e}
foreach e {{real(signalAtFreq(v(loop),3.5))} {imag(signalAtFreq(v(loop),3.5))}} {coords $e $e}
exit
