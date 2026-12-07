set f [sx_open_sim_file_read dsp.raw]
set w [sx_find_wave_in_file $f {v(p)}]
sx_equation_precision 14
proc record {label h} {
    set flat {}
    foreach pair [sx_wave_to_list $h -out xy] {lappend flat {*}$pair}
    puts "T\t$label\t[join $flat ,]"
}
set z [sx_wf_fft $w 8 RECTANGLE 0 8e-9]
record fft_real [sx_equation "real($z)"]
record fft_imag [sx_equation "imag($z)"]
set sampled [sx_a2d $w bits=2 vl=0 vh=6 ts=2n]
record sampled2 $sampled
record dac2 [sx_d2a $sampled vl=0 vh=6]
record dac_staggered [sx_d2a $sampled vl=-1 vh=1 ts=2n start=3n]
record multievent [sx_a2d $w bits=2 vl=0 vh=6]
set one [sx_a2d $w bits=1 vth=3]
record threshold $one
record dacedges [sx_d2a $one vl=0 vh=6]
record unknown [sx_a2d $w bits=1 vl=1 vh=5]
record unknown_sampled [sx_a2d $w bits=1 vl=1 vh=5 ts=2n]
foreach expr {{a2d(v(p),0,6,2,2n)} {a2d(v(p),0,6,2)} {a2d(v(p),1,5,1)}
              {a2d(v(p),1,5,1,2n)} {a2d(v(p),0,6,2,2n,2n,12n)}
              {d2a(a2d(v(p),0,6,2,2n),0,6)}
              {d2a(a2d(v(p),1,5,1),0,6)}
              {d2a(a2d(v(p),0,6,2,2n),0,6,0,2n,1n,13n)}} {
    record $expr [sx_equation [string map [list v(p) $w] $expr]]
}
set f [sx_open_sim_file_read adc.raw]
set w [sx_find_wave_in_file $f {v(a)}]
foreach args {{-numbits 8} {-byrange -codemin 0 -codemax 255 -notcodevalue}} {
    set out [sx_adc_ac_noise $w -numpts 128 -measdata -start 0 -fin 39062.5 -fclk 1e6 -snr 3 -thd 3 {*}$args]
    puts "N\t$args\t[join $out ,]"
}
foreach op {snr sndr thd sfdr enb} {
    foreach options {{} {,500000,rectangle}} {
        set e "${op}(v(a),0,128u,128,39062.5${options})"
        puts "V\t$e\t[sx_equation $e]"
    }
}
exit
