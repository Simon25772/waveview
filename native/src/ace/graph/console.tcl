namespace eval ::waveformstudio::console {
    variable history {}
    variable position 0
}
proc ::waveformstudio::console::show {} {
    if {[winfo exists .console]} {wm deiconify .console; raise .console; focus .console.cmd; return}
    toplevel .console
    wm title .console {Waveform Studio · Tcl console}
    text .console.out -height 15 -width 76 -wrap word -state disabled -yscrollcommand {.console.scroll set}
    ttk::scrollbar .console.scroll -orient vertical -command {.console.out yview}
    ttk::entry .console.cmd
    ttk::button .console.run -text Run -command ::waveformstudio::console::submit
    grid .console.out .console.scroll -sticky nsew
    grid .console.cmd .console.run -sticky ew
    grid rowconfigure .console 0 -weight 1
    grid columnconfigure .console 0 -weight 1
    bind .console.cmd <Return> {::waveformstudio::console::submit; break}
    bind .console.cmd <Up> {::waveformstudio::console::recall -1; break}
    bind .console.cmd <Down> {::waveformstudio::console::recall 1; break}
    focus .console.cmd
}
proc ::waveformstudio::console::recall {direction} {
    variable history
    variable position
    set position [expr {max(0, min([llength $history], $position+$direction))}]
    .console.cmd delete 0 end
    .console.cmd insert 0 [lindex $history $position]
}
proc ::waveformstudio::console::submit {} {
    variable history
    variable position
    set command [string trim [.console.cmd get]]
    if {$command eq {}} return
    sx_log $command
    lappend history $command
    set position [llength $history]
    .console.cmd delete 0 end
    .console.out configure -state normal
    .console.out insert end "% $command\n"
    if {[catch {uplevel #0 $command} result]} {
        set result "Error: $result"
    }
    if {![winfo exists .console]} return
    if {$result ne {}} {.console.out insert end "$result\n"}
    .console.out configure -state disabled
    .console.out see end
    ::waveformstudio::refresh
}
ttk::button .tools.console -text {Tcl console} -command ::waveformstudio::console::show
pack .tools.console -side left -padx 3
