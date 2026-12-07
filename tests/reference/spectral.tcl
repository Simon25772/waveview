set f [sx_open_sim_file_read dsp.raw]
sx_equation_precision 14
proc record {expr} {
    set h [sx_equation $expr]
    set flat {}
    foreach pair [sx_wave_to_list $h -out xy] {lappend flat {*}$pair}
    puts "W\t$expr\t[join $flat ,]"
}
foreach expr {{dft(v(p),0,8n,7)} {dft(v(p),0,8n,9)}
    {dft(v(p),0,8n,7,rectangle,3,none,1,false,true)}
    {fft(complex(v(p),v(imp)),0,8n,8)} {dft(complex(v(p),v(imp)),0,8n,7)}
    {dftbb(v(p),v(imp),0,8n,8)} {dftbb(v(p),v(imp),0,8n,7)}
    {dftbb(v(p),v(imp),0,8n,8,rectangle,3,none,1,false,true)}
    {fft(v(p),0,8n,8,gaussian,3)} {dft(v(p),0,8n,7,parzen)}
    {fft(v(p),0,8n,8,kaiser,2)} {dft(v(p),0,8n,9,kaiserbessel,3)}
    {fft(v(p),0,8n,8,blkharris)} {fft(v(p),0,8n,8,bartlett)} {dft(v(p),0,8n,7,welch)}} {
    record "real($expr)"; record "imag($expr)"
}
foreach expr {{psd(v(p),0,8n,8)} {psd(v(p),0,8n,8,rectangle,1,8)}
    {psd(v(p),0,8n,8,rectangle,1,4)} {psd(v(p),0,8n,8,hanning,1,8)}
    {psdbb(v(p),v(imp),0,8n,8,rectangle,1,8)}
    {psd(v(p),0,8n,8,rectangle,3,4,mean)} {psd(v(p),0,8n,8,rectangle,3,4,linear)}
    {psd(v(p),0,8n,8,hann,3,4,none,default)} {psd(v(p),0,8n,8,hann,3,4,none,magnitude,0.5)}
    {psd(v(p),0,8n,7,rectangle,3,4)} {psd(v(p),0,8n,8,rectangle,3,5)}
    {ift(fft(v(p),0,8n,8),125meg,3)} {ift(fft(v(p),0,8n,8),125meg,1)}
    {ift(fft(v(p),0,8n,8),125meg,0)} {ift(fft(v(p),0,8n,8),250meg,1)}
    {ift(fft(v(p),0,8n,8),100meg,2)} {fourEval(fft(v(p),0,8n,8),0,8n,1n)}
    {fourEval(fft(v(p),0,8n,8),1n,7.5n,2n)}
    {fourEval(dftbb(v(p),v(imp),0,8n,8),0,8n,1n,1)}
    {spectralPower(complex(v(p),v(lp)),complex(v(hp),v(imp)))}
    {sPowerDiffVI(complex(v(p),v(lp)),complex(v(hp),v(imp)),complex(v(hp),v(lp)),complex(v(imp),v(p)))}
    {sPowerDiffVR(complex(v(p),v(lp)),complex(v(hp),v(imp)),50)}} {record $expr}
foreach win {BLACKMAN-HARRIS GAUSSIAN KAISER-BESSEL PARZEN} {
    set w [sx_find_wave_in_file $f v(p)]
    set fft [sx_wf_fft $w 8 $win 0 8e-9]
    set flat {}
    foreach pair [sx_wave_to_list [sx_equation "real($fft)"] -out xy] {lappend flat {*}$pair}
    puts "W\tACE $win\t[join $flat ,]"
}
exit
