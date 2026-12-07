namespace eval ::waveformstudio::perl { variable done 0 }
proc ::waveformstudio::perl::field {word} {
    set bytes [binary decode hex [string range $word 1 end]]
    if {[string index $word 0] eq "l"} {
        return [lmap item $bytes {field $item}]
    }
    return [encoding convertfrom utf-8 $bytes]
}
proc ::waveformstudio::perl::pack {value} {
    return s[binary encode hex [encoding convertto utf-8 $value]]
}
proc ::waveformstudio::perl::handle {line} {
    variable done
    if {$line eq "close"} {
        if {[llength [info commands winfo]] && [winfo exists .]} {destroy .}
        set done 1
        return
    }
    lassign $line mode command
    if {[catch {
        if {![string match sx_* $command]} {error "unknown ACE command"}
        set args [lmap item [lrange $line 2 end] {field $item}]
        set value [uplevel #0 [list $command {*}$args]]
        if {$mode eq "list"} {set items [lmap item $value {pack $item}]} else {set items [list [pack $value]]}
    } message]} {
        puts stdout [list error [pack $message]]
    } else {
        puts stdout [list ok {*}$items]
    }
    flush stdout
}
proc ::waveformstudio::perl::receive {} {
    variable done
    if {[gets stdin line] >= 0} {handle $line}
    if {[eof stdin]} {set done 1}
}
fconfigure stdin -translation lf
fconfigure stdout -translation lf -buffering line
puts [lsort [info commands sx_*]]
if {[llength [info commands winfo]]} {
    fconfigure stdin -blocking 0
    fileevent stdin readable ::waveformstudio::perl::receive
    vwait ::waveformstudio::perl::done
    fileevent stdin readable {}
} else {
    while {!$::waveformstudio::perl::done} {::waveformstudio::perl::receive}
}
