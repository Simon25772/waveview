//! Compare both output and status against a report produced by the v0.5 rule engine.
use std::{fs, path::Path, process::Command};
#[test]
fn rules_match_reference_reports_and_exit_codes() {
    let tmp = tempfile::tempdir().unwrap();
    let d = tmp.path();
    let refs = Path::new(env!("CARGO_MANIFEST_DIR")).join("../tests/reference");
    let raw = fs::read_to_string(refs.join("ramp.raw")).unwrap();
    fs::write(d.join("ref.raw"), &raw).unwrap();
    fs::write(
        d.join("changed.raw"),
        raw.replace("\n 0.5\n", "\n 0.9\n")
            .replace("\n 3\n", "\n -1\n"),
    )
    .unwrap();
    let vcd = fs::read_to_string(refs.join("bus.vcd")).unwrap();
    fs::write(d.join("bus.vcd"), &vcd).unwrap();
    fs::write(
        d.join("changed.vcd"),
        vcd.replace("bx01", "b101").replace("bz00", "b100"),
    )
    .unwrap();
    fs::write(d.join("map names.txt"), "v(out) v(in)\n").unwrap();
    fs::write(d.join("main.rule"), include_bytes!("fixtures/compare.rule")).unwrap();
    // Launch from another directory to exercise source and quoted map paths relative to RULE.
    let run = |args: &[&str]| {
        Command::new(env!("CARGO_BIN_EXE_waveview-rust"))
            .arg("-compare")
            .arg(d.join("main.rule"))
            .args(args)
            .output()
            .unwrap()
    };
    let fmt = |v: &[u8]| String::from_utf8(v.to_vec()).unwrap().replace("\r\n", "\n");
    let baseline = fmt(include_bytes!("fixtures/compare.expected.csv"));
    let normal = run(&[]);
    assert!(
        normal.status.success(),
        "{}",
        String::from_utf8_lossy(&normal.stderr)
    );
    assert!(normal.stdout.ends_with(b"\r\n"));
    assert_eq!(
        normal.stdout.iter().filter(|&&c| c == b'\n').count(),
        normal.stdout.windows(2).filter(|w| *w == b"\r\n").count()
    );
    assert_eq!(fmt(&normal.stdout), baseline);
    let report = d.join("report.csv");
    let fl = run(&[report.to_str().unwrap(), "--fail-on-diff"]);
    assert_eq!(fl.status.code(), Some(2));
    assert!(fl.stdout.is_empty());
    assert_eq!(fmt(&fs::read(&report).unwrap()), baseline);
    let text =
        "rule equal begin\nmaster ref.raw\nend\ncheck begin\ntarget ref.raw\nrule equal\nend\n";
    fs::write(d.join("main.rule"), text).unwrap();
    assert!(run(&["--fail-on-diff"]).status.success());
    fs::write(
        d.join("main.rule"),
        text.replace("master ref.raw", "master ref.raw\nunsupported_flag 1"),
    )
    .unwrap();
    let bad = run(&[report.to_str().unwrap()]);
    assert_eq!(bad.status.code(), Some(1));
    assert!(String::from_utf8_lossy(&bad.stderr).contains("unsupported_flag"));
    assert_eq!(fmt(&fs::read(report).unwrap()), baseline);
}

#[test]
fn aligns_time_units_and_reports_incomplete_coverage() {
    let tmp = tempfile::tempdir().unwrap();
    let d = tmp.path();
    fs::write(d.join("one.csv"), "Time [ns],out\n0,0\n1,2\n2,0\n").unwrap();
    fs::write(d.join("two.csv"), "Time [us],out\n0,0\n0.001,2\n0.002,0\n").unwrap();
    fs::write(d.join("part.csv"), "Time [ns],out\n1,2\n2,0\n").unwrap();
    fs::write(d.join("job.rule"),"rule cmp begin\nmaster one.csv\nend\ncheck begin\ntarget two.csv part.csv\nrule cmp\nend\n").unwrap();
    let run = Command::new(env!("CARGO_BIN_EXE_waveview-rust"))
        .arg("-compare")
        .arg(d.join("job.rule"))
        .arg("--fail-on-diff")
        .output()
        .unwrap();
    assert_eq!(
        run.status.code(),
        Some(2),
        "{}",
        String::from_utf8_lossy(&run.stderr)
    );
    let out = String::from_utf8(run.stdout).unwrap();
    assert!(out.contains("two.csv,out,PASS"), "{out}");
    assert!(out.contains("part.csv,out,INCOMPLETE"), "{out}");
}
