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
    set before [remote {set frameCount}]
    remote {event generate .pane.chart <ButtonPress-1> -x 245 -y 120;event generate .pane.chart <ButtonRelease-1> -x 245 -y 120}
    waitfor [list expr "\$frameCount>$before"]
    command pick 400 B
    waitfor {expr {[string first "Δx" $status]>=0}}
    remote {request measure 0}
    waitfor {expr {[winfo exists .measure] && [llength [.measure.rows children {}]]>=12}}
    remote {request samples 0 0}
    waitfor {expr {[winfo exists .samples] && [llength [.samples.table children {}]]>=2}}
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
    puts "X11 passed: mouse, cursors, measurements, sample table, calculator, synchronized plots, portable session, CSV/SVG/MAT, digital signals, Polar/Smith geometry and RF session round-trip"
} message options]
catch {remote {after idle {destroy .}}}
if {$result} {puts stderr [dict get $options -errorinfo];catch {exec kill {*}$children};exit 1}
exit 0
