set f [sx_open_sim_file_read bus.vcd]
set a [sx_find_wave_in_file $f top/a]
set b [sx_find_wave_in_file $f top/b]
set lane [sx_find_wave_in_file $f {top/lane[2:0]}]
sx_equation_precision 14
proc record {label e} {
    set h [sx_equation $e]
    set values {}
    foreach pair [sx_wave_to_list $h -out xy] {lappend values {*}$pair}
    puts "W\t$label\t[join $values ,]"
}
foreach e {{d2a(create_bus(word,'top/a','top/b'),0,3)} {d2a(create_bus(word,'top/b','top/a'),0,3)}
           {d2a(create_bus(word,'top.a','top.b','top.a'),0,7)}
           {d2a(create_bus(word,'top/lane[2:0]','top/b'),0,15)}
           {d2a(create_bus(word,'top/a','top/lane[2:0]'),0,15)}
           {d2a(create_bus(word,'top/lane[2:0]','top/lane[2:0]'),0,63)}
           {d2a(create_bus(word,'top/lane[2:0]','top/b'),0,15,0,1n)}} {record $e $e}
record handle_inputs "d2a(create_bus(word,$b,$lane),0,15)"
record scalar_inputs "d2a(create_bus(word,$a,$b),0,3,0,1n)"
record dac_four_state "d2a($lane,0,7)"
exit
