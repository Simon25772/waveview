set f [sx_open_sim_file_read [sx_get_cmd_arg]]
set a [sx_first_wave $f]
set b [sx_next_wave $a]
proc compare_table {name} {
    set fp [open $name]
    set i 0
    foreach line [split [read $fp] "\n"] {
        set line [string trim $line]
        if {$line eq "" || [string match "#*" $line]} {continue}
        set fields [regexp -all -inline {\S+} $line]
        if {$i==0} {puts "CHECK columns [join $fields /]"} else {
            puts [format "CHECK sample %.7g %.7g %.7g" {*}$fields]
        }
        incr i
    }
    close $fp
}
sx_export_data values.dat *
compare_table values.dat
sx_export_precision 8
sx_export_range 0.5n 2.5n 1n
sx_export_data selected.dat [list $a $b]
compare_table selected.dat
exit
