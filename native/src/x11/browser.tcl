# Tk displays the scope indices and signal selections supplied by Rust.
set browserFile -1
set browserFiles {}
set browserRoots {}
set browserSources {}
set browserRows {}
set browserScope 0
set browserMembers {}
set browserCurrent {}
set browserVisible 1
set browserWidth 235
set browserContextSelection {}
set ids {}
proc browserItem {file scope} {return "f${file}s${scope}"}
proc setfiles {files roots sources rows active} {
    set tree .pane.left.tree
    if {$roots ne $::browserRoots || $rows ne $::browserRows} {
        $tree delete [$tree children {}]
        array unset ::scopeNodes
        array unset ::scopeChildren
        set ::browserContextSelection {}
        set ::browserRoots $roots
        foreach idx $rows {
            $tree insert {} end -id [browserItem $idx 0] -text [lindex $files $idx]
        }
    } elseif {$files ne $::browserFiles} {
        foreach i $rows {
            $tree item [browserItem $i 0] -text [lindex $files $i]
        }
    }
    set ::browserFiles $files
    set ::browserSources $sources
    set ::browserRows $rows
    if {[llength $rows] < [llength $files]} {
        if {![winfo ismapped .bar.runs]} {pack .bar.runs -side left -padx 3}
    } else {pack forget .bar.runs}
    if {$::browserFile != $active} {
        set ::ids {}
        .pane.left.names selection clear 0 end
    }
    set ::browserFile $active
    .bar.runs configure -values $files
    if {$active >= 0} {.bar.runs current $active} else {.bar.runs set {}}
}
proc emptybrowser {} {
    setfiles {} {} {} {} -1
    setnames {} {} {}
    set ::browserCurrent {}
    set ::browserScope 0
    set ::browserMembers {}
    set ::overlay 0
    set ::domain {0 1}
    set ::logx 0
    set ::radix Binary
    setrf Waveform Reflection 50 auto {}
    populate
}
proc browserExpand {file scope} {
    set tree .pane.left.tree
    set root [browserItem $file $scope]
    if {[$tree exists ${root}pending]} {$tree delete ${root}pending}
    if {![info exists ::scopeChildren($file,$scope)] || [llength [$tree children $root]]} return
    foreach child $::scopeChildren($file,$scope) {
        set key [browserItem $file $child]
        set node [lindex $::scopeNodes($file) $child]
        $tree insert $root end -id $key -text [lindex $node 2]
        if {[lindex $node 1] > $child+1} {$tree insert $key end -id ${key}pending}
    }
}
proc browsertree {nodes} {
    set file $::browserFile
    set tree .pane.left.tree
    set root [browserItem $file 0]
    if {![info exists ::scopeNodes($file)] || $::scopeNodes($file) ne $nodes} {
        $tree delete [$tree children $root]
        array unset ::scopeChildren "$file,*"
        set ::scopeNodes($file) $nodes
        for {set id 1} {$id<[llength $nodes]} {incr id} {
            lappend ::scopeChildren($file,[lindex $nodes $id 0]) $id
        }
        browserExpand $file 0
        $tree item $root -open true
    }
}
proc browsermembers {scope ids} {
    set file $::browserFile
    set tree .pane.left.tree
    set key [browserItem $file $scope]
    # Restore a nested scope even if its branch had not yet been opened in this widget.
    set parents {}
    for {set i $scope} {$i>0} {set i [lindex $::scopeNodes($file) $i 0]} {
        lappend parents [lindex $::scopeNodes($file) $i 0]
    }
    foreach i [lreverse $parents] {
        browserExpand $file $i
        $tree item [browserItem $file $i] -open true
    }
    set ::browserCurrent $key
    if {$::browserContextSelection eq {} && $key ni [$tree selection]} {$tree selection set $key; $tree see $key}
    set ::browserScope $scope
    set ::browserMembers $ids
    populate
}
proc browserSelected {} {
    set tree .pane.left.tree
    if {$::browserContextSelection ne {} && $::browserContextSelection in [$tree selection]} return
    set key [$tree focus]
    if {$key ni [$tree selection]} {set key [lindex [$tree selection] 0]}
    if {$key ne $::browserCurrent && [regexp {^f([0-9]+)s([0-9]+)$} $key -> f s]} {
        request browse_scope $f $s
    }
}
proc browserOpenBranch {} {
    if {[regexp {^f([0-9]+)s([0-9]+)$} [.pane.left.tree focus] -> f s]} {
        browserExpand $f $s
    }
}
proc browserSignalIds {} {
    set ids {}
    foreach pos [.pane.left.names curselection] {lappend ids [lindex $::ids $pos]}
    return $ids
}
proc browserPlotSelection {} {
    set ids [browserSignalIds]
    if {[llength $ids]} {request plot_signals $::browserFile {*}$ids}
}
proc browserPress {widget x y} {
    # Tk does not emit TreeviewSelect when a left click follows a popup on an
    # already-highlighted row. Complete that ordinary browse gesture explicitly.
    if {$widget eq ".pane.left.tree" && $::browserContextSelection ne {} &&
        [$widget identify row $x $y] eq $::browserContextSelection &&
        [regexp {^f([0-9]+)s([0-9]+)$} $::browserContextSelection -> file scope]} {
        request browse_scope $file $scope
    }
    set ::browserContextSelection {}
    set ::browserDrag {}
    if {$widget eq ".pane.left.names"} {
        set pos [$widget nearest $y]
        if {$pos eq {} || $pos<0 || ![llength [$widget bbox $pos]]} return
        lassign [$widget bbox $pos] _ top _ height
        if {$y<$top || $y>=$top+$height} return
        set ids [expr {$pos in [$widget curselection] ? [browserSignalIds] : [list [lindex $::ids $pos]]}]
        set ::browserDrag [list plot_signals $::browserFile {*}$ids]
    } elseif {[regexp {^f([0-9]+)s([0-9]+)$} [$widget identify row $x $y] -> f s]} {
        set ::browserDrag [list plot_scope $f $s]
    }
}
proc setfiletitles {on} { set ::browserShowTitles $on }
proc closefilereports {} {
    foreach w {.samples .measure .rf .parameter .stateye} {catch {destroy $w}}
}
proc copyfilelabel {label} {
    clipboard clear
    clipboard append -- $label
}
proc confirmfileupdate {action target paths} {
    if {[tk_messageBox -parent . -type okcancel -default cancel -icon question -title {Update WDF} \
        -message "Waveform file replaced. Load the new data?\n$paths"] eq "ok"} {
        request file_action $action $target confirmed
    }
}
proc closebrowserfiles {action target} {
    switch $action {
        close {set prompt {Close waveform file ?}}
        close_selected {
            catch {destroy .filechoice}
            toplevel .filechoice
            wm transient .filechoice .
            wm title .filechoice {Close Selected Files}
            listbox .filechoice.rows -selectmode extended -width 48 -height 9 -exportselection 0 -yscrollcommand {.filechoice.sy set}
            ttk::scrollbar .filechoice.sy -command {.filechoice.rows yview}
            set roots {}
            foreach idx $::browserRows {
                set id [lindex $::browserSources $idx]
                if {$id == 0 || $id in $roots} continue
                lappend roots $id
                .filechoice.rows insert end [lindex $::browserFiles $idx]
            }
            set source [lindex $::browserSources [lsearch -exact $::browserRoots $target]]
            set i [lsearch -exact $roots $source]
            .filechoice.rows selection set $i
            .filechoice.rows see $i
            ttk::button .filechoice.ok -text OK -command [list apply {{target roots} {
                set selected {}
                foreach i [.filechoice.rows curselection] {lappend selected [lindex $roots $i]}
                if {[llength $selected]} {request file_action close_selected $target {*}$selected}
                destroy .filechoice
            }} $target $roots]
            ttk::button .filechoice.cancel -text Cancel -command {destroy .filechoice}
            grid .filechoice.rows .filechoice.sy -sticky nsew
            grid .filechoice.ok .filechoice.cancel -pady 4
            grid rowconfigure .filechoice 0 -weight 1
            grid columnconfigure .filechoice 0 -weight 1
            bind .filechoice <Escape> {destroy .filechoice; break}
            return
        }
        close_all {set prompt {Close all waveform files ?}}
    }
    if {[tk_messageBox -parent . -icon question -type okcancel -default cancel -message $prompt] eq "ok"} {
        request file_action $action $target
    }
}
proc editfiletitle {file value} {
    catch {destroy .filetitle}
    toplevel .filetitle
    wm title .filetitle {Edit Title}
    wm transient .filetitle .
    set ::fileTitleText $value
    ttk::entry .filetitle.value -width 40 -textvariable ::fileTitleText
    ttk::button .filetitle.ok -text OK -command [list apply {{file} {
        request file_action title $file $::fileTitleText
        destroy .filetitle
    }} $file]
    ttk::button .filetitle.cancel -text Cancel -command {destroy .filetitle}
    pack .filetitle.value -side top -fill x -padx 8 -pady 8
    pack .filetitle.cancel .filetitle.ok -side right -padx 4 -pady 4
    bind .filetitle <Return> {.filetitle.ok invoke; break}
    bind .filetitle <Escape> {destroy .filetitle; break}
    .filetitle.value selection range 0 end
    focus .filetitle.value
}
proc fileinfo {title contents} {
    catch {destroy .fileinfo}
    toplevel .fileinfo
    wm title .fileinfo $title
    wm transient .fileinfo .
    text .fileinfo.body -width 68 -height 14 -wrap none -yscrollcommand {.fileinfo.sy set} -xscrollcommand {.fileinfo.sx set}
    ttk::scrollbar .fileinfo.sy -orient vertical -command {.fileinfo.body yview}
    ttk::scrollbar .fileinfo.sx -orient horizontal -command {.fileinfo.body xview}
    .fileinfo.body insert end $contents
    .fileinfo.body configure -state disabled
    ttk::button .fileinfo.close -text Close -command {destroy .fileinfo}
    grid .fileinfo.body .fileinfo.sy -sticky nsew
    grid .fileinfo.sx -sticky ew
    grid .fileinfo.close -pady 4
    grid rowconfigure .fileinfo 0 -weight 1
    grid columnconfigure .fileinfo 0 -weight 1
}
proc browserFileMenu {tree x y X Y} {
    set row [$tree identify row $x $y]
    if {![regexp {^f([0-9]+)s([0-9]+)$} $row -> index scope]} return
    set target [lindex $::browserRoots $index]
    if {[lindex $::browserSources $index] == 0} return
    set ::browserContextSelection $row
    if {$scope == 0} {
        set ::browserMembers {}
        populate
    }
    if {$row ni [$tree selection]} {$tree selection set $row}
    $tree focus $row
    set m .filemenu
    catch {destroy $m}
    menu $m -tearoff 0
    foreach {label action} {
        {Update WDF} update {Update All WDF} update_all
        {Close This File} close {Close Selected Files} close_selected {Close All} close_all
        {Set as Source of Plotted Signals} source
    } {
        if {$action in {update_all close_all} && [llength [lsort -unique [lsearch -all -inline -not -exact $::browserSources 0]]] <= 1} continue
        set command [list request file_action $action $target]
        if {[string match close* $action]} {set command [list closebrowserfiles $action $target]}
        $m add command -label $label -command $command
    }
    $m add separator
    $m add command -label [expr {$::browserShowTitles ? "Hide Title" : "Show Title"}] -command [list request file_action show_titles $target]
    $m add command -label {Edit Title} -command [list request file_action edit_title $target]
    $m add command -label {Copy Label} -command [list copyfilelabel [$tree item $row -text]]
    $m add separator
    $m add command -label {Directory/File Table} -command [list request file_action directories $target]
    $m add command -label {WDF Properties} -command [list request file_action properties $target]
    tk_popup $m $X $Y
}
proc browserRelease {X Y} {
    if {[info exists ::browserDrag] && [llength $::browserDrag] &&
        [winfo containing $X $Y] eq ".pane.chart"} {
        request {*}$::browserDrag
    }
    unset -nocomplain ::browserDrag
}
proc browserShow {} {
    if {$::browserVisible} {
        .pane insert 0 .pane.left -weight 0
        .pane sashpos 0 $::browserWidth
    } else {
        set ::browserWidth [.pane sashpos 0]
        .pane forget .pane.left
        focus .pane.chart
    }
}
