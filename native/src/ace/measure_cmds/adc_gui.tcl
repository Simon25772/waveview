namespace eval ::waveformstudio::adc {
    variable chart Spectrum
    variable bybin 0
    variable photo {}
}
proc ::waveformstudio::adc::sync {} {
    variable chart
    variable bybin
    ::waveformstudio::adc_chart [dict get {Samples samples Error error Spectrum spectrum} $chart] $bybin
}
proc ::waveformstudio::adc::redraw {} {
    variable photo
    if {![winfo exists .wvs_adc]} return
    sync
    set fd [file tempfile path]
    close $fd
    try {
        ::waveformstudio::adc::save $path png
        if {$photo eq {}} {set photo [image create photo]}
        $photo configure -file $path -format png
        .wvs_adc.image configure -image $photo
    } finally {file delete -force -- $path}
}
proc ::waveformstudio::adc::open {} {
    if {![winfo exists .wvs_adc]} {
        toplevel .wvs_adc
        wm title .wvs_adc {ADC measurement results}
        ttk::frame .wvs_adc.controls -padding 4
        ttk::combobox .wvs_adc.controls.chart -textvariable ::waveformstudio::adc::chart -values {Samples Error Spectrum} -state readonly
        bind .wvs_adc.controls.chart <<ComboboxSelected>> ::waveformstudio::adc::redraw
        ttk::checkbutton .wvs_adc.controls.bin -text {Frequency bin} -variable ::waveformstudio::adc::bybin -command ::waveformstudio::adc::redraw
        pack .wvs_adc.controls.chart .wvs_adc.controls.bin -side left -padx 4
        ttk::label .wvs_adc.image
        pack .wvs_adc.controls -anchor w
        pack .wvs_adc.image
    }
    redraw
    wm deiconify .wvs_adc
}
rename sx_dump_adc ::waveformstudio::adc::save
proc sx_dump_adc {path fmt} {
    ::waveformstudio::adc::sync
    ::waveformstudio::adc::save $path $fmt
    ::waveformstudio::adc::open
    return {}
}
trace add execution sx_adc_ac_noise leave {apply {{cmd code result op} {
    if {$code == 0 && [winfo exists .wvs_adc]} {::waveformstudio::adc::redraw}
}}}
