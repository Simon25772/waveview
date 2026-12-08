namespace eval ::waveformstudio {variable commandNames {}}
proc sx_register_cmd {args} {
    if {![llength $args]} {error "one or more Tcl command names are required"}
    foreach cmd $args {
        if {![regexp {^[[:alnum:]_:]+$} $cmd]} {error "invalid Tcl command name: $cmd"}
    }
    foreach cmd $args {dict set ::waveformstudio::commandNames $cmd 1}
    return {}
}
proc sx_display_message {message} {puts $message}
