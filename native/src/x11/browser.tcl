# Tk displays the scope indices and signal selections supplied by Rust.
set browserFile -1
set browserFiles {}
set browserScope 0
set browserMembers {}
set browserCurrent {}
set browserVisible 1
set browserWidth 235
set ids {}
proc browserItem {file scope} {return "f${file}s${scope}"}
proc setfiles {files active} {
    set tree .pane.left.tree
    if {$files ne $::browserFiles} {
        $tree delete [$tree children {}]
        array unset ::scopeNodes
        array unset ::scopeChildren
        set ::browserFiles $files
        set idx 0
        foreach label $files {
            $tree insert {} end -id [browserItem $idx 0] -text $label
            incr idx
        }
    }
    if {$::browserFile != $active} {
        set ::ids {}
        .pane.left.names selection clear 0 end
    }
    set ::browserFile $active
    .bar.runs configure -values $files
    .bar.runs current $active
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
    if {[$tree selection] ne $key} {$tree selection set $key; $tree see $key}
    set ::browserScope $scope
    set ::browserMembers $ids
    populate
}
proc browserSelected {} {
    set key [.pane.left.tree selection]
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
