use std::{fs, path::Path, process::Command};

#[test]
fn perl_script_reads_native_waves() {
    let source = Path::new(env!("CARGO_MANIFEST_DIR")).join("../tests/reference");
    let result = Command::new(env!("CARGO_BIN_EXE_waveview-rust"))
        .current_dir(&source)
        .args(["-ace_perl_no_gui", "perl_ace.pl"])
        .output()
        .unwrap();
    assert!(
        result.status.success(),
        "{}",
        String::from_utf8_lossy(&result.stderr)
    );
    assert_eq!(
        String::from_utf8(result.stdout)
            .unwrap()
            .lines()
            .collect::<Vec<_>>(),
        [
            "sources v(in) v(out)",
            "peak 3",
            "sample 1.5",
            "points 0,1,2,3"
        ]
    );
}

#[test]
#[ignore = "requires a graphical Tk display and Perl"]
fn perl_script_controls_a_real_view_and_preserves_exit_status() {
    let work = tempfile::tempdir().unwrap();
    let script = work.path().join("window.pl");
    fs::write(&script, "package CX; use strict; my $view=sx_current_wv(); die 'no active view' unless $view; print sx_get_cmd_arg(); sx_exit(17);").unwrap();
    let result = Command::new(env!("CARGO_BIN_EXE_waveview-rust"))
        .arg("-ace_perl_gui")
        .arg(script)
        .args(["-ace_cmd_arg", "two {words}"])
        .output()
        .unwrap();
    assert_eq!(
        result.status.code(),
        Some(17),
        "{}",
        String::from_utf8_lossy(&result.stderr)
    );
    assert_eq!(String::from_utf8(result.stdout).unwrap(), "two {words}");
}
