namespace eval ::waveformstudio::desktop {
    variable geometry {}
    variable status {}
    variable selected {}
    variable picker {}
    variable picked {}
}
proc sx_raise_app {} {wm deiconify .; raise .; focus -force .; return {}}
proc sx_show_minimized {} {wm iconify .; return {}}
proc sx_show_maximized {} {
    if {$::waveformstudio::desktop::geometry eq ""} {set ::waveformstudio::desktop::geometry [wm geometry .]}
    if {[catch {wm state . zoomed}]} {
        wm geometry . [format {%dx%d+0+0} [winfo screenwidth .] [winfo screenheight .]]
    }
    return {}
}
proc sx_show_normal {} {
    wm state . normal
    if {$::waveformstudio::desktop::geometry ne ""} {
        wm geometry . $::waveformstudio::desktop::geometry
        set ::waveformstudio::desktop::geometry {}
    }
    return {}
}
proc sx_resize_window {width height} {
    if {![string is integer -strict $width] || ![string is integer -strict $height] || $width<=0 || $height<=0} {error "window needs positive integer dimensions"}
    wm geometry . ${width}x${height}
    return {}
}
proc sx_display_message {message} {set ::waveformstudio::desktop::status $message; return {}}
ttk::label .status -anchor w -textvariable ::waveformstudio::desktop::status
pack .status -before .body -side bottom -fill x -padx 6
proc sx_expand_hierarchy {source} {
    set key [wvs_chart_resolve_wave $source]
    ::waveformstudio::library
    ::waveformstudio::desktop::reveal $key
    set row [lsearch -exact $::waveformstudio::signals $key]
    if {$row<0} {error "waveform is absent from the signal browser"}
    if {".body.library" ni [.body panes]} {.body insert 0 .body.library -weight 0}
    .body.library.list selection clear 0 end
    .body.library.list selection set $row
    .body.library.list activate $row
    .body.library.list see $row
    focus .body.library.list
    return {}
}
proc ::waveformstudio::desktop::complete {widget} {
    set start [$widget index insert]
    set before [string range [$widget get] 0 [expr {$start-1}]]
    if {![regexp {(?:^|[;\s\[])([[:alnum:]_:]+)$} $before -> prefix]} return
    set names [concat [info commands ::${prefix}*] [dict keys $::waveformstudio::commandNames ${prefix}*]]
    set names [lsort -unique [lmap n $names {string trimleft $n :}]]
    if {![llength $names]} {bell;return}
    set first [lindex $names 0];set last [lindex $names end]
    set n [string length $prefix]
    while {$n<[string length $first] && [string index $first $n] eq [string index $last $n]} {incr n}
    if {$n>[string length $prefix] || [llength $names]==1} {
        set pad [expr {[llength $names]==1 ? " " : ""}]
        $widget insert $start [string range $first [string length $prefix] [expr {$n-1}]]$pad
    } else {
        sx_display_message [join [lrange $names 0 39] {   }]
    }
}
proc ::waveformstudio::desktop::consoleBindings {args} {
    if {[winfo exists .console.cmd]} {bind .console.cmd <Tab> {::waveformstudio::desktop::complete %W;break}}
}
trace add execution ::waveformstudio::console::show leave ::waveformstudio::desktop::consoleBindings
proc sx_get_sel_line {parent} {
    if {[catch {sx_get_wv_of_panel $parent}] && [catch {sx_first_panel $parent}]} {error "invalid panel or view"}
    if {![dict exists $::waveformstudio::desktop::selected $parent]} {return {}}
    set line [dict get $::waveformstudio::desktop::selected $parent]
    if {![sx_is_obj $line]} {dict unset ::waveformstudio::desktop::selected $parent;return {}}
    return $line
}
proc ::waveformstudio::desktop::unselect {cmd status result op} {
    variable selected
    if {$status} return
    set view [lindex $cmd 1]
    for {set p [sx_first_panel $view]} {$p ne "NULL"} {set p [sx_next_panel $p]} {dict unset selected $p}
    dict unset selected $view
    ::waveformstudio::refresh
}
trace add execution sx_wv_dsel leave ::waveformstudio::desktop::unselect
proc ::waveformstudio::desktop::mark {p x y} {
    variable selected
    variable picker
    variable picked
    set view [sx_get_wv_of_panel $p]
    set c .body.plot.$p
    set hit {};set legend 0
    foreach item [lreverse [$c find overlapping [expr {$x-3}] [expr {$y-3}] [expr {$x+3}] [expr {$y+3}]]] {
        foreach tag [$c gettags $item] {
            if {[string match chart_line_* $tag]} {set hit $tag;set legend [expr {"legend" in [$c gettags $item]}];break}
        }
        if {$hit ne ""} break
    }
    if {$picker ne ""} {if {$view eq $picker && $hit ne ""} {set picked $hit};return}
    set pos [lrange $::waveformstudio::rendered($p) 2 3]
    sx_select_panel $view [join $pos :]
    if {$hit ne ""} {
        dict set selected $p $hit;dict set selected $view $hit
        if {$legend} {::waveformstudio::refresh} else {::waveformstudio::cursor $p $x}
    } else {::waveformstudio::cursor $p $x}
}
proc sx_select_line {view} {
    if {$::waveformstudio::desktop::picker ne ""} {error "another line pick is active"}
    set target {}
    for {set p [sx_first_panel $view]} {$p ne "NULL"} {set p [sx_next_panel $p]} {
        if {[sx_first_line $p] ne "NULL"} {set target $p;break}
    }
    if {$target eq ""} {error "view has no selectable line"}
    sx_current_wv $view
    ::waveformstudio::refresh
    set old $::waveformstudio::desktop::status
    set ::waveformstudio::desktop::picker $view
    set ::waveformstudio::desktop::picked {}
    set escape [bind . <Escape>]
    bind . <Escape> {set ::waveformstudio::desktop::picked NULL;break}
    set canvas .body.plot.$target
    set onDestroy [bind $canvas <Destroy>]
    bind $canvas <Destroy> [join [list $onDestroy {set ::waveformstudio::desktop::picked NULL}] "\n"]
    focus $canvas
    try {
        sx_display_message {Click a trace or legend to select a line. Press Escape to cancel.}
        vwait ::waveformstudio::desktop::picked
        return $::waveformstudio::desktop::picked
    } finally {
        set ::waveformstudio::desktop::picker {}
        sx_display_message $old
        if {[winfo exists $canvas]} {bind $canvas <Destroy> $onDestroy}
        if {[winfo exists .]} {bind . <Escape> $escape}
    }
}
proc ::waveformstudio::desktop::caption {c cx anchor title lines xa ya} {
    set labels {};if {$title ne ""} {lappend labels [list {} $title]}
    foreach line $lines {lappend labels [list [lindex $line 0] [lindex $line 1]]}
    foreach axis {x y} a [list $xa $ya] {if {[lindex $a 2] ne ""} {lappend labels [list {} "$axis: [lindex $a 2]"]}}
    set font TkDefaultFont;set gap [font measure $font {    }]
    set width [expr {max(0,[llength $labels]-1)*$gap}]
    foreach label $labels {incr width [font measure $font [lindex $label 1]]}
    set x [expr {$anchor eq "e" ? $cx-$width : $anchor eq "center" ? $cx-$width/2 : $cx}]
    set p [winfo name $c]
    set selected [sx_get_sel_line $p]
    foreach part $labels {
        lassign $part key name
        set w [font measure $font $name]
        set offset [expr {$anchor eq "e" ? $w : $anchor eq "center" ? $w/2 : 0}]
        set tags signalcaption
        if {$key ne ""} {lappend tags legend $key}
        $c create text [expr {$x+$offset}] 12 -text $name -anchor $anchor -font $font -fill [expr {$key ne "" && $selected eq $key ? "#ffda82" : "#e1e8ed"}] -tags $tags
        incr x [expr {$w+$gap}]
    }
}
proc ::waveformstudio::desktop::xml {s} {
    return [string map [list & {&amp;} < {&lt;} > {&gt;} \" {&quot;}] $s]
}
proc ::waveformstudio::desktop::color {c source} {
    if {$source eq ""} {return none}
    lassign [winfo rgb $c $source] r g b
    return [format "#%02x%02x%02x" [expr {$r/257}] [expr {$g/257}] [expr {$b/257}]]
}
proc ::waveformstudio::desktop::canvasSvg {c} {
    set out [format {<rect width="%d" height="%d" fill="%s"/>} [winfo width $c] [winfo height $c] [color $c [$c cget -background]]]
    foreach item [$c find all] {
        set type [$c type $item]
        set coords [$c coords $item]
        if {[$c itemcget $item -state] eq "hidden"} continue
        lassign $coords x y x2 y2
        switch -- $type {
            line - polygon - oval - rectangle {
                set fill [color $c [$c itemcget $item -fill]]
                set stroke [expr {$type eq "line" ? $fill : [color $c [$c itemcget $item -outline]]}]
                if {$type eq "line"} {set fill none}
                set width [$c itemcget $item -width]
                if {$width==0} {set stroke none}
                set style [format { fill="%s" stroke="%s" stroke-width="%g"} $fill $stroke $width]
                set dash [$c itemcget $item -dash]
                if {[regexp {^[0-9 ]+$} $dash]} {append style [format { stroke-dasharray="%s"} [join $dash ,]]}
                if {$type in {line polygon}} {
                    set tag [expr {$type eq "line" ? "polyline" : "polygon"}]
                    append out [format {<%s points="%s"%s/>} $tag [join $coords { }] $style]
                } elseif {$type eq "rectangle"} {
                    append out [format {<rect x="%g" y="%g" width="%g" height="%g"%s/>} $x $y [expr {$x2-$x}] [expr {$y2-$y}] $style]
                } else {
                    append out [format {<ellipse cx="%g" cy="%g" rx="%g" ry="%g"%s/>} [expr {($x+$x2)/2}] [expr {($y+$y2)/2}] [expr {($x2-$x)/2}] [expr {($y2-$y)/2}] $style]
                }
            }
            text {
                set font [$c itemcget $item -font];set label [$c itemcget $item -text]
                set anchor [$c itemcget $item -anchor];set asc [font metrics $font -ascent];set step [font metrics $font -linespace]
                set rows [split $label "\n"]
                set top [expr {[string match n* $anchor] ? $y : [string match s* $anchor] ? $y-$step*[llength $rows] : $y-$step*[llength $rows]/2.}]
                set side [expr {[string match *w $anchor] ? "start" : [string match *e $anchor] && $anchor ne "center" ? "end" : "middle"}]
                set size [font actual $font -size];if {$size>0} {set size [expr {$size*[tk scaling]}]} else {set size [expr {abs($size)}]}
                set fill [color $c [$c itemcget $item -fill]]
                set rotate [$c itemcget $item -angle]
                foreach row $rows {
                    append out [format {<text x="%g" y="%g" text-anchor="%s" font-family="%s" font-size="%g" fill="%s" transform="rotate(%g %g %g)">%s</text>} $x [expr {$top+$asc}] $side [xml [font actual $font -family]] $size $fill [expr {-$rotate}] $x $y [xml $row]]
                    set top [expr {$top+$step}]
                }
            }
        }
    }
    return $out
}
proc ::waveformstudio::desktop::snapshot {view path format header maxHeight} {
    set previous [sx_current_wv]
    try {
        sx_current_wv $view
        sx_update_wv $view
        update idletasks
        set width [winfo width .body.plot];set height [winfo height .body.plot]
        if {$width<2 || $height<2 || ![llength $::waveformstudio::panels]} {error "view has no rendered panels"}
        set title [lindex [wvs_chart_scene] 2]
        set margin [expr {$header && $title ne "" ? 24 : 0}]
        incr height $margin
        set scaled [expr {$maxHeight>0 ? min($height,$maxHeight) : $height}]
        set svg [format {<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" viewBox="0 0 %d %d"><rect width="%d" height="%d" fill="#101b24"/>} [expr {max(1,round($width*double($scaled)/$height))}] $scaled $width $height $width $height]
        if {$margin} {append svg [format {<text x="8" y="17" fill="white" font-family="sans-serif" font-size="14">%s</text>} [xml $title]]}
        foreach panel $::waveformstudio::panels {
            set c .body.plot.$panel
            append svg [format {<g transform="translate(%d %d)">%s</g>} [winfo x $c] [expr {[winfo y $c]+$margin}] [canvasSvg $c]]
        }
        append svg {</svg>}
        wvs_chart_write_image $path $format $svg
    } finally {
        if {$previous ne $view && $previous ne "NULL"} {sx_current_wv $previous;::waveformstudio::refresh}
    }
    return {}
}
proc ::waveformstudio::desktop::saveFormat {view path allowed} {
    set ext [string tolower [string range [file extension $path] 1 end]]
    if {$ext ni $allowed} {error "expected [join $allowed { or }] filename"}
    snapshot $view $path $ext 1 0
}
proc sx_dump_png {view path} {::waveformstudio::desktop::saveFormat $view $path png}
proc sx_dump_jpeg {view path} {::waveformstudio::desktop::saveFormat $view $path {jpg jpeg}}
proc sx_print_ps {view path} {::waveformstudio::desktop::saveFormat $view $path {eps ps}}
proc sx_dump_wv {view path args} {
    set header 1;set limit 0
    while {[llength $args]} {
        set opt [lindex $args 0];set args [lrange $args 1 end]
        switch -- $opt {
            -noheader {set header 0}
            -maxheight {
                set limit [lindex $args 0];set args [lrange $args 1 end]
                if {![string is integer -strict $limit] || $limit<=0} {error "expected positive maximum image height"}
            }
            default {error "unsupported snapshot option $opt"}
        }
    }
    ::waveformstudio::desktop::snapshot $view $path jpeg $header $limit
}
namespace eval ::waveformstudio::desktop {
    variable libraryRows {}
    variable groups {}
    variable scopeOf {}
    variable currentScope {}
}
ttk::treeview .body.library.tree -show tree -height 4 -selectmode browse
proc ::waveformstudio::desktop::filterScope {{force 0}} {
    variable currentScope
    variable libraryRows
    variable scopeOf
    set tree .body.library.tree
    set scope [$tree selection]
    if {!$force && $scope eq $currentScope} return
    set currentScope $scope
    set names {};set ::waveformstudio::signals {}
    foreach row $libraryRows {
        lassign $row id name
        if {$scope ni {{} all}} {
            set group [dict get $scopeOf $id]
            while {$group ne "" && $group ne $scope} {set group [$tree parent $group]}
            if {$group ne $scope} continue
        }
        lappend ::waveformstudio::signals $id;lappend names $name
    }
    .body.library.list delete 0 end
    if {[llength $names]} {.body.library.list insert end {*}$names}
}
proc ::waveformstudio::desktop::indexLibrary {rows} {
    variable libraryRows
    variable groups
    variable scopeOf
    set tree .body.library.tree
    set prev {}
    if {[llength [$tree selection]]} {set prev [$tree item [$tree selection] -values]}
    set libraryRows $rows;set groups {};set scopeOf {}
    $tree delete [$tree children {}]
    $tree insert {} end -id all -text {All signals} -open 1
    foreach row $rows {
        lassign $row id name
        set parts [lrange [split $name {./}] 0 end-1]
        set prefix {};set parent all
        foreach part $parts {
            if {$part eq ""} continue
            lappend prefix $part
            if {![dict exists $groups $prefix]} {
                dict set groups $prefix [$tree insert $parent end -text $part -values $prefix]
            }
            set parent [dict get $groups $prefix]
        }
        dict set scopeOf $id $parent
    }
    set active [expr {[dict exists $groups $prev] ? [dict get $groups $prev] : "all"}]
    $tree selection set $active
    if {[dict size $groups]} {
        pack $tree -before .body.library.list -fill x
    } else {pack forget $tree}
    filterScope 1
}
proc ::waveformstudio::desktop::reveal {id} {
    variable scopeOf
    if {![dict exists $scopeOf $id]} {error "waveform is absent from the signal library"}
    set tree .body.library.tree
    set group [dict get $scopeOf $id]
    for {set node $group} {$node ne ""} {set node [$tree parent $node]} {$tree item $node -open 1}
    $tree selection set $group
    $tree see $group
    filterScope
}
bind .body.library.tree <<TreeviewSelect>> ::waveformstudio::desktop::filterScope
::waveformstudio::desktop::indexLibrary [wvs_chart_library]
proc ::waveformstudio::desktop::drawMask {canvas mask left top dx dy} {
    lassign $mask color order normalized
    set xy {}
    foreach {u v} $normalized {lappend xy [expr {$left+$dx*$u}] [expr {$top+$dy*$v}]}
    $canvas create line {*}$xy -fill $color -width 2 -tags eye_mask
}
