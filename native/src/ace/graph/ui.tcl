# Tk supplies the native window and event loop. Rust supplies the object model and plot geometry.
# Prefer the Tk belonging to the active Tcl runtime, including relocatable app bundles.
apply {{} {
    set dir [file join [file dirname [info library]] tk[info tclversion]]
    set index [file join $dir pkgIndex.tcl]
    if {[file isfile $index]} {
        if {![info exists ::env(TK_LIBRARY)] && ![info exists ::tk_library] && [file isfile [file join $dir tk.tcl]]} {
            set ::tk_library $dir
        }
        source $index
    }
}}
package require Tk
namespace eval ::waveformstudio {
    variable version -1
    variable views {}
    variable files {}
    variable catalog {}
    variable signals {}
    variable choices {}
    variable panels {}
    variable active {}
    variable selection {}
    variable rendered
    variable pendingRefresh {}
    variable prefs [dict create grid_brightness normal signame_align left gui_font small]
    variable exitStatus {}
}
wm title . {Waveform Studio · ACE}
wm geometry . 1040x640
ttk::frame .tools -padding 6
pack .tools -side top -fill x
ttk::button .tools.open -text Open -command ::waveformstudio::open
ttk::button .tools.new -text {New view} -command {sx_new_wv; ::waveformstudio::refresh}
ttk::combobox .tools.view -state readonly -width 24
ttk::button .tools.fit -text {Fit panel} -command {set p [sx_current_panel]; if {$p ne "NULL"} {wvs_chart_autoscale $p; ::waveformstudio::refresh}}
ttk::button .tools.save -text {Save session} -command {set p [tk_getSaveFile -defaultextension .sx]; if {$p ne ""} {sx_save_session $p -relpath}}
pack .tools.open .tools.new .tools.view .tools.fit .tools.save -side left -padx 3
bind .tools.view <<ComboboxSelected>> {wvs_chart_select [lindex $::waveformstudio::views [.tools.view current]]; ::waveformstudio::refresh}
ttk::panedwindow .body -orient horizontal
pack .body -fill both -expand 1
ttk::frame .body.library -padding 5
ttk::label .body.library.label -text Signals
listbox .body.library.list -exportselection 0 -width 20 -selectmode extended
ttk::button .body.library.add -text {Add selected} -command ::waveformstudio::add
pack .body.library.label -anchor w
pack .body.library.list -fill both -expand 1
pack .body.library.add -fill x
bind .body.library.list <Double-Button-1> ::waveformstudio::add
ttk::frame .body.plot
.body add .body.library -weight 0
.body add .body.plot -weight 1
proc ::waveformstudio::open {} {
    set path [tk_getOpenFile]
    if {$path eq ""} return
    if {[string equal -nocase [file extension $path] .sx]} {
        sx_load_session $path
    } else {
        sx_open_sim_file_read $path
    }
    refresh
}
proc ::waveformstudio::add {} {
    variable signals
    set waves {}
    foreach i [.body.library.list curselection] {lappend waves [lindex $signals $i]}
    if {[llength $waves]} {sx_display $waves; refresh}
}
proc ::waveformstudio::library {} {
    variable files
    variable signals
    variable catalog
    set files [sx_wdf_info opened]
    set signature [wvs_chart_library_version]
    if {$catalog eq $signature} return
    set catalog $signature
    set entries [wvs_chart_library]
    if {[info commands ::waveformstudio::desktop::indexLibrary] ne ""} {::waveformstudio::desktop::indexLibrary $entries;return}
    set signals {}
    set names {}
    foreach entry $entries {
        lassign $entry id name
        lappend signals $id
        lappend names $name
    }
    .body.library.list delete 0 end
    if {[llength $names]} {.body.library.list insert end {*}$names}

}
proc ::waveformstudio::coordinate {a t} {
    lassign $a lo hi label scale grid
    if {$scale eq "log" && $hi>$lo && $lo>0} {return [expr {exp(log($lo)+(log($hi)-log($lo))*$t)}]}
    return [expr {$lo+($hi-$lo)*$t}]
}
proc ::waveformstudio::queueRefresh {} {
    variable pendingRefresh
    if {$pendingRefresh eq ""} {set pendingRefresh [after idle ::waveformstudio::refresh]}
}
proc ::waveformstudio::refresh {} {
    variable pendingRefresh
    if {$pendingRefresh ne ""} {after cancel $pendingRefresh; set pendingRefresh {}}
    variable rendered
    variable views
    variable panels
    variable version
    variable active
    if {![winfo exists .body.plot]} return
    library
    set version [wvs_chart_version]
    lassign [wvs_chart_scene] active names title specs
    set views {}; set titles {}
    foreach tab $names {lassign $tab key name; lappend views $key; lappend titles $name}
    .tools.view configure -values $titles
    if {$active ne ""} {.tools.view current [lsearch -exact $views $active]} else {.tools.view set {}}
    wm title . [expr {$title eq "" ? "Waveform Studio · ACE" : "$title · Waveform Studio"}]
    set old $panels
    set panels {}
    foreach spec $specs {
        lassign $spec id name row col
        set canvas .body.plot.$id
        lappend panels $id
        set rendered($id) $spec
        if {![winfo exists $canvas]} {
            canvas $canvas -width 360 -height 200 -background #101b24 -highlightthickness 0
            bind $canvas <Configure> [list ::waveformstudio::draw $id]
            bind $canvas <Button-1> [list ::waveformstudio::desktop::mark $id %x %y]
            bind $canvas <MouseWheel> [list ::waveformstudio::zoom $id %x %D]
            bind $canvas <Button-4> [list ::waveformstudio::zoom $id %x 1]
            bind $canvas <Button-5> [list ::waveformstudio::zoom $id %x -1]
        }
        grid $canvas -row [expr {$row-1}] -column [expr {$col-1}] -sticky nsew -padx 1 -pady 1
        draw $id
    }
    foreach k $old {if {$k ni $panels} {destroy .body.plot.$k; unset -nocomplain rendered($k)}}
    lassign [grid size .body.plot] nc nr
    for {set i 0} {$i<$nc} {incr i} {grid columnconfigure .body.plot $i -weight [expr {[llength [grid slaves .body.plot -column $i]]!=0}]}
    for {set i 0} {$i<$nr} {incr i} {grid rowconfigure .body.plot $i -weight [expr {[llength [grid slaves .body.plot -row $i]]!=0}]}
}
proc ::waveformstudio::draw {id} {
    variable rendered
    set c .body.plot.$id
    if {![info exists rendered($id)] || ![winfo exists $c]} return
    lassign $rendered($id) id name row col xa ya cursors lines readings notes
    set w [winfo width $c]; set h [winfo height $c]
    if {$w<100 || $h<70} return
    set left 69; set top 30; set right [expr {$w-17}]; set bottom [expr {$h-32}]
    set dx [expr {$right-$left}]; set dy [expr {$bottom-$top}]
    set brightness [dict get $::waveformstudio::prefs grid_brightness]
    set gridColor [expr {$brightness eq "low" ? "#232f39" : "#324452"}]
    $c delete all
    set chart [wvs_chart_plane $id]
    if {$chart ne ""} {
        lassign $chart radius paths
        set cx [expr {($left+$right)*0.5}]; set cy [expr {($top+$bottom)*0.5}]
        set dx [expr {min($dx,$dy)}]; set dy $dx
        set left [expr {$cx-$dx*0.5}]; set right [expr {$left+$dx}]
        set top [expr {$cy-$dy*0.5}]; set bottom [expr {$top+$dy}]
        set xa [list [expr {-$radius}] $radius Re linear off]
        set ya [list [expr {-$radius}] $radius Im linear off]
        foreach path $paths {
            set coords {}
            foreach {u v} $path {lappend coords [expr {$left+$u*$dx}] [expr {$top+$v*$dy}]}
            if {[llength $coords]>=4} {$c create line {*}$coords -fill #435b6c -tags plane_grid}
        }
    }
    foreach axis {x y} a [list $xa $ya] {
        for {set i 0} {$i<=4} {incr i} {
            set frac [expr {$i/4.0}]
            set label [format %.3g [coordinate $a $frac]]
            if {$axis eq "x"} {
                set x [expr {$left+$frac*$dx}]
                if {$brightness ne "off" && [lindex $a 4] ne "off"} {$c create line $x $top $x $bottom -fill $gridColor -tags gridline}
                $c create text $x [expr {$bottom+12}] -text $label -fill #a9bdc9 -tags ticklabel
            } else {
                set y [expr {$bottom-$frac*$dy}]
                if {$brightness ne "off" && [lindex $a 4] ne "off"} {$c create line $left $y $right $y -fill $gridColor -tags gridline}
                $c create text [expr {$left-5}] $y -text $label -anchor e -fill #a9bdc9 -tags ticklabel
            }
        }
    }
    set rhs [wvs_chart_right_axis $id]
    if {[llength $rhs]} {
        lassign $rhs rlo rhi label
        for {set i 0} {$i<=4} {incr i} {
            set frac [expr {$i/4.0}]
            $c create text [expr {$right-4}] [expr {$bottom-$frac*$dy}] -anchor e -text [format %.3g [expr {$rlo+($rhi-$rlo)*$frac}]] -fill #a6e3bc -tags {ticklabel rightaxis}
        }
        $c create text $right 12 -text $label -fill #a6e3bc -anchor e -tags {ticklabel rightaxis}
    }
    $c create rectangle $left $top $right $bottom -outline #647e8c
    set mask [wvs_chart_eye_mask $id]
    if {[llength $mask] && ![lindex $mask 1]} {::waveformstudio::desktop::drawMask $c $mask $left $top $dx $dy}
    foreach line $lines {
        lassign $line key text color style thickness samples
        set dash [lindex {{} {6 3} {2 3} {6 3 2 3} {10 4} {3 2} {8 3 2 3} {8 3 2 3 2 3} {10 3 5 3}} $style]
        foreach segment [wvs_chart_points $key $dx] {
            set coords {}
            foreach {u v} $segment {
                lappend coords [expr {$left+$u*$dx}] [expr {$top+$v*$dy}]
            }
            if {$samples} {foreach {x y} $coords {
                if {$x>=$left && $x<=$right && $y>=$top && $y<=$bottom} {$c create oval [expr {$x-2}] [expr {$y-2}] [expr {$x+2}] [expr {$y+2}] -fill $color -outline {} -tags samples}
            }}
            if {[llength $coords]>=4} {$c create line {*}$coords -width $thickness -fill $color -dash $dash -tags [list trace $key]}
            if {[llength $coords]==2} {
                lassign $coords x y
                $c create oval [expr {$x-2}] [expr {$y-2}] [expr {$x+2}] [expr {$y+2}] -fill $color -outline {} -tags [list trace $key]
            }
        }
    }
    if {[llength $mask] && [lindex $mask 1]} {::waveformstudio::desktop::drawMask $c $mask $left $top $dx $dy}
    # Mask geometry outside the axes and keep tick labels above the masks.
    foreach box [list [list 0 0 $w $top] [list 0 $bottom $w $h] [list 0 $top $left $bottom] [list $right $top $w $bottom]] {
        $c create rectangle {*}$box -fill #101b24 -outline {}
    }
    $c raise ticklabel
    lassign [dict get [dict create left [list 8 w] right [list [expr {$w-8}] e] center [list [expr {$w/2}] center]] [dict get $::waveformstudio::prefs signame_align]] cx anchor
    ::waveformstudio::desktop::caption $c $cx $anchor $name $lines $xa $ya
    foreach cur $cursors {lassign $cur value pos; if {$pos>=0 && $pos<=1} {
        set x [expr {$left+$pos*$dx}]; $c create line $x $top $x $bottom -fill #f1b879 -dash {3 2} -tags cursor
        $c create text [expr {$x+4}] [expr {$top+5}] -anchor nw -text [format %.4g $value] -fill #f1b879
    }}
    foreach note $notes {
        lassign $note kind txt a b color vertical anchored large border screen
        set y [expr {$top+$b*$dy}]
        if {$kind eq "horizontal"} {
            if {$b<0 || $b>1} continue
            $c create line $left $y $right $y -fill $color -dash {6 4} -tags drawing
            if {$txt ne ""} {$c create text [expr {$left+8}] $y -text $txt -fill $color -anchor sw -tags drawing}
        } else {
            set x [expr {$left+$a*$dx}]
            if {$screen} {set x $a; set y $b}
            set item [$c create text $x $y -text $txt -fill $color -angle [expr {$vertical ? 90 : 0}] -anchor sw -font [list Helvetica [expr {$large ? 13 : 10}]] -tags drawing]
            if {$border} {set box [$c create rectangle {*}[$c bbox $item] -outline $color -tags drawing]; $c lower $box $item}
            if {$anchored} {$c create oval [expr {$x-2}] [expr {$y-2}] [expr {$x+2}] [expr {$y+2}] -fill $color -tags drawing}
        }
    }
    if {[llength $readings]} {$c create text [expr {$right-5}] [expr {$top+5}] -anchor ne -text [join $readings "\n"] -fill #fece87 -tags readout}
}
proc ::waveformstudio::fraction {id pixel} {
    return [expr {max(0.,min(1.,($pixel-69.)/max(1,[winfo width .body.plot.$id]-86)))}]
}
proc ::waveformstudio::at {id pixel} {
    variable rendered
    return [coordinate [lindex $rendered($id) 4] [fraction $id $pixel]]
}
proc ::waveformstudio::cursor {id pixel} {
    focus .body.plot.$id
    sx_current_panel $id
    sx_add_cursor $id [at $id $pixel]
    refresh
}
proc ::waveformstudio::zoom {id pixel delta} {
    if {[sx_get_panel_type $id] in {smith polar}} {
        wvs_chart_rf_zoom $id [expr {$delta>0?0.8:1.25}]
        queueRefresh
        return
    }
    variable rendered
    sx_current_panel $id
    set f [expr {$delta>0 ? 0.8 : 1.25}]
    # Other wheel events may have changed the model since the last paint.
    lassign [sx_get_x_range $id] lo hi
    set axis [lreplace [lindex $rendered($id) 4] 0 1 $lo $hi]
    set anchor [coordinate $axis [fraction $id $pixel]]
    set a [expr {$anchor+($lo-$anchor)*$f}]; set b [expr {$anchor+($hi-$anchor)*$f}]
    if {$a<$b} {sx_set_x_range $id $a $b; queueRefresh}
}
proc ::waveformstudio::poll {} {
    variable files
    variable version
    if {![winfo exists .body.plot]} return
    if {$version != [wvs_chart_version] || $files ne [sx_wdf_info opened]} {refresh}
    after 50 ::waveformstudio::poll
}
# An explicit ACE update flushes the window even while a synchronous script is running.
proc ::waveformstudio::updated {command status result operation} {
    if {$status == 0} {refresh; update idletasks}
}
trace add execution sx_update_wv leave ::waveformstudio::updated
rename exit ::waveformstudio::batch_exit
proc exit {{code 0}} {
    set ::waveformstudio::exitStatus [expr {int($code)}]
    if {[winfo exists .]} {destroy .}
    ::waveformstudio::batch_exit $code
}
proc bgerror {message} {
    if {[lrange $::errorCode 0 1] eq {WAVEFORM EXIT}} return
    puts stderr $::errorInfo
}
::waveformstudio::poll
update idletasks
