# Bind the Rust preference model to live Tk events. Tcl callbacks are kept in
# the owning interpreter, so loaded key maps cannot execute scripts from disk.
namespace eval ::waveformstudio {
    variable scriptKeys {}
    variable bound {}
    variable fontBase [font actual TkDefaultFont -size]
    variable back {}
    variable forward {}
    variable replay 0
    variable priorZoom {}
    variable prefs {}
}
proc ::waveformstudio::applyPreferences {args} {
    variable prefs
    variable fontBase
    foreach k {gui_font signame_align grid_brightness} {dict set prefs $k [lindex [sx_get_preference $k] 1]}
    set delta [dict get {small 0 medium 1 large 3} [dict get $prefs gui_font]]
    font configure TkDefaultFont -size [expr {$fontBase<0 ? $fontBase-$delta : $fontBase+$delta}]
    refresh
}
proc ::waveformstudio::bindKeys {args} {
    variable bound
    variable scriptKeys
    dict for {sequence unused} $bound {bind . $sequence {}}
    set bound {}
    set keys {}
    foreach item [wvs_interface_sequences] {lassign $item key phase scope action; dict set keys $key [list $phase $scope [list ::waveformstudio::keyAction $action]]}
    set keys [dict merge $keys $scriptKeys]
    dict for {key assignment} $keys {
        lassign $assignment phase scope script
        set seq [wvs_interface_sequence $key $phase]
        bind . $seq [list ::waveformstudio::onKey %W $scope $key]
        dict set bound $seq $key
    }
}
proc ::waveformstudio::onKey {widget scope key} {
    variable scriptKeys
    if {[winfo class $widget] in {Text Entry TEntry TCombobox Spinbox TSpinbox}} return
    if {$scope eq "Waveform" && ![string match .body.plot.* $widget]} return
    if {[dict exists $scriptKeys $key]} {
        uplevel #0 [lindex [dict get $scriptKeys $key] 2]
    } else {
        lassign [sx_get_keybinding $key] a b action
        keyAction [lindex [split $action :] 1]
    }
    return -code break
}
proc sx_bindkey {key args} {
    set key [string toupper $key]
    if {![llength $args]} {dict unset ::waveformstudio::scriptKeys $key} else {
        set flags [lrange $args 1 end]
        foreach flag $flags {if {$flag ni {-down -up -waveform -common}} {error "unknown binding option $flag"}}
        set phase [expr {"-up" in $flags ? "UP" : "DOWN"}]
        wvs_interface_sequence $key $phase
        set scope [expr {"-common" in $flags ? "General" : "Waveform"}]
        dict set ::waveformstudio::scriptKeys $key [list $phase $scope [lindex $args 0]]
    }
    ::waveformstudio::bindKeys
    return {}
}
proc ::waveformstudio::keyAction {action} {
    set p [sx_current_panel]
    switch -- $action {
        menuToggleBrowser {
            if {".body.library" in [.body panes]} {.body forget .body.library} else {.body insert 0 .body.library -weight 0}
        }
        RBBarShowHide {
            if {[winfo ismapped .tools]} {pack forget .tools} else {pack .tools -before .body -side top -fill x}
        }
        menuRefreshWaveView {refresh}
        menuSaveSession {.tools.save invoke}
        menuLoadSession {set path [tk_getOpenFile -filetypes {{{SX session} {.sx}} {{All files} {*}}}]; if {$path ne ""} {sx_load_session $path; refresh}}
        menuFitAllPanels {foreach id $::waveformstudio::panels {wvs_chart_autoscale $id}; refresh}
        menuUndoZoom {history $p back forward}
        menuRedoZoom {history $p forward back}
        menuJumpCursorForward {jump $p 1}
        menuJumpCursorBackward {jump $p 0}
    }
}
proc ::waveformstudio::recordZoom {command operation} {
    variable priorZoom
    variable replay
    set priorZoom {}
    if {$replay || [llength $command]!=4} return
    set id [lindex $command 1]
    if {[catch {set range [sx_get_x_range $id]}] || [llength $range]!=2} return
    set priorZoom [list $id $range]
}
proc ::waveformstudio::finishZoom {command status result operation} {
    variable back
    variable forward
    variable priorZoom
    if {$status || ![llength $priorZoom]} return
    lassign $priorZoom id range
    set priorZoom {}
    set after [sx_get_x_range $id]
    if {$range eq $after} return
    dict lappend back $id $range
    if {[llength [dict get $back $id]]>64} {dict set back $id [lrange [dict get $back $id] end-63 end]}
    dict unset forward $id
}
proc ::waveformstudio::history {p from to} {
    variable replay
    upvar 0 ::waveformstudio::$from src ::waveformstudio::$to dst
    if {$p eq "NULL" || ![dict exists $src $p]} return
    set items [dict get $src $p]
    if {![llength $items]} return
    dict lappend dst $p [sx_get_x_range $p]
    dict set src $p [lrange $items 0 end-1]
    set replay 1
    try {sx_set_x_range $p {*}[lindex $items end]} finally {set replay 0}
    refresh
}
proc ::waveformstudio::jump {p next} {
    variable rendered
    if {![info exists rendered($p)]} return
    set l [sx_first_line $p]
    if {$l eq "NULL"} return
    set cursors [lindex $rendered($p) 6]
    set start [expr {[llength $cursors] ? [lindex $cursors end 0] : [lindex [sx_get_x_range $p] [expr {!$next}]]}]
    set scan [sx_create_scan [sx_get_wave $l] POINT]
    try {
        sx_goto_x $scan $start
        set t [sx_fetch_x $scan]
        if {$next && $t<=$start} {if {![sx_scan_next $scan]} return}
        if {!$next && $t>=$start} {if {![sx_scan_prev $scan]} return}
        sx_delete_cursors $p
        sx_add_cursor $p [sx_fetch_x $scan]
    } finally {sx_free_scan $scan}
    refresh
}
proc ::waveformstudio::prefsDialog {} {
    set w .preferences
    if {[winfo exists $w]} {raise $w;return}
    toplevel $w
    wm title $w {Display preferences}
    foreach {key label values} {grid_brightness {Grid brightness} {normal low off} signame_align {Signal label alignment} {left center right} gui_font {Interface font} {small medium large}} {
        ttk::frame $w.$key -padding 4
        ttk::label $w.$key.label -text $label -width 20
        ttk::combobox $w.$key.value -state readonly -values $values -width 11
        $w.$key.value set [lindex [sx_get_preference $key] 1]
        bind $w.$key.value <<ComboboxSelected>> [list ::waveformstudio::changePref $key $w.$key.value]
        pack $w.$key.label $w.$key.value -side left
        pack $w.$key -anchor w
    }
    ttk::frame $w.files -padding 4
    foreach {id title write keymap} {read {Load .rc…} 0 0 save {Save .rc…} 1 0 keys {Load keys…} 0 1 savekeys {Save keys…} 1 1} {
        ttk::button $w.files.$id -text $title -command [list ::waveformstudio::prefFile $write $keymap]
        pack $w.files.$id -side left
    }
    pack $w.files
}
proc ::waveformstudio::changePref {key widget} {sx_set_preference $key=[$widget get]}
proc ::waveformstudio::prefFile {write keymap} {
    set file [expr {$write ? [tk_getSaveFile] : [tk_getOpenFile]}]
    if {$file eq ""} return
    set cmd sx_[expr {$write ? "save" : "load"}]_[expr {$keymap ? "keybinding" : "preference"}]
    if {[catch {$cmd $file} problem]} {tk_messageBox -icon error -message $problem;return}
    if {!$write&&!$keymap} {foreach key {grid_brightness signame_align gui_font} {.preferences.$key.value set [lindex [sx_get_preference $key] 1]}}
}
ttk::button .tools.prefs -text Preferences -command ::waveformstudio::prefsDialog
pack .tools.prefs -side left -padx 3
trace add execution sx_set_x_range enter ::waveformstudio::recordZoom
trace add execution sx_set_x_range leave ::waveformstudio::finishZoom
foreach command {sx_set_preference sx_load_preference} {trace add execution $command leave {apply {{cmd status result op} {if {!$status} {::waveformstudio::applyPreferences}}}}
}
foreach command {sx_set_keybinding sx_load_keybinding} {trace add execution $command leave {apply {{cmd status result op} {if {!$status} {::waveformstudio::bindKeys}}}}
}
::waveformstudio::applyPreferences
::waveformstudio::bindKeys
