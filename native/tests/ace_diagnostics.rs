use std::{fs, process::Command};

fn run(mode: &str) {
    let dir = tempfile::tempdir().unwrap();
    fs::write(
        dir.path().join("timing.errt"),
        "Violation #1: Setup: sig=foo ref=clk tsig=3e-9 tref=2e-9\nWarning: unresolved reference\n",
    )
    .unwrap();
    fs::write(dir.path().join("signal.csv"), "time,foo\n0,0\n5e-9,1\n").unwrap();
    fs::write(dir.path().join("diagnostics.tcl"), r#"
proc check {condition name} {if {![uplevel 1 [list expr $condition]]} {error $name}}
set h [sx_open_err_file timing.errt]
check {[sx_is_obj $h]} handle
set rows [wvs_error_report_rows $h]
lassign [lindex $rows 0] num type signal reference unit t tref
check {$num==1 && $type eq "Setup" && $signal eq "foo" && $reference eq "clk" && $unit eq "s" && $t==3e-9 && $tref==2e-9} diagnostic
if {[llength [info commands winfo]]} {
    set w .diagnostic_$h
    update
    check {[winfo exists $w] && [llength [$w.table children {}]]==2} table
    $w.find insert 0 WARN
    ::waveformstudio::report::populate $w
    check {[llength [$w.table children {}]]==1} filter
    $w.find delete 0 end
    ::waveformstudio::report::populate $w
    set f [sx_open_sim_file_read signal.csv]
    set v [sx_new_wv]
    set p [sx_new_panel linear 1:1]
    sx_append_line $p [sx_first_wave $f]
    sx_current_panel $p
    $w.table selection set 0
    ::waveformstudio::report::jump $w
    check {[sx_is_obj $::waveformstudio::report::marker($p)]} cursor
}
sx_close_sim_file $h
check {![sx_is_obj $h]} close
if {[llength [info commands winfo]]} {check {![winfo exists $w]} closewindow}
exit
"#).unwrap();
    let output = Command::new(env!("CARGO_BIN_EXE_waveview-rust"))
        .current_dir(dir.path())
        .args([mode, "diagnostics.tcl"])
        .output()
        .unwrap();
    assert!(
        output.status.success(),
        "{}",
        String::from_utf8_lossy(&output.stderr)
    );
}

#[test]
fn named_time_diagnostics_in_tcl() {
    run("-ace_no_gui");
}

#[test]
#[ignore = "requires a live Tk display"]
fn diagnostic_table_filter_and_wave_cursor() {
    run("-ace_gui");
}
