//! Run with a real Tk display (or Xvfb) using cargo test --test ace_gui_reference -- --ignored.
use std::{fs, path::Path, process::Command};
#[test]
#[ignore = "requires a graphical Tk display"]
fn ace_gui_replays_b04_scenarios_and_responds_to_canvas_events() {
    let reference = Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("../tests/reference")
        .canonicalize()
        .unwrap();
    let tmp = tempfile::tempdir().unwrap();
    for name in [
        "loop.raw",
        "rf_layout.sx",
        "ramp.raw",
        "clock.raw",
        "eye.raw",
        "annotations.sx",
        "settle.raw",
    ] {
        fs::copy(reference.join(name), tmp.path().join(name)).unwrap();
    }
    let script = tmp.path().join("run.tcl");
    fs::write(&script,r##"
if {$env(ACE_SUITE) eq "eye_gui"} {
    proc check_eye {args} {
        sx_update_wv [sx_current_wv]
        set c .body.plot.[sx_current_panel]
        if {![winfo ismapped $c] || [llength [$c find withtag trace]]<2 || ![llength [$c find withtag drawing]]} {error "missing rendered eye or voltage cursor"}
    }
    trace add execution sx_get_eye_hcursor_vm leave check_eye
}
source $env(ACE_SOURCE)
if {![winfo ismapped .]} {error "ACE window was never mapped"}
if {$env(ACE_SUITE) eq "typed_panels"} {
    sx_update_wv [sx_current_wv]
    set p [sx_current_panel]
    set c .body.plot.$p
    if {![winfo ismapped $c] || ![llength [$c find withtag trace]]} {error "no eye geometry on visible canvas"}
    event generate $c <Button-1> -x 200 -y 100
    update
    if {![llength [$c find withtag cursor]]} {error "mouse event failed to place cursor"}
    set before [sx_get_x_range $p]
    event generate $c <MouseWheel> -x 240 -y 100 -delta 120
    update
    if {[sx_get_x_range $p] eq $before} {error "wheel zoom did not change model"}
    set ::redraws 0
    proc countRedraw {args} {incr ::redraws}
    trace add execution ::waveformstudio::refresh enter countRedraw
    lassign [sx_get_x_range $p] lo hi
    for {set i 0} {$i<41} {incr i} {
        event generate $c <MouseWheel> -x 240 -y 100 -delta [expr {$i%2 ? -120 : 120}]
    }
    update idletasks
    trace remove execution ::waveformstudio::refresh enter countRedraw
    lassign [lindex $::waveformstudio::rendered($p) 4] a b
    if {$::redraws != 1 || abs(($b-$a)/($hi-$lo)-0.8)>1e-6} {error "wheel burst lost input or redrew intermediate frames"}
}
if {$env(ACE_SUITE) eq "view_sessions"} {
    sx_update_wv [sx_current_wv]
    set p [sx_current_panel]
    set c .body.plot.$p
    set item [lindex [$c find withtag trace] 0]
    if {[$c itemcget $item -fill] ne "#11c84d" || [$c itemcget $item -width] != 3} {error "SX line style was not drawn after restore"}
}
if {$env(ACE_SUITE) eq "annotations"} {
    foreach path {labeled.sx annotations.sx} {
        sx_load_session $path
        sx_update_wv [sx_current_wv]
        set c .body.plot.[sx_current_panel]
        set found 0
        foreach k [$c find withtag drawing] {
            if {[$c type $k] eq "text" && [$c itemcget $k -text] eq "Input corner" && [$c itemcget $k -fill] eq "#ffff00" && [$c itemcget $k -angle]==90} {set found 1}
        }
        if {!$found || [llength [$c find withtag samples]]!=4} {error "missing restored SX label or sample markers"}
    }
}
if {$env(ACE_SUITE) eq "x_variable"} {
    sx_update_wv [sx_current_wv]
    set c .body.plot.[sx_current_panel]
    set points [$c coords [lindex [$c find withtag trace] 0]]
    set plotwidth [expr {[winfo width $c]-86}]
    if {abs([lindex $points 0]-69-$plotwidth/3.)>1 || abs([lindex $points end-1]-69-$plotwidth)>1} {error "parametric canvas disagrees with horizontal waveform"}
}
if {$env(ACE_SUITE) eq "graph_metrics"} {
    set v [sx_current_wv]
    set p [sx_first_panel $v]
    sx_set_panel_x_type $p db20
    sx_set_panel_y_type $p db10
    sx_update_wv $v
    set c .body.plot.$p
    set points [$c coords [lindex [$c find withtag trace] 0]]
    if {abs([lindex $points 0]-69)>1 || abs([lindex $points end-1]-[winfo width $c]+17)>1} {error "decibel trace did not span the visible viewport"}
    sx_save_session stats.sx -relpath
    sx_load_session stats.sx
    set v [sx_current_wv]
    set p [sx_first_panel $v]
    if {[sx_yaxis_attribute $p -scale] ne "dB10" || [sx_first_gmeas $v] eq "NULL"} {error "scale or measurement lost during restore"}
}
if {$env(ACE_SUITE) eq "advanced_graph"} {
    for {set v [sx_first_wv]} {$v ne "NULL"} {set v [sx_next_wv $v]} {
        set p [sx_first_panel $v]
        if {$p eq "NULL" || [sx_set_y2axis_label $p] ne "Current"} continue
        sx_update_wv $v
        if {[llength [.body.plot.$p find withtag rightaxis]]<4} {error "missing rendered secondary current axis"}
        break
    }
}
if {$env(ACE_SUITE) eq "versus_x"} {
    sx_update_wv [sx_current_wv]
    if {![llength [.body.plot.[sx_current_panel] find withtag trace]]} {error "generated duty curve was not drawn"}
}
if {$env(ACE_SUITE) eq "rf_panels"} {
    set original [sx_current_wv]
    set p [sx_current_panel]
    set c .body.plot.$p
    if {[llength [$c find withtag plane_grid]]<8 || ![llength [$c find withtag trace]]} {error "missing Smith grid or RF trace"}
    set f [file join [pwd] native-rf.sx]
    sx_save_session $f -relpath
    set input [open $f]; set sx [read $input]; close $input
    if {![string match {*normz=50 data=z*} $sx] || [regexp -all {name=v\(out\)} $sx]!=3} {error "incomplete RF SX"}
    foreach path [list $f [file join [pwd] rf_layout.sx]] {
        sx_load_session $path
        set v [sx_current_wv]; sx_update_wv $v
        set p [sx_current_panel]; set c .body.plot.$p
        if {[sx_get_panel_type $p] eq "smith" && (![llength [$c find withtag trace]] || [llength [$c find withtag plane_grid]]<8)} {error "RF SX failed to restore chart"}
    }
}
after 10 sx_exit
"##).unwrap();
    for (suite, oracle, argument) in [
        ("advanced_graph", "advanced_graph", "."),
        ("graph_metrics", "graph_metrics", "clock.raw"),
        ("versus_x", "versus_x", "clock.raw"),
        ("annotations", "annotations", "ramp.raw labeled.sx"),
        ("x_variable", "x_variable", "clock.raw ramp.raw xvar.sx"),
        ("eye_gui", "eye_gui", "eye.raw"),
        ("rf_panels", "rf_panels", "loop.raw"),
        ("views", "views_gui", "ramp.raw"),
        ("navigation", "navigation", "clock.raw"),
        ("typed_panels", "typed_panels", "clock.raw"),
        ("view_sessions", "view_sessions", "ramp.raw bench.sx"),
    ] {
        let run = Command::new(env!("CARGO_BIN_EXE_waveview-rust"))
            .current_dir(tmp.path())
            .arg("-ace_gui")
            .arg(&script)
            .args(["-ace_cmd_arg", argument])
            .env("ACE_SOURCE", reference.join(format!("{suite}.tcl")))
            .env("ACE_SUITE", suite)
            .output()
            .unwrap();
        let error = String::from_utf8_lossy(&run.stderr);
        assert!(run.status.success(), "{suite}: {error}");
        assert!(!error.contains("while executing"), "{suite}: {error}");
        let expected = fs::read_to_string(reference.join(format!("{oracle}.expected"))).unwrap();
        if suite == "versus_x" {
            let text = String::from_utf8(run.stdout).unwrap();
            let lines = text.lines().collect::<Vec<_>>();
            assert_eq!(lines.len(), expected.lines().count());
            for (actual, expected) in lines.iter().zip(expected.lines()) {
                if expected.contains("{}") {
                    assert_eq!(*actual, expected);
                    continue;
                }
                let (a, b) = (
                    actual.split_whitespace().collect::<Vec<_>>(),
                    expected.split_whitespace().collect::<Vec<_>>(),
                );
                assert_eq!(&a[..3], &b[..3]);
                assert_eq!(a.len(), b.len());
                for (i, (x, y)) in a[3..].iter().zip(&b[3..]).enumerate() {
                    let (x, y) = (x.parse::<f64>().unwrap(), y.parse::<f64>().unwrap());
                    let tol = if i % 2 == 0 {
                        1e-12
                    } else if a[1] == "duty" {
                        0.05
                    } else {
                        y.abs() * 1e-8
                    };
                    assert!((x - y).abs() <= tol, "{x} vs {y}");
                }
            }
            continue;
        }
        assert_eq!(
            String::from_utf8(run.stdout).unwrap().replace("\r\n", "\n"),
            expected.replace("\r\n", "\n"),
            "{suite}"
        );
    }
    // Both immediate exits and exits from event callbacks must preserve the requested status.
    for (mode, program, code) in [
        ("-ace_no_gui", "sx_exit 7", 7),
        ("-ace_gui", "sx_exit 17", 17),
        ("-ace_gui", "after 20 {sx_exit 19}", 19),
    ] {
        fs::write(&script, program).unwrap();
        let child = Command::new(env!("CARGO_BIN_EXE_waveview-rust"))
            .arg(mode)
            .arg(&script)
            .output()
            .unwrap();
        assert_eq!(
            child.status.code(),
            Some(code),
            "{}",
            String::from_utf8_lossy(&child.stderr)
        );
    }
}
