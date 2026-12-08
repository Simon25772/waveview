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
proc chartkey {event} {
    set n [remote {set frameCount}]
    remote {focus -force .pane.chart; update}
    remote [list event generate .pane.chart $event]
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
        set headings {}
        for {set i 0} {$i<=[.menu index end]} {incr i} {
            if {[.menu type $i] eq "cascade"} {lappend headings [.menu entrycget $i -label]}
        }
        if {$headings ne {文件 波形 工具 配置}} {error "Unexpected main menus: $headings"}
        .menu.config invoke 显示波形浏览器
        if {$browserVisible || ".pane.left" in [.pane panes]} {error "Configuration did not hide the browser"}
        focus -force .pane.chart; update
        event generate .pane.chart <Control-h>; update
        if {!$browserVisible || ".pane.left" ni [.pane panes]} {error "Ctrl+H did not restore the browser"}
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
    remote {apply {{} {
        set tickBoxes {}
        foreach item [.pane.chart find withtag wave] {
            if {[.pane.chart type $item] eq "text" && [.pane.chart itemcget $item -fill] eq "#bacad5"} {
                lappend tickBoxes [.pane.chart bbox $item]
            }
        }
        if {[llength $tickBoxes]<2} {error "Missing axis ticks on the normal size chart"}
        set prev -1
        foreach box [lsort -integer -index 0 $tickBoxes] {
            if {[lindex $box 0] <= $prev} {error "Overlapping time-axis labels: $tickBoxes"}
            set prev [lindex $box 2]
        }
    }}}
    command zoom 425 0.5
    if {[remote {expr {$initialTrace eq [primaryTrace]}}]} {error "Zoom left waveform pixels unchanged"}
    set zoomed [remote {primaryTrace}]
    chartkey <Control-u>
    if {[remote {primaryTrace}] ne [remote {set initialTrace}]} {error "Ctrl+U did not undo zoom"}
    chartkey <Key-r>
    if {[remote {primaryTrace}] ne $zoomed} {error "R did not redo zoom"}
    chartkey <Left>
    if {[remote {primaryTrace}] eq $zoomed} {error "Left did not pan the chart"}
    chartkey <Right>
    if {[remote {primaryTrace}] ne $zoomed} {error "Right did not reverse the pan"}
    chartkey <Key-x>
    if {[remote {primaryTrace}] ne [remote {set initialTrace}]} {error "X did not reset the viewport"}
    chartkey <Control-u>
    chartkey <Control-t>
    if {[remote {primaryTrace}] ne $zoomed} {error "Fitting panels changed the horizontal zoom"}
    chartkey <Left>
    set panned [remote {primaryTrace}]
    chartkey <Key-r>
    if {[remote {primaryTrace}] ne $panned} {error "Pan did not clear the redo branch"}
    chartkey <Key-x>
    command range 5e-10 1.5e-9
    chartkey <Right>
    set panFile [file join $work "right-[pid].wvr"]
    remote [list request save $panFile]
    filecopyready $panFile
    if {![regexp {"range"\s*:\s*\[\s*([^,]+),\s*([^]]+)\]} [readfile $panFile] -> low high] ||
        abs($low-1e-9)>1e-20 || abs($high-2e-9)>1e-20} {error "Right did not pan by half a viewport"}
    chartkey <Key-x>
    set n [remote {set frameCount}]
    remote {
        event generate .pane.chart <KeyPress-h>
        if {[.pane.chart cget -cursor] ne "crosshair"} {error "H did not arm horizontal zoom"}
        event generate .pane.chart <ButtonPress-1> -x 220 -y 95
        event generate .pane.chart <B1-Motion> -x 510 -y 170
        if {![llength [.pane.chart find withtag selection]]} {error "Missing horizontal selection box"}
        event generate .pane.chart <ButtonRelease-1> -x 510 -y 170
        event generate .pane.chart <KeyRelease-h>
        if {$horizontalBox || [llength [.pane.chart find withtag selection]]} {error "H left selection armed"}
    }
    waitfor [list expr "\$frameCount>$n"]
    if {[remote {primaryTrace}] eq [remote {set initialTrace}]} {error "H drag did not zoom"}
    chartkey <Key-x>
    remote {set active B}
    chartkey <Key-f>
    if {![remote {string match "*B 1.00000e-9 *" $status}]} {error "F did not move active B to first following sample"}
    chartkey <F9>
    if {![remote {string match "*B 2.00000e-9 *" $status}]} {error "F9 did not advance active B"}
    chartkey <Key-b>
    if {![remote {string match "*B 1.00000e-9 *" $status}]} {error "B did not move to previous sample"}
    remote {
        focus -force .pane.left.filter; update
        event generate .pane.left.filter <Key-f>; update
        if {$filter ne "f"} {error "waveform shortcut intercepted filter input"}
        set filter {}; focus -force .pane.chart; update
        set active A
    }
    command clear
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
    # Close the modeless reports so the drop lands on the waveform canvas.
    remote {destroy .samples .measure; raise .; update}
    command browse_file [file join $fixtures bus.vcd]
    waitfor {expr {![llength $shown] && [llength $names]==3 && ![llength $ids]}}
    remote {
        set tree .pane.left.tree
        set root [browserItem $browserFile 0]
        set scope [lindex [$tree children $root] 0]
        if {[$tree item $scope -text] ne "top"} {error "VCD scope missing from file tree"}
        lassign [$tree bbox $scope #0] x y width height
        set x [expr {$x+$width/2}]
        set y [expr {$y+$height/2}]
        set hit [winfo containing [expr {[winfo rootx $tree]+$x}] [expr {[winfo rooty $tree]+$y}]]
        if {$hit ne $tree} {error "Scope row is covered by $hit"}
        event generate $hit <ButtonPress-1> -x $x -y $y
        event generate $hit <ButtonRelease-1> -x $x -y $y
    }
    waitfor {expr {$browserScope>0 && [llength $ids]==3 && [string trim [.pane.left.names get 0]] eq "a"}}
    remote {
        set box .pane.left.names
        $box selection set 0 1
        lassign [$box bbox 0] x y width height
        set y [expr {$y+$height/2}]
        event generate $box <ButtonPress-1> -x 12 -y $y
        set dropX [expr {[winfo rootx .pane.chart]-[winfo rootx $box]+160}]
        set dropY [expr {[winfo rooty .pane.chart]-[winfo rooty $box]+100}]
        event generate $box <B1-Motion> -x $dropX -y $dropY
        event generate $box <ButtonRelease-1> -x $dropX -y $dropY
    }
    waitfor {expr {[llength $shown]==2}}
    remote {
        set box .pane.left.names
        focus -force $box
        $box selection clear 0 end
        $box selection set 0
        event generate $box <Return>
        event generate $box <Return>
    }
    waitfor {expr {!$requestBusy && ![llength $requests]}}
    if {[remote {lsort -integer $shown}] ne {0 1}} {error "Adding a displayed signal changed the plot"}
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
    command zoom 425 0.8
    set rfZoom [remote {set rfradius}]
    if {![string is double -strict $rfZoom]} {error "RF zoom did not set radius"}
    chartkey <Control-u>
    if {[remote {set rfradius}] ne "auto"} {error "RF undo did not restore automatic radius"}
    chartkey <Key-r>
    if {[remote {set rfradius}] ne $rfZoom} {error "RF redo lost radius"}
    chartkey <Key-x>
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
    # Drive the file popup by its screen coordinates while a different file is plotted.
    set sourceA [file join $work {文件 A.raw}]
    set sourceB [file join $work {文件 B.raw}]
    foreach path [list $sourceA $sourceB] {file copy [file join $fixtures ramp.raw] $path}
    command open $sourceA
    command open $sourceB
    remote {
        destroy .stateye
        raise .; update
        proc menuOn {row} {
            set tree .pane.left.tree
            $tree see $row
            update idletasks
            lassign [$tree bbox $row #0] x y width height
            set x [expr {$x+35}]; set y [expr {$y+$height/2}]
            if {[$tree identify row $x $y] ne $row} {error "File menu missed $row"}
            event generate $tree <ButtonPress-3> -x $x -y $y
            event generate $tree <ButtonRelease-3> -x $x -y $y
            update idletasks
        }
        proc menuChoose {row entry} {
            menuOn $row
            if {![winfo ismapped .filemenu]} {error "File popup did not open"}
            set i [.filemenu index $entry]
            set y [expr {[.filemenu yposition $i]+4}]
            event generate .filemenu <Motion> -x 22 -y $y
            event generate .filemenu <ButtonPress-1> -x 22 -y $y
            event generate .filemenu <ButtonRelease-1> -x 22 -y $y
        }
        set rootA [browserItem [expr {$browserFile-1}] 0]
        set rootB [browserItem $browserFile 0]
        menuChoose $rootA {Show Title}
    }
    waitfor {expr {$browserShowTitles && [string match {*<Transient Analysis>} [.pane.left.tree item $rootB -text]]}}
    remote {menuChoose $rootA {Edit Title}}
    waitfor {expr {[winfo exists .filetitle.value] && $fileTitleText eq "Transient Analysis"}}
    remote {set fileTitleText {A $[test]}; .filetitle.ok invoke}
    waitfor {expr {[string first {A $[test]} [.pane.left.tree item $rootA -text]]>=0}}
    if {[remote {string first {A $[test]} [.pane.left.tree item $rootB -text]}]>=0} {error "Edited wrong title"}
    remote {menuChoose $rootA {Copy Label}}
    waitfor {expr {[clipboard get] eq [.pane.left.tree item $rootA -text]}}
    remote {menuChoose $rootA {WDF Properties}}
    waitfor {expr {[winfo exists .fileinfo] && [string match {*文件 A.raw*} [.fileinfo.body get 1.0 end]]}}
    remote {.fileinfo.close invoke; menuChoose $rootA {Directory/File Table}}
    waitfor {expr {[winfo exists .fileinfo] && [string match {*文件 A.raw*文件 B.raw*} [.fileinfo.body get 1.0 end]]}}
    remote {.fileinfo.close invoke}
    set fd [open "$sourceA.new" w]; puts -nonewline $fd [string map {{ 0.75} { 8.75}} [readfile [file join $fixtures ramp.raw]]]; close $fd
    file rename -force "$sourceA.new" $sourceA
    remote {menuChoose $rootA {Update WDF}}
    waitfor {expr {[winfo exists .__tk__messagebox.cancel]}}
    remote {.__tk__messagebox.cancel invoke}
    waitfor {expr {!$requestBusy && ![llength $requests]}}
    command run [remote {expr {[llength $browserRoots]-2}}]
    remote {request samples 1 0}
    waitfor {expr {[winfo exists .samples] && [lindex [.samples.table item [lindex [.samples.table children {}] end] -values] end]==0.75}}
    remote {destroy .samples; menuChoose $rootA {Update WDF}}
    waitfor {expr {[winfo exists .__tk__messagebox.ok]}}
    remote {.__tk__messagebox.ok invoke}
    waitfor {expr {!$requestBusy && ![llength $requests]}}
    command run [remote {expr {[llength $browserRoots]-2}}]
    remote {request samples 1 0}
    waitfor {expr {[winfo exists .samples] && [lindex [.samples.table item [lindex [.samples.table children {}] end] -values] end]==8.75}}
    remote {destroy .samples; menuChoose $rootA {Close Selected Files}}
    waitfor {expr {[winfo exists .filechoice] && [string match {*文件 A.raw*} [.filechoice.rows get [.filechoice.rows curselection]]]}}
    remote {
        .filechoice.rows selection clear 0 end
        .filechoice.rows selection set end
        .filechoice.ok invoke
    }
    waitfor {expr {[string first {文件 B.raw} $browserFiles]<0 && [string first {文件 A.raw} $browserFiles]>=0}}
    remote {
        set rootA [browserItem $browserFile 0]
        set itemCount [llength $browserRoots]
        after 100 {.__tk__messagebox.cancel invoke}
        menuChoose $rootA {Close This File}
        if {[llength $browserRoots]!=$itemCount} {error "Cancel closed the source"}
        after 100 {.__tk__messagebox.ok invoke}
        menuChoose $rootA {Close All}
    }
    waitfor {expr {![llength $browserRoots] && ![llength [.pane.chart find withtag wave]] && ![llength $names]}}
    command open $sourceB
    remote {
        set root [browserItem 0 0]
        set scope [lindex [.pane.left.tree children $root] 0]
        menuChoose $scope {Copy Label}
        if {[clipboard get] ne [.pane.left.tree item $scope -text]} {error "Scope label did not copy"}
        menuOn $root
        if {![catch {.filemenu index {Update All WDF}}] || ![catch {.filemenu index {Close All}}]} {error "Single-file menu contains bulk actions"}
        tk::MenuUnpost .filemenu
    }
    set sourceC [file join $work {文件 C.raw}]
    set fd [open $sourceC w]
    puts -nonewline $fd [string map {{v(out)} {v(aux)} { 0.75} { 13.75}} [readfile [file join $fixtures ramp.raw]]]
    close $fd
    command open $sourceA
    command browse_file $sourceC
    command run 0
    command compare 1 1
    remote {menuChoose [browserItem 2 0] {Set as Source of Plotted Signals}}
    waitfor {expr {[llength [.pane.left.tree children {}]]==3 && $shown eq {0} && $names eq {v(in) v(aux)} && [winfo exists .comparison]}}
    command run 1
    waitfor {expr {$shown eq {0} && $names eq {v(in) v(aux)}}}
    remote {
        set labels {}
        foreach row [.pane.left.tree children {}] {lappend labels [.pane.left.tree item $row -text]}
        if {[llength [lsearch -all -glob $labels {*文件 C.raw*}]]!=1 || ![string match {*文件 B.raw*文件 A.raw*文件 C.raw*} $labels]} {
            error "Source roots were duplicated or reordered: $labels"
        }
    }
    set modified [string map {{v(in)} {v(new)}} [readfile $sourceC]]
    set fd [open "$sourceC.new" w]; puts -nonewline $fd $modified; close $fd
    file rename -force "$sourceC.new" $sourceC
    remote {set currentRoot [browserItem $browserFile 0]; menuChoose $currentRoot {Update All WDF}}
    waitfor {expr {[winfo exists .__tk__messagebox.ok]}}
    remote {.__tk__messagebox.ok invoke}
    waitfor {expr {[winfo exists .fileinfo] && [string first {v(in)} [.fileinfo.body get 1.0 end]]>=0 && ![llength $shown] && $names eq {v(new) v(aux)}}}
    remote {
        .fileinfo.close invoke
        after 100 {.__tk__messagebox.ok invoke}
        menuChoose [browserItem $browserFile 0] {Close This File}
    }
    waitfor {expr {[llength [.pane.left.tree children {}]]==2 && [string first {文件 C.raw} $browserFiles]<0}}
    puts "X11 file menu passed: right-click targeting, title toggle/edit/copy, properties, directory table, disk reload, file chooser, confirmation, empty browser and reopen, matched signals across two plots, missing signals on reload"
    # Two differently scaled copies and an unrelated third file exercise actual plotted values.
    remote {
        after 100 {.__tk__messagebox.ok invoke}
        menuChoose [browserItem $browserFile 0] {Close All}
    }
    waitfor {expr {![llength $browserRoots]}}
    set data [readfile [file join $fixtures ramp.raw]]
    foreach {name body} [list reference.raw $data corner.raw [string map [list "\n 3\n" "\n 30\n" "v(out)" "v(aux)"] $data] excluded.raw $data] {
        set path [file join $work $name]
        set temp [dict get {reference.raw 25 corner.raw 85 excluded.raw 125} $name]
        set body [string map [list {Transient Analysis} "Transient Analysis · temp=$temp"] $body]
        set fd [open $path w]; puts -nonewline $fd $body; close $fd
        command browse_file $path
    }
    remote {menuChoose [browserItem 0 0] {File Grouping}}
    waitfor {expr {[winfo exists .filegroup.rows] && [.filegroup.rows size]==3}}
    remote {
        if {$groupUpdate || [llength [.filegroup.rows curselection]]} {error "Unexpected initial grouping selection"}
        .filegroup.buttons.select invoke
        if {[.filegroup.pick.params get 0] ne "temp"} {error "Sweep parameter list missing temp"}
        .filegroup.pick.params selection set 0
        .filegroup.pick.mode2 invoke
        set ::groupMin 20;set ::groupMax 90
        .filegroup.pick.apply invoke
        .filegroup.pick.ok invoke
    }
    waitfor {expr {[.filegroup.rows curselection] eq {0 1}}}
    remote {
        .filegroup.pick.cancel invoke
        .filegroup.buttons.group invoke
    }
    waitfor {expr {[string match {(1)*} [.filegroup.rows get 0]] && [string match {(1)*} [.filegroup.rows get 1]]}}
    remote {
        if {[string match {(1)*} [.filegroup.rows get 2]] || [llength $shown]} {error "Grouping changed unrelated files or plotted prematurely"}
        .filegroup.buttons.close invoke
    }
    command browse_scope 0 1
    remote {
        .pane.left.names selection set 0
        set box .pane.left.names
        lassign [$box bbox 0] x y w h
        set x [expr {$x+3}];set y [expr {$y+$h/2}]
        foreach delay {0 90} {
            event generate $box <ButtonPress-1> -x $x -y $y -time [expr {2000+$delay}]
            event generate $box <ButtonRelease-1> -x $x -y $y -time [expr {2030+$delay}]
        }
    }
    waitfor {expr {$overlay && [llength $shown]==2 && [llength $browserRows]==3 && $browserFile==0}}
    foreach {id value} {0 3 1 30} {
        remote [list request samples $id 0]
        waitfor [list expr "\[winfo exists .samples.table\] && \[lindex \[.samples.table item \[lindex \[.samples.table children {}\] end\] -values\] end\]==$value"]
        remote {destroy .samples}
    }
    command plot_signals 0 1
    waitfor {expr {[llength $shown]==3 && [llength $names]==3 && [string match {*v(out)*reference.raw*} [lindex $names 2]]}}
    remote {
        proc groupPanelLabels {} {
            set ys {}
            foreach name $::names {
                foreach item [.pane.chart find withtag wave] {
                    if {[.pane.chart type $item] eq "text" && [.pane.chart itemcget $item -text] eq $name} {
                        lappend ys [lindex [.pane.chart coords $item] 1];break
                    }
                }
            }
            if {[llength $ys] != 3 || [lindex $ys 1]-[lindex $ys 0] > 25 || [lindex $ys 2]-[lindex $ys 1] < 50} {
                error "Grouped signals are not split into independent panels: $ys"
            }
        }
        groupPanelLabels
    }
    set groupSession [file join $work group.wvr]
    remote [list request save $groupSession]; filecopyready $groupSession
    set embedded [file join $work group.wvs]
    remote [list request workspace $embedded];filecopyready $embedded
    command open $embedded
    waitfor {expr {$overlay && [llength $shown]==3}}
    remote {
        groupPanelLabels
        set root [browserItem $browserFile 0]
        set branch [.pane.left.tree children $root]
        if {[llength $branch]!=1 || [.pane.left.tree item [lindex $branch 0] -text] ne "toplevel"} {error "Embedded group fabricated scopes from source paths"}
    }
    remote {request browse_scope $browserFile 1}
    waitfor {expr {[llength $ids]==3 && $signalLabels eq $names && [string match {*v(in)*corner.raw*} [lindex [.pane.left.names get 0 end] 1]]}}
    command open $groupSession
    waitfor {expr {$overlay && [llength $shown]==3 && [string match {(1)*reference.raw*} [.pane.left.tree item [browserItem 0 0] -text]]}}
    remote {
        menuChoose [browserItem 0 0] {File Grouping}
    }
    waitfor {expr {[winfo exists .filegroup.rows]}}
    remote {
        .filegroup.rows selection set 1
        .filegroup.update invoke
        .filegroup.buttons.ungroup invoke
    }
    waitfor {expr {![string match {(1)*} [.filegroup.rows get 1]] && [llength $shown]==2 && [string first corner.raw $names]<0}}
    remote {.filegroup.buttons.close invoke}
    command open $groupSession
    waitfor {expr {$overlay && [llength $shown]==3}}
    remote {menuChoose [browserItem 0 0] {File Grouping}}
    waitfor {expr {[winfo exists .filegroup.rows]}}
    remote {
        if {!$groupUpdate} {.filegroup.update invoke}
        .filegroup.rows selection set 0
        .filegroup.buttons.ungroup invoke
    }
    waitfor {expr {[llength $shown]==1 && [string match {*v(in)*corner.raw*} [lindex $names 0]]}}
    remote {.filegroup.buttons.close invoke}
    set member [file join $work corner.raw]
    set before [readfile $member]
    remote [list request csv $member]
    waitfor {expr {!$requestBusy && ![llength $requests]}}
    if {[readfile $member] ne $before} {error "Comparison export overwrote a source file"}
    set f [open "$member.new" w]; puts -nonewline $f [string map [list "\n 30\n" "\n 42\n"] $before]; close $f
    file rename -force "$member.new" $member
    remote {menuChoose [browserItem 1 0] {Update WDF}}
    waitfor {expr {[winfo exists .__tk__messagebox.ok]}}
    remote {.__tk__messagebox.ok invoke}
    waitfor {expr {!$requestBusy && ![llength $requests]}}
    remote {request samples 0 0}
    waitfor {expr {[winfo exists .samples.table] && [lindex [.samples.table item [lindex [.samples.table children {}] end] -values] end]==42}}
    remote {destroy .samples; after 100 {.__tk__messagebox.ok invoke};menuChoose [browserItem 1 0] {Close This File}}
    waitfor {expr {[llength $browserRows]==2 && [string first corner.raw $browserFiles]<0}}
    puts "X11 File Grouping passed: real popup selection, grouped double-click, both sample values 3 and 30, independent panels, sweep range, excluded file, .wvr/.wvs restore, ungroup first member, protected export, reload to 42 and close source"
    puts "X11 passed: waveform navigation keys, RF zoom history, mouse, cursors, measurements, sample table, calculator, synchronized plots, portable session, PWL editing, CSV/SVG/MAT/PNG/PDF, digital signals, Polar/Smith geometry and RF session round-trip"
} message options]
catch {send -async $target {after idle {destroy .}}}
if {$result} {puts stderr [dict get $options -errorinfo];catch {exec kill {*}$children};exit 1}
exit 0
