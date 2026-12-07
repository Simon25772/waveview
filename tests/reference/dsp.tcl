# Run in a directory with the independently authored test input dsp.raw.
set f [sx_open_sim_file_read dsp.raw]
sx_equation_precision 14
foreach expr {
    {avgfreq(v(p))} {avgfreq(v(p),3n,19n)}
    {risetrig(v(p),3,1)} {risetrig(v(p),3,2)} {risetrig(v(p),50,2,0,1)}
    {risetime(v(p),1,5)} {risetime(v(p),1,5,0,0,2)} {risetime(v(p),1,5,2n)}
    {falltime(v(p),5,1)} {falltrig(v(p),3,2)}
    {slewrate(v(p),1,5)} {slewrate(v(p),5,1)}
    {dutycycle(v(p))} {dutycycle(v(p),3,0)} {dutycycle(v(p),3,1,2)}
    {bw3db(v(lp))} {bw(v(lp),6)} {bw3db(v(hp),highpass,20)}
    {bw3db(v(lp),lowpass,10)} {bw3db(v(lp),lowpass,25,1)}
    {bw3db(v(p)+1,bandpass,16.9)} {bw3db(7-v(p),stopband,16.9019608)}
    {bw3db(v(hp),highpass,topline=20)} {bw3db(v(lp),topline=25,percent=1)}
    {mean(complex(v(lp),v(hp)))} {ymax(complex(v(lp),v(hp)))}
    {ymax(histo(v(p),3,type=cumulativebox))}
    {gain1_f(1.1*v(lp))} {gbp(v(lp))} {gbp(v(lp),6)}
} {puts "S\t$expr\t[sx_equation $expr]"}
foreach expr {
    {crossings(v(p),3)} {crossings(v(p),6,rise)} {crossings(v(p),0,fall)}
    {crossings(v(p),v(lp))} {crossings(v(p),3,either,x,idx)}
    {risevst(v(p),1,5)} {fallvst(v(p),5,1)} {duty_vs_t(v(p),3,1)}
    {duty_vs_t(v(p),3,0,0,24n,0,idx)} {duty_vs_t(v(p),3,1,0,24n,0,time,cycle_begin)}
    {fvst(v(p),3)} {fvst(v(p),3,3n,19n)} {fvst(v(p),3,0,24n,0,fall)}
    {fvst(v(p),3,0,24n,0,rise,idx)} {fvst(v(p))}
    {histo(v(p))} {histo(v(p),3)} {histo(v(p),2,1,5)}
    {histo(v(p),3,0,6,cumulativeline)}
    {gdelay(complex(v(lp),v(hp)))}
    {real(fft(v(imp),0,8n,8))} {imag(fft(v(imp),0,8n,8))}
    {real(fft(v(p),0,8n,8))} {imag(fft(v(p),0,8n,8))}
    {real(fft(v(p),0,8n,8,hanning))} {imag(fft(v(p),0,8n,8,hamming))}
    {real(fft(v(p),0,8n,8,blackman))} {real(fft(v(p),0,8n,8,rectangle,3,normalized))}
    {real(fft(v(p),0,8n,8,rectangle,3,none,1,true,true))}
    {imag(fft(v(p),0,8n,8,rectangle,3,none,1,false,true))}
    {real(fft(v(p),0,8n,8,hanning,3,none,1,false,false,default))}
    {real(fft(v(p),0,8n,8,hann,3,none,1,false,false,none,0,2,periodic))}
} {
    set w [sx_equation $expr]
    set flat {}
    foreach pair [sx_wave_to_list $w -out xy] {lappend flat {*}$pair}
    puts "W\t$expr\t[join $flat ,]"
}
exit
