set f [sx_open_sim_file_read [sx_get_cmd_arg]]
set z [sx_equation {z=complex(v(in),v(out))}]
puts "CHECK type [sx_wave_is_complex $z] [sx_wave_is_analog $z] [sx_wave_is_logic $z] [sx_number_of_bits $z]"
puts "CHECK complex-values [join [sx_wave_to_list $z] ,]"
puts [format "CHECK readout %.8g %.8g" [sx_get_real_at_x $z 1.5e-9] [sx_get_imag_at_x $z 1.5e-9]]
set m [sx_equation "mag($z)"]
set v {}
foreach x [sx_wave_to_list $m] {lappend v [format "%.6g" $x]}
puts "CHECK mag [join $v ,]"
exit
