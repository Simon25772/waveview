namespace eval ::waveformstudio::perl {
    variable done 0
    variable rpc [socket 127.0.0.1 $::env(WVS_PERL_PORT)]
    fconfigure $rpc -translation lf -encoding ascii -buffering line
    puts $rpc $::env(WVS_PERL_TOKEN)
    puts $rpc [lsort [info commands sx_*]]
}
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
    variable rpc
    if {$line eq "detach"} {set done 1; return}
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
        puts $rpc [list error [pack $message]]
    } else {
        puts $rpc [list ok {*}$items]
    }
    flush $rpc
}
proc ::waveformstudio::perl::receive {} {
    variable done
    variable rpc
    if {[gets $rpc line] >= 0} {handle $line}
    if {[eof $rpc]} {set done 1}
}
set rpc $::waveformstudio::perl::rpc
if {[llength [info commands winfo]]} {
    fconfigure $rpc -blocking 0
    fileevent $rpc readable ::waveformstudio::perl::receive
    vwait ::waveformstudio::perl::done
    fileevent $rpc readable {}
} else {
    while {!$::waveformstudio::perl::done} {::waveformstudio::perl::receive}
}
close $rpc
