//! Run against a mapped Tk window, or under Xvfb with a Tk-enabled Tcl install.
use std::{fs, path::Path, process::Command, sync::Mutex};
// Tk key events target the focused application on the shared X server.
static DISPLAY: Mutex<()> = Mutex::new(());
#[test]
#[ignore = "requires a graphical Tk display"]
fn b04_band_delay_and_swept_difference() {
    let _display = DISPLAY.lock().unwrap_or_else(|e| e.into_inner());
    let reference = Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("../tests/reference")
        .canonicalize()
        .unwrap();
    let temp = tempfile::tempdir().unwrap();
    let entry = temp.path().join("run.tcl");
    fs::write(
        &entry,
        r#"source $env(ACE_GRAPH_SOURCE)
sx_update_wv [sx_current_wv]
if {![winfo ismapped .]} {error "ACE window is not mapped"}
after 10 sx_exit"#,
    )
    .unwrap();
    for suite in ["band_metrics", "delay_plot", "swept_ydiff"] {
        let result = Command::new(env!("CARGO_BIN_EXE_waveview-rust"))
            .current_dir(&reference)
            .arg("-ace_gui")
            .arg(&entry)
            .args(["-ace_cmd_arg", "bands.raw"])
            .env("ACE_GRAPH_SOURCE", reference.join(format!("{suite}.tcl")))
            .output()
            .unwrap();
        assert!(
            result.status.success(),
            "{suite}: {}",
            String::from_utf8_lossy(&result.stderr)
        );
        let actual = String::from_utf8(result.stdout)
            .unwrap()
            .replace("\r\n", "\n");
        let expected = fs::read_to_string(reference.join(format!("{suite}.expected")))
            .unwrap()
            .replace("\r\n", "\n");
        assert_eq!(actual, expected, "{suite}");
    }
}

#[test]
#[ignore = "requires a graphical Tk display"]
fn preference_changes_reach_live_window_and_keys() {
    let _display = DISPLAY.lock().unwrap_or_else(|e| e.into_inner());
    let reference = Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("../tests/reference/ramp.raw")
        .canonicalize()
        .unwrap();
    let dir = tempfile::tempdir().unwrap();
    let entry = dir.path().join("keys.tcl");
    fs::write(&entry,r#"
set f [sx_open_sim_file_read [sx_get_cmd_arg]]
set p [sx_append_panel [sx_new_wv] linear]
sx_append_line $p [sx_first_wave $f]
sx_update_wv [sx_current_wv]
set c .body.plot.$p
focus -force $c; update
sx_bindkey KEY-F6 {set ::custom done} -down -waveform
event generate $c <KeyPress-F6>; update
if {![info exists custom] || $custom ne "done"} {error "Tcl key script did not execute"}
set initial [sx_get_x_range $p]
lassign $initial lo hi
sx_set_x_range $p $lo [expr {($lo+$hi)/2}]
sx_set_keybinding KEY-T DOWN:menuUndoZoom
event generate $c <KeyPress-t>; update
if {[sx_get_x_range $p] ne $initial} {error "undo key did not restore zoom"}
if {![llength [$c find withtag gridline]]} {error "missing normal grid"}
sx_set_preference grid_brightness=off
if {[llength [$c find withtag gridline]]} {error "off grid remained on canvas"}
sx_set_preference signame_align=right
if {[$c itemcget [lindex [$c find withtag signalcaption] 0] -anchor] ne "e"} {error "signal caption failed to align"}
set before [font actual TkDefaultFont -size]
sx_set_preference gui_font=large
if {abs([font actual TkDefaultFont -size])<=abs($before)} {error "font size did not grow"}
sx_save_keybinding keys.rc
sx_set_keybinding KEY-T DOWN:menuRedoZoom
sx_load_keybinding keys.rc
if {[string first menuUndoZoom [sx_get_keybinding KEY-T]]<0} {error "saved key did not restore"}
sx_exit
"#).unwrap();
    let run = Command::new(env!("CARGO_BIN_EXE_waveview-rust"))
        .current_dir(dir.path())
        .arg("-ace_gui")
        .arg(entry)
        .arg("-ace_cmd_arg")
        .arg(reference)
        .output()
        .unwrap();
    assert!(
        run.status.success(),
        "{}",
        String::from_utf8_lossy(&run.stderr)
    );
}

#[test]
#[ignore = "requires a graphical Tk display"]
fn console_runs_commands_in_the_current_view() {
    let _display = DISPLAY.lock().unwrap_or_else(|e| e.into_inner());
    let tmp = tempfile::tempdir().unwrap();
    let script = tmp.path().join("console.tcl");
    std::fs::write(&script, r#"
.tools.console invoke
update
if {![winfo ismapped .console]} {error "console window was not mapped"}
.console.cmd insert 0 {set v [sx_current_wv]}
.console.run invoke
.console.cmd insert 0 {expr {$v eq [sx_get_active_wv]}}
.console.run invoke
if {![string match {*1*} [.console.out get 1.0 end]]} {error "console did not read the active waveform view"}
::waveformstudio::console::recall -1
if {[.console.cmd get] ne {expr {$v eq [sx_get_active_wv]}}} {error "missing console history"}
sx_exit
"#).unwrap();
    let run = std::process::Command::new(env!("CARGO_BIN_EXE_waveview-rust"))
        .arg("-ace_gui")
        .arg(script)
        .output()
        .unwrap();
    assert!(
        run.status.success(),
        "{}",
        String::from_utf8_lossy(&run.stderr)
    );
}

#[test]
#[ignore = "requires a graphical Tk display"]
fn plot_line_pick_window_actions_and_canvas_image_export() {
    let _display = DISPLAY.lock().unwrap_or_else(|e| e.into_inner());
    let root = Path::new(env!("CARGO_MANIFEST_DIR"));
    let work = tempfile::tempdir().unwrap();
    let result = Command::new(env!("CARGO_BIN_EXE_waveview-rust"))
        .current_dir(work.path())
        .arg("-ace_gui")
        .arg(root.join("tests/desktop_cmds.tcl"))
        .arg("-ace_cmd_arg")
        .arg(root.join("../tests/reference/transfer.raw"))
        .output()
        .unwrap();
    assert!(
        result.status.success(),
        "{}",
        String::from_utf8_lossy(&result.stderr)
    );
    let report = fs::read_to_string(work.path().join("hist-report.txt")).unwrap();
    let values = report
        .lines()
        .skip_while(|s| *s != "# v(t)")
        .skip(1)
        .collect::<Vec<_>>();
    assert_eq!(values, ["μ=3", "σ=2.65", "RANGE=7", "BIN-Width=1.75"]);
    let png = image::open(work.path().join("regular.png"))
        .unwrap()
        .to_rgb8();
    let jpeg = image::open(work.path().join("regular.jpg"))
        .unwrap()
        .to_rgb8();
    assert_eq!(png.dimensions(), jpeg.dimensions());
    assert!(png.width() > 400 && png.height() > 300);
    let trace_pixels = png
        .pixels()
        .filter(|p| p[1] > 180 && p[0] < 80 && p[2] < 80)
        .count();
    assert!(
        trace_pixels > 35,
        "captured output contains no green waveform"
    );
    let small = image::load_from_memory_with_format(
        &fs::read(work.path().join("tiny.output")).unwrap(),
        image::ImageFormat::Jpeg,
    )
    .unwrap();
    assert_eq!(small.height(), 140);
    let ps = fs::read_to_string(work.path().join("regular.ps")).unwrap();
    assert!(ps.starts_with("%!PS-Adobe") && ps.contains("colorimage") && ps.contains("showpage"));
}
