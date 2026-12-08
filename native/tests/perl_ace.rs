use std::{
    fs,
    path::Path,
    process::{Command, Output, Stdio},
    thread,
    time::{Duration, Instant},
};

fn run(command: &mut Command) -> Output {
    let work = tempfile::tempdir().unwrap();
    let stdout = work.path().join("stdout");
    let stderr = work.path().join("stderr");
    command.stdout(Stdio::from(fs::File::create(&stdout).unwrap()));
    command.stderr(Stdio::from(fs::File::create(&stderr).unwrap()));
    #[cfg(unix)]
    {
        use std::os::unix::process::CommandExt;
        command.process_group(0);
    }
    let mut child = command.spawn().unwrap();
    let start = Instant::now();
    let status = loop {
        if let Some(status) = child.try_wait().unwrap() {
            break status;
        }
        if start.elapsed() >= Duration::from_secs(50) {
            // The script, its Perl interpreter and the embedded ACE server may all be pending.
            #[cfg(windows)]
            let _ = Command::new("taskkill")
                .args(["/PID", &child.id().to_string(), "/T", "/F"])
                .status();
            #[cfg(unix)]
            unsafe {
                libc::kill(-(child.id() as i32), libc::SIGKILL);
            }
            let _ = child.kill();
            let _ = child.wait();
            panic!(
                "Perl ACE timed out after 50s\nstdout: {}\nstderr: {}",
                fs::read_to_string(stdout).unwrap_or_default(),
                fs::read_to_string(stderr).unwrap_or_default()
            );
        }
        thread::sleep(Duration::from_millis(50));
    };
    Output {
        status,
        stdout: fs::read(stdout).unwrap(),
        stderr: fs::read(stderr).unwrap(),
    }
}

#[test]
fn perl_script_reads_native_waves() {
    let source = Path::new(env!("CARGO_MANIFEST_DIR")).join("../tests/reference");
    let result = run(Command::new(env!("CARGO_BIN_EXE_waveview-rust"))
        .current_dir(&source)
        .args(["-ace_perl_no_gui", "perl_ace.pl"]));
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
    let result = run(Command::new(env!("CARGO_BIN_EXE_waveview-rust"))
        .arg("-ace_perl_gui")
        .arg(script)
        .args(["-ace_cmd_arg", "two {words}"]));
    assert_eq!(
        result.status.code(),
        Some(17),
        "{}",
        String::from_utf8_lossy(&result.stderr)
    );
    assert_eq!(String::from_utf8(result.stdout).unwrap(), "two {words}");
}
