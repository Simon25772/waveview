# wish x11_smoke.tcl /path/to/waveview-rust /path/to/tests/reference /private/workdir
package require Tk 8.6-
wm withdraw .
lassign $argv binary fixtures work
set target WaveformRustTest[pid]
set ::env(WAVEVIEW_TK_APPNAME) $target
proc remote {script} {send $::target $script}
proc waitfor {condition} {
    set limit [expr {[clock milliseconds]+15000}]
    while {[clock milliseconds]<$limit} {
        if {![catch {remote $condition} value] && $value} {return}
        after 60
    }
    set status {};catch {set status [remote {set status}]}
    error "Timed out: $condition ($status)"
}
proc command {args} {
    set n [remote {set frameCount}]
    remote [list request {*}$args]
    waitfor [list expr "\$frameCount>$n"]
}
proc readfile {path} {set f [open $path];set s [read $f];close $f;return $s}
proc filecopyready {path} {
    set limit [expr {[clock milliseconds]+15000}]
    while {![file exists $path] && [clock milliseconds]<$limit} {after 60}
    if {![file exists $path]} {error "Missing $path"}
}
set children [exec $binary --x11 [file join $fixtures ramp.raw] &]
set result [catch {
    waitfor {expr {$frameCount>0 && [llength $names]==2 && [llength [.pane.chart find withtag wave]]>10}}
    lappend children [remote {pid}]
    remote {
        proc primaryTrace {} {
            set c .pane.chart
            foreach item [$c find withtag wave] {
                if {[$c type $item] eq "line" && [$c itemcget $item -fill] eq "#61d6a7"} {
                    return [$c coords $item]
                }
            }
            error "Primary trace is absent"
        }
        set initialTrace [primaryTrace]
    }
    command zoom 425 0.5
    if {[remote {expr {$initialTrace eq [primaryTrace]}}]} {error "Zoom left waveform pixels unchanged"}
    command fit
    set firstSave [file join $work "burst-before-[pid].wvr"]
    set undoSave [file join $work "burst-undo-[pid].wvr"]
    remote [list set burstFiles [list $firstSave $undoSave]]
    send -async $target {
        set burstStart $frameCount
        for {set i 0} {$i < 6000} {incr i} {
            request zoom 425 [expr {$i % 2 ? 1.25 : 0.8}]
        }
        request range 4e-10 2e-9
        request save [lindex $burstFiles 0]
        request range 8e-10 2.5e-9
        request back
        request save [lindex $burstFiles 1]
        request invalid-operation
        request fit
    }
    # Flush the asynchronous X11 send before polling the files from this process.
    winfo pointerx .
    foreach snapshot [list $firstSave $undoSave] {
        filecopyready $snapshot
        if {![regexp {"range"\s*:\s*\[\s*([^,]+),\s*([^]]+)\]} [readfile $snapshot] -> low high] ||
            abs($low-4e-10)>1e-20 || abs($high-2e-9)>1e-20} {
            error "Burst lost navigation, action ordering or undo history"
        }
    }
    waitfor {expr {!$::requestBusy && ![llength $::requests]}}
    if {[remote {expr {$frameCount-$burstStart}}] > 100} {error "Burst generated redundant paints"}
    set before [remote {set frameCount}]
    remote {event generate .pane.chart <ButtonPress-1> -x 245 -y 120;event generate .pane.chart <ButtonRelease-1> -x 245 -y 120}
    waitfor [list expr "\$frameCount>$before"]
    command pick 400 B
    waitfor {expr {[string first "Δx" $status]>=0}}
    remote {request measure 0}
    waitfor {expr {[winfo exists .measure] && [llength [.measure.rows children {}]]>=12}}
    remote {request samples 0 0}
    waitfor {expr {[winfo exists .samples] && [llength [.samples.table children {}]]>=2}}
    remote {analyze pwl}
    waitfor {expr {[winfo exists .pwl] && [llength [.pwl.table children {}]]==4}}
    remote {set pwlx 2.5e-9;set pwly 8;.pwl.edit.insert invoke}
    waitfor {expr {[llength [.pwl.table children {}]]==5}}
    remote {.pwl.edit.undo invoke}
    waitfor {expr {[llength [.pwl.table children {}]]==4}}
    set stimulus [file join $work edited.pwl]
    remote [list request pwledit write Edited $stimulus]
    filecopyready $stimulus
    if {[string first "Vstim out 0 PWL(" [readfile $stimulus]]<0} {error "Invalid PWL"}
    remote {destroy .pwl}
    command transform 0 eq {twice='v(in)'*2}
    waitfor {expr {[string first "twice" [wm title .]]>=0}}
    command compare 0 1
    waitfor {expr {[winfo exists .comparison.chart] && [llength [.comparison.chart find withtag wave]]>8}}
    set saved [file join $work "视图.wvr"]
    remote [list request save $saved]
    filecopyready $saved
    foreach type {csv svg mat} {
        set file [file join $work "波形.$type"]
        remote [list request $type $file]
        filecopyready $file
    }
    foreach type {png pdf} {
        set file [file join $work "chart.$type"]
        remote [list request svg $file];filecopyready $file
        if {[file size $file]<200} {error "Invalid $type plot"}
    }
    if {[string first "<svg" [readfile [file join $work 波形.svg]]]<0} {error "Invalid SVG"}
    if {[string first "twice" [readfile [file join $work 波形.csv]]]<0} {error "Wrong CSV"}
    command open [file join $work 波形.mat]
    command open $saved
    waitfor {expr {[string first "twice" [wm title .]]>=0 && [winfo exists .comparison]}}
    set standalone [file join $work independent.wvs]
    remote [list request workspace $standalone]
    filecopyready $standalone
    command open $standalone
    waitfor {expr {[string first "twice" [wm title .]]>=0}}
    command compare off
    command open [file join $fixtures bus.vcd]
    waitfor {expr {[llength $names]>=1 && [llength [.pane.chart find withtag wave]]>10}}
    set ::states [remote {
        set valid {}
        foreach id [.pane.chart find withtag wave] {
            if {[.pane.chart type $id] eq "text"} {lappend valid [.pane.chart itemcget $id -text]}
        }
        set valid
    }]
    command open [file join $fixtures rf.s2p]
    remote {rfsetup Polar}
    waitfor {expr {[winfo exists .rf] && [.rf.real current]>=0 && [.rf.imag current]>=0}}
    set n [remote {set frameCount}]
    remote {.rf.ok invoke}
    waitfor [list expr "\$frameCount>$n && \$rfmode eq \"Polar\""]
    command rf Smith Reflection 75 auto {*}[remote {set rfpairs}]
    set f [file join $work smith.svg]
    remote [list request svg $f];filecopyready $f
    if {[string first "Smith" [readfile $f]]<0 || [string first "75.0000" [readfile $f]]<0} {error "Missing Smith SVG geometry"}
    remote {
        set wi [winfo width .pane.chart];set he [winfo height .pane.chart]
        set radius [expr {min($wi-100.,$he-110.)*0.5}]
        set rx [expr {int($wi*0.5+.2*$radius)}]
        set ry [expr {int(($he+12.)*0.5-.1*$radius)}]
        event generate .pane.chart <ButtonPress-1> -x $rx -y $ry
        event generate .pane.chart <ButtonRelease-1> -x $rx -y $ry
    }
    waitfor {expr {[string first "Γ=0.20000+0.10000j" $status]>=0 && [string first "Ω" $status]>=0}}
    foreach {type ext} {save wvr workspace wvs} {
        set f [file join $work "smith.$ext"]
        remote [list request $type $f];filecopyready $f
        command rf Waveform
        command open $f
        waitfor {expr {$rfmode eq "Smith" && $rfz==75 && [llength $rfpairs]==2 && [string first "Γ=0.20000+0.10000j" $status]>=0}}
    }
    command open [file join $fixtures .. fixtures stateye-link.dat.gz]
    remote {request stateye}
    waitfor {expr {[winfo exists .stateye.plot] && [llength [.stateye.plot find withtag density]]==1 && [string match {*0.44579*} $::statEyeInfo]}}
    set density [file join $work density.png]
    remote [list wvsStatEye write $density -format png]
    remote {set ::beforeBerFrame $frameCount; set ::statEyeMode BER; .stateye.opt.update invoke}
    waitfor {expr {$frameCount>$::beforeBerFrame && $::statEyeMode eq "BER" && [image width wvsStatEye]==640}}
    set ber [file join $work ber.png]
    remote [list wvsStatEye write $ber -format png]
    if {[readfile $density] eq [readfile $ber]} {error "BER and density images were identical"}
    puts "X11 passed: mouse, cursors, measurements, sample table, calculator, synchronized plots, portable session, PWL editing, CSV/SVG/MAT/PNG/PDF, digital signals, Polar/Smith geometry and RF session round-trip"
} message options]
catch {send -async $target {after idle {destroy .}}}
if {$result} {puts stderr [dict get $options -errorinfo];catch {exec kill {*}$children};exit 1}
exit 0
