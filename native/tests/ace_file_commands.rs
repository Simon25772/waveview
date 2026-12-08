use std::{fs, path::Path, process::Command};

#[test]
fn scripts_reload_sources_write_snapshots_and_transform_samples() {
    let tmp = tempfile::tempdir().unwrap();
    let absolute = tmp.path().canonicalize().unwrap();
    let dir = absolute.as_path();
    let refs = Path::new(env!("CARGO_MANIFEST_DIR")).join("../tests/reference");
    for name in ["ramp.raw", "bus.vcd"] {
        fs::copy(refs.join(name), dir.join(name)).unwrap();
    }
    let script = dir.join("results.tcl");
    fs::write(&script, r##"
proc ck {condition message} {if {![uplevel 1 [list expr $condition]]} {error $message}}
proc emit {path value} {set f [open $path w]; puts $f $value;close $f}
proc readout {path} {set f [open $path];set s [read $f];close $f;return $s}
set dir [sx_get_cmd_arg]
sx_set_data_directory $dir
emit [file join $dir source.csv] "time,a,b\n0,0,1\n1,2,3"
set f [sx_open_wdf source.csv]
set a [sx_find_wave_in_file $f a]
ck {[sx_get_current_result_dir] eq $dir && [sx_selected_sim_file] eq "NULL"} directory
emit [file join $dir source.csv] "time,b,a\n0,2,7\n2,3,8"
ck {[sx_reload_wdf $f] eq $f && [sx_find_wave_in_file $f a] eq $a && [sx_get_real_at_x $a 0]==7} reload
emit [file join $dir source.csv] "time,c,a\n0,2,11\n2,3,12"
ck {[catch {sx_reload}] && [sx_get_real_at_x $a 0]==7} rollback
set wr [sx_open_sim_file_write [file join $dir saved.csv]]
ck {[sx_is_obj $wr] && [sx_save_signal $wr $a -noprefix]==1} store
sx_close_sim_file $f
sx_close_sim_file $wr
ck {![sx_is_obj $wr]} close
set f [sx_open_wdf saved.csv]
ck {[sx_get_real_at_x [sx_first_wave $f] 0]==7} restored
ck {[catch {sx_write_open [file join $dir out.wdf]}]} vendor_selection
set f [sx_open_wdf ramp.raw]
set a [sx_first_wave $f]
set b [sx_next_wave $a]
proc amplify {x y i tr} {expr {2*$y+$i}}
set g [sx_transport_wave $a amplify -name gain]
ck {[sx_get_wave_fullname $g] eq "USER.gain" && [sx_wave_to_list $g -out y] eq {0 3 6 9}} transport
set diff [sx_compare_waveform $a $b tol=0.01]
ck {[llength [sx_wave_to_list $diff -out y]]>0} comparison
foreach {name ext} {sx_export_mfile m sx_export_vcd vcd sx_export_out out} {$name [file join $dir test.$ext] $a}
ck {[string first "TIME = " [readout [file join $dir test.m]]]>=0 && [string first ".index " [readout [file join $dir test.out]]]>=0} exports
set v [sx_open_wdf test.vcd]
ck {[llength [sx_wave_to_list [sx_first_wave $v] -out y]]==4} vcd
set d [sx_open_wdf bus.vcd]
set bit [sx_first_wave $d]
set combined [sx_create_bus combined [list $bit [sx_next_wave $bit]]]
ck {[sx_get_wave_fullname $combined] eq "combined" && [string length [lindex [sx_wave_to_list $combined -out y] 0]]==2} bus
sx_dump_hier $d [file join $dir tree.txt]
ck {[string match {*top*} [readout [file join $dir tree.txt]]]} hierarchy
set p [file join $dir oppoint.info]
emit $p {HEADER
"analysis name" "oppoint"
TYPE
"resistor" STRUCT(
"trise" FLOAT DOUBLE PROP("units" "C")
"i" FLOAT DOUBLE PROP("units" "A")
"res" FLOAT DOUBLE PROP("units" "Ohm")
) PROP("key" "inst")
VALUE
"R0" "resistor" (nan 0.001 1000) PROP("model" "resistor")
END}
set f [sx_open_wdf $p]
ck {[sx_get_op_parameters $f r0] eq {trise i res} && [lindex [sx_get_op_values $f R0] 1]==0.001 && [sx_get_op_value $f R0 res]==1000} op
emit [file join $dir sweep.dat] "#format 2dsweep temp\nTIME Y\n#sweep 20\n0 1\n1n 1.5\n#sweep 40\n0 2\n1n 2.5"
set f [sx_open_wdf sweep.dat]
set w [sx_first_wave $f]
set b [sx_extract_trace $w -trace 1]
ck {[sx_get_sweep_condition $f 1 withname] eq "temp=40" && [sx_next_trace $w] eq $b && [sx_find_trace_in_file $f Y temp=40] eq $b && [sx_get_real_at_x $b 0]==2} sweep
set first [sx_extract_trace $w -trace 0]
emit [file join $dir sweep.dat] "#format 2dsweep temp\nTIME Y\n#sweep 20\n0 9\n1n 10\n#sweep 40\n0 12\n1n 13"
sx_reload_wdf $w
ck {[sx_get_real_at_x $first 0]==9 && [sx_get_real_at_x $b 0]==12 && [sx_extract_trace $w -trace 0] eq $first} shared_reload
sx_close_wdf $f
ck {![sx_is_obj $first] && ![sx_is_obj $w]} release_sweep
ck {[string match {*CPU Time : *s*} [sx_cputime]] && [string match {Memory usage: *MB*} [sx_mem]]} process
emit [file join $dir macros.eq] "gain(x) = 2*x+1\ntriple(x) = gain(x)+x"
sx_load_macro [file join $dir macros.eq]
ck {[sx_equation {gain(3)}]==7 && [sx_equation {triple(4)}]==13} macros
set param [sx_create_signal sampled analog 1]
sx_add_param $param load {100 200 300}
ck {[sx_get_sweep_parameters $param] eq "load" && [sx_get_sweep_conditions $param] eq "100" && [sx_get_sweep_condition $param 0 withname] eq "load=100"} declared
sx_log {set recorded yes}
"##).unwrap();
    let log = dir.join("journal.tcl");
    let out = Command::new(env!("CARGO_BIN_EXE_waveview-rust"))
        .arg("-ace_no_gui")
        .arg(&script)
        .arg("-ace_cmd_arg")
        .arg(dir)
        .arg("-log")
        .arg(&log)
        .output()
        .unwrap();
    assert!(
        out.status.success(),
        "{}",
        String::from_utf8_lossy(&out.stderr)
    );
    assert!(fs::read_to_string(log)
        .unwrap()
        .contains("set recorded yes"));
}

#[test]
fn sweep_selection_and_time_domain_match_b04() {
    let root = Path::new(env!("CARGO_MANIFEST_DIR"));
    let tmp = tempfile::tempdir().unwrap();
    for (dir, name) in [
        ("tests/fixtures", "ift_spectrum.raw"),
        ("../tests/fixtures", "channel_sparam.s2p"),
        ("../tests/fixtures", "sweep_divider.sw0"),
        ("../tests/reference", "ramp.raw"),
    ] {
        fs::copy(root.join(dir).join(name), tmp.path().join(name)).unwrap();
    }
    for (script, success) in [
        ("time_domain.tcl", "IFT passed"),
        ("sweep_selection.tcl", "sweep conditions passed"),
    ] {
        let run = Command::new(env!("CARGO_BIN_EXE_waveview-rust"))
            .current_dir(tmp.path())
            .arg("-ace_no_gui")
            .arg(root.join("tests/fixtures").join(script))
            .output()
            .unwrap();
        assert!(
            run.status.success() && String::from_utf8_lossy(&run.stdout).contains(success),
            "{script}: {}\n{}",
            String::from_utf8_lossy(&run.stdout),
            String::from_utf8_lossy(&run.stderr)
        );
    }
}
