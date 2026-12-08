rename exit {}
proc exit {{code 0}} {
    return -code error -errorcode [list WAVEFORM EXIT [expr {int($code)}]] exit
}
interp alias {} sx_exit {} exit
interp alias {} sx_source_tcl_file {} source

namespace eval ::waveformstudio {variable functions [dict create]}
rename sx_equation ::waveformstudio::equation
proc sx_create_function {name args} {
    if {![regexp {^[A-Za-z_][A-Za-z0-9_]*$} $name]} {error "invalid function name $name"}
    set options [dict create {*}$args]
    foreach key [dict keys $options] {
        if {$key ni {-proc -arguments -returntype}} {error "unexpected function option $key"}
    }
    if {[dict get $options -returntype] ne "scalar"} {error "user function must return a scalar"}
    set procedure [uplevel 1 [list namespace which -command [dict get $options -proc]]]
    if {$procedure eq ""} {error "user function Tcl procedure does not exist"}
    set signature [dict get $options -arguments]
    foreach field $signature {
        if {[llength $field] != 2 || "scalar" ni [split [lindex $field 1] |]} {
            error "user function arguments must be scalar"
        }
    }
    dict set ::waveformstudio::functions $name [list $procedure [llength $signature]]
    return {}
}
proc sx_equation {expression} {
    if {[dict size $::waveformstudio::functions]==0} {return [::waveformstudio::equation $expression]}
    return [::waveformstudio::with_functions $expression 0]
}
proc ::waveformstudio::with_functions {expression depth} {
    variable functions
    if {$depth>=64} {error "user function nesting limit exceeded"}
    foreach name [dict keys $functions] {
        set pattern [format {\m%s\s*\(} $name]
        set offset 0
        while {[regexp -indices -start $offset $pattern $expression span]} {
            lassign $span begin opening
            # Text inside single quotes is a waveform identifier.
            if {[expr {[regexp -all {'} [string range $expression 0 $begin]] % 2}]} {
                set offset [expr {$opening+1}]
                continue
            }
            set nesting 1
            set quoted 0
            set fields {}
            set start [expr {$opening+1}]
            set closing $start
            for {} {$closing<[string length $expression]} {incr closing} {
                set c [string index $expression $closing]
                if {$c eq "'"} {set quoted [expr {!$quoted}]}
                if {$quoted} continue
                if {$c eq "("} {incr nesting}
                if {$c eq ")"} {incr nesting -1}
                if {$nesting==0 || ($nesting==1 && $c eq ",")} {
                    if {$start!=$closing || $nesting || [llength $fields]} {
                        lappend fields [string trim [string range $expression $start $closing-1]]
                    }
                    if {!$nesting} break
                    set start [expr {$closing+1}]
                }
            }
            if {$nesting} {error "unclosed call to $name"}
            lassign [dict get $functions $name] procedure arity
            if {[llength $fields]!=$arity} {error "$name takes $arity arguments"}
            set values {}
            foreach field $fields {
                set value [with_functions $field [expr {$depth+1}]]
                if {![string is double -strict $value]} {error "$name requires scalar arguments"}
                lappend values $value
            }
            set result [uplevel #0 [list $procedure {*}$values]]
            if {![string is double -strict $result]} {error "$name returned a non-numeric value"}
            set expression [string replace $expression $begin $closing "($result)"]
            set offset $begin
        }
    }
    return [::waveformstudio::equation $expression]
}

# Execute user transformations in the same Tcl interpreter as the caller.
proc sx_transport_wave {wave callback args} {
    if {[llength $args] && ([llength $args]!=2 || [lindex $args 0] ne "-name")} {error "expected -name NAME"}
    set id $wave
    if {![sx_wave_is_analog $id]} {set id [lindex [sx_signal $wave] 0]}
    if {$id eq "" || ![sx_wave_is_analog $id]} {error "select an analog waveform"}
    set procname [uplevel 1 [list namespace which -command $callback]]
    if {$procname eq {}} {error "unknown Tcl procedure $callback"}
    set name [expr {[llength $args] ? [lindex $args 1] : "[sx_get_wave_fullname $id]_transport"}]
    set index [wvs_source_sweep_index $id]
    set samples {}
    set i 0
    foreach pair [wvs_transport_samples $id] {
        lassign $pair x y
        set value [uplevel #0 [list $procname $x $y $i $index]]
        if {![string is double -strict $value]} {error "non-numeric result at sample $i"}
        lappend samples [list $x $value]
        incr i
    }
    set result [sx_create_signal $name analog 1]
    foreach pair $samples {sx_append_real $result {*}$pair}
    return $result
}
namespace eval ::waveformstudio {variable journal {}; variable logfile {}}
if {[info exists ::env(WVS_ACE_LOG)]} {set ::waveformstudio::logfile $::env(WVS_ACE_LOG)}
proc sx_log {command} {
    if {![string length [string trim $command]]} return
    lappend ::waveformstudio::journal $command
    if {[llength $::waveformstudio::journal]>10000} {set ::waveformstudio::journal [lrange $::waveformstudio::journal end-9999 end]}
    if {$::waveformstudio::logfile ne {}} {
        set stream [open $::waveformstudio::logfile a]
        try {fconfigure $stream -encoding utf-8; puts $stream $command} finally {close $stream}
    }
}
