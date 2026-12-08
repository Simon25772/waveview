proc eq {actual expected} {if {$actual ne $expected} {error "got '$actual', expected '$expected'"}}
set text "Index time V(out)\n0 0 0\n1 1e-9 1\nIndex frequency V(out)\n0 1e3 1\nIndex v-sweep V(out)\n0 5 7\n"
foreach {type unit} {AC Hz tran s DC V} {
    set p [open $type.print w]
    puts -nonewline $p $text
    close $p
    sx_analysis_type $type
    set f [sx_open_sim_file_read $type.print]
    eq [llength $f] 1
    eq [sx_get_x_unit [sx_find_wave_in_file $f V(out)]] $unit
    eq [sx_reload_wdf $f] $f
    eq [sx_get_x_unit [sx_find_wave_in_file $f V(out)]] $unit
    sx_close_sim_file $f
}
eq [catch {sx_analysis_type noise}] 1
eq [catch {sx_dump_adc missing.png png}] 1
set f [sx_open_sim_file_read adc.raw]
set w [sx_find_wave_in_file $f {v(a)}]
set measured [sx_adc_ac_noise $w -numpts 128 -measdata -start 0 -fin 39062.5 -fclk 1e6 -snr 3 -thd 3 -numbits 8]
eq $measured {1.408238 10.237591 10.241654 -40.528775 14.214085}
set gui [expr {[info commands winfo] ne ""}]
foreach format {png bmp jpg} {
    eq [sx_dump_adc "spectrum $format" $format] {}
}
eq [catch {sx_dump_adc adc.raw bmp}] 1
eq [catch {sx_dump_adc absent unknown}] 1
eq [file exists absent] 0
if {$gui} {
    update
    eq [winfo ismapped .wvs_adc] 1
    eq [image width [.wvs_adc.image cget -image]] 1000
    .wvs_adc.controls.bin invoke
    eq $::waveformstudio::adc::bybin 1
    sx_dump_adc spectrum-bin.png png
    .wvs_adc.controls.chart set Samples
    event generate .wvs_adc.controls.chart <<ComboboxSelected>>
    sx_dump_adc samples.png png
    .wvs_adc.controls.chart set Error
    event generate .wvs_adc.controls.chart <<ComboboxSelected>>
    sx_dump_adc error.png png
    sx_exit
}
