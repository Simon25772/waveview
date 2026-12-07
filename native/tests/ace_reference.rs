use std::fs;
use std::path::Path;
use std::process::Command;

#[test]
fn b04_ace_reference_transcripts() {
    let reference = Path::new(env!("CARGO_MANIFEST_DIR")).join("../tests/reference");
    let work = tempfile::tempdir().unwrap();
    for name in [
        "ramp.raw",
        "curves.raw",
        "dsp.raw",
        "eye.raw",
        "bus.vcd",
        "rf.s2p",
        "adch.raw",
        "adc.raw",
        "linear_real.raw",
        "linear_complex.raw",
        "dac_static.raw",
    ] {
        fs::copy(reference.join(name), work.path().join(name)).unwrap();
    }
    fs::copy(
        reference.join("../fixtures/sweep_divider.sw0"),
        work.path().join("sweep_divider.sw0"),
    )
    .unwrap();
    for name in [
        "ramp",
        "scans",
        "seek",
        "relative_scan",
        "equations",
        "calculator",
        "crossgrid",
        "elementary",
        "eye",
        "export",
        "bus_export",
        "views",
        "curves",
        "complex",
        "complex_creation",
        "user_function",
        "spectral",
        "rf",
        "equation_bus",
        "adc_harmonics",
        "dac_linearity",
        "power_equations",
        "converters",
        "dsp",
        "sweep_eq",
    ] {
        let run = Command::new(env!("CARGO_BIN_EXE_waveview-rust"))
            .current_dir(work.path())
            .arg("-ace_no_gui")
            .arg(reference.join(format!("{name}.tcl")))
            .args([
                "-ace_cmd_arg",
                match name {
                    "bus_export" => "bus.vcd",
                    "sweep_eq" => "sweep_divider.sw0",
                    _ => "ramp.raw",
                },
            ])
            .output()
            .unwrap();
        let error = String::from_utf8_lossy(&run.stderr);
        if error.contains("ACE requires Tcl") && std::env::var_os("WAVEVIEW_TCL_LIBRARY").is_none()
        {
            eprintln!("Skipping ACE transcripts because Tcl is unavailable: {error}");
            return;
        }
        assert!(run.status.success(), "{name}: {error}");
        let oracle = if name == "views" {
            "views_no_gui"
        } else {
            name
        };
        let expected = fs::read_to_string(reference.join(format!("{oracle}.expected"))).unwrap();
        let output = String::from_utf8(run.stdout).unwrap().replace("\r\n", "\n");
        if matches!(
            name,
            "spectral"
                | "rf"
                | "equation_bus"
                | "adc_harmonics"
                | "dac_linearity"
                | "power_equations"
                | "converters"
                | "dsp"
        ) {
            compare_numeric_transcript(name, &output, &expected);
        } else {
            assert_eq!(output, expected.replace("\r\n", "\n"), "{name}");
        }
    }
    let broken = work.path().join("error.tcl");
    fs::write(
        &broken,
        "set w [sx_open_sim_file_read missing-waveform.raw]\n",
    )
    .unwrap();
    let failed = Command::new(env!("CARGO_BIN_EXE_waveview-rust"))
        .current_dir(work.path())
        .arg("-ace_no_gui")
        .arg(broken)
        .output()
        .unwrap();
    assert!(!failed.status.success());
    assert!(String::from_utf8_lossy(&failed.stderr).contains("missing-waveform.raw"));
}

// Both the ordinate and abscissa must match at every native bin. Kaiser windows use the
// same tolerance as the Python reference suite because the native I0 kernel is approximate.
fn compare_numeric_transcript(suite: &str, output: &str, expected: &str) {
    assert_eq!(output.lines().count(), expected.lines().count());
    for (got, want) in output.lines().zip(expected.lines()) {
        let tokens = |s: &str| {
            let (meta, values) = s.rsplit_once('\t').unwrap();
            (
                meta.to_owned(),
                values.split(',').map(str::to_owned).collect::<Vec<_>>(),
            )
        };
        let (label, x) = tokens(got);
        let (expected_label, y) = tokens(want);
        assert_eq!(label, expected_label);
        assert_eq!(x.len(), y.len(), "{label}");
        let (_, name) = label.split_once('\t').unwrap();
        for parity in 0..2 {
            let bitwise = suite == "converters"
                && parity == 1
                && (name.starts_with("a2d")
                    || matches!(
                        name,
                        "sampled2" | "multievent" | "threshold" | "unknown" | "unknown_sampled"
                    ));
            if bitwise {
                assert!(
                    x.iter()
                        .skip(parity)
                        .step_by(2)
                        .eq(y.iter().skip(parity).step_by(2)),
                    "{label}: bit vectors differ"
                );
                continue;
            }
            let peak = y
                .iter()
                .skip(parity)
                .step_by(2)
                .map(|v| v.parse::<f64>().unwrap().abs())
                .fold(0.0, f64::max);
            let (relative, absolute) = match suite {
                "dsp" => (
                    5e-10,
                    2e-13 * peak
                        + if parity == 1 && name.contains("fft(") {
                            1e-14
                        } else {
                            1e-22
                        },
                ),
                "spectral" => (
                    if name.to_lowercase().contains("kaiser") {
                        2e-8
                    } else {
                        4e-10
                    },
                    4e-13 * peak + 1e-22,
                ),
                "rf" => (1e-10, 1e-13),
                "power_equations" => (2e-11, 2e-13),
                "dac_linearity" => (1e-9, 1e-12),
                "equation_bus" => (5e-10, 2e-22),
                "converters" | "adc_harmonics" => (
                    2e-9,
                    if name.starts_with("fft") {
                        1e-14
                    } else {
                        1e-22
                    },
                ),
                _ => unreachable!(),
            };
            for (a, b) in x.iter().zip(&y).skip(parity).step_by(2) {
                let a = a.parse::<f64>().unwrap();
                let b = b.parse::<f64>().unwrap();
                assert!(
                    (a - b).abs() <= absolute.max(relative * a.abs().max(b.abs())),
                    "{label}: {a} differs from {b}"
                );
            }
        }
    }
}
