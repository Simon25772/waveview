proc check {condition label} {if {![uplevel 1 [list expr $condition]]} {error $label}}
set file [sx_open_sim_file_read sweep_divider.sw0]
set wave [sx_find_wave_in_file $file v(out)]
foreach group [list $file $wave] {
    check {[sx_get_sweep_parameters $group] eq {loadval}} parameters
    check {[sx_get_num_sweeps $group]==3} count
    check {[sx_get_sweep_conditions $group -param] eq {500 1000 2000}} conditions
    check {[sx_get_sweep_conditions $group withname] eq {loadval=500 loadval=1k loadval=2k}} labels
    check {[sx_get_parm_cond $group] eq {}} group
}
set i 0
foreach name {loadval=500 loadval=1k loadval=2k} {
    set member [sx_extract_trace $wave -trace $i]
    check {[sx_get_parm_cond $member] eq $name} "member $i: [sx_get_parm_cond $member]"
    check {[sx_get_num_sweeps $member]==1 && [sx_get_sweep_parameters $member] eq {} && [sx_get_sweep_conditions $member] eq {}} member_scope
    check {[sx_get_sweep_condition $wave $i withname] eq $name} name
    check {[sx_get_parm_cond [sx_find_trace_in_file $file v(out) $name]] eq $name} find
    incr i
}
check {[sx_get_parm_cond $wave] eq {}} parent_is_still_a_group
puts "sweep conditions passed"
exit
