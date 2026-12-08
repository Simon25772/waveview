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
        "noise.s2p",
        "adch.raw",
        "adc.raw",
        "linear_real.raw",
        "linear_complex.raw",
        "dac_static.raw",
        "transfer.raw",
        "stepresp.raw",
        "timing.raw",
        "hb_amp.hb0",
        "hb_dbm.hb0",
        "hb_noise.pn0",
        "pn_scaled.pn0",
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
        "circles",
        "noise",
        "rf_families",
        "equation_bus",
        "adc_harmonics",
        "dac_linearity",
        "power_equations",
        "converters",
        "dsp",
        "sweep_eq",
        "preferences",
        "step_metrics",
        "edge_formulas",
        "transfer",
        "carrier_noise",
        "harmonic_eq",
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
                | "circles"
                | "noise"
                | "rf_families"
                | "equation_bus"
                | "adc_harmonics"
                | "dac_linearity"
                | "step_metrics"
                | "edge_formulas"
                | "harmonic_eq"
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
                "rf" | "noise" | "circles" | "rf_families" => (1e-10, 1e-13),
                "step_metrics" | "edge_formulas" => (5e-11, 2e-22),
                // References encode negative real phasors through phase, giving a
                // residual imaginary part (sin(-pi)). Their inferred low-power
                // coordinates differ from the POST coordinates by 4.6 ppb.
                "harmonic_eq" => (
                    8e-9,
                    if parity == 1 && name.contains("imag(signalAtFreq") {
                        3e-16
                    } else {
                        5e-20
                    },
                ),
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

#[test]
fn b04_statistical_eye_probability_matrices() {
    let tests = Path::new(env!("CARGO_MANIFEST_DIR")).join("../tests");
    let script = tests.join("reference/stateye_metrics.tcl");
    for stem in ["stateye-link", "stateye-loaded"] {
        let result = Command::new(env!("CARGO_BIN_EXE_waveview-rust"))
            .arg("-ace_no_gui")
            .arg(&script)
            .arg("-ace_cmd_arg")
            .arg(tests.join(format!("fixtures/{stem}.dat.gz")))
            .output()
            .unwrap();
        let error = String::from_utf8_lossy(&result.stderr);
        if error.contains("ACE requires Tcl") && std::env::var_os("WAVEVIEW_TCL_LIBRARY").is_none()
        {
            return;
        }
        assert!(result.status.success(), "{error}");
        let expected =
            fs::read_to_string(tests.join(format!("reference/{stem}.expected"))).unwrap();
        assert_eq!(
            String::from_utf8(result.stdout)
                .unwrap()
                .lines()
                .collect::<Vec<_>>(),
            expected.lines().collect::<Vec<_>>()
        );
    }
}

#[test]
fn catalog_eye_oracle_subset_and_independent_workflows() {
    let root = Path::new(env!("CARGO_MANIFEST_DIR")).join("../tests/reference");
    let run = Command::new(env!("CARGO_BIN_EXE_waveview-rust"))
        .current_dir(&root)
        .args(["-ace_no_gui", "catalog_eye.tcl"])
        .output()
        .unwrap();
    let error = String::from_utf8_lossy(&run.stderr);
    if error.contains("ACE requires Tcl") && std::env::var_os("WAVEVIEW_TCL_LIBRARY").is_none() {
        return;
    }
    assert!(run.status.success(), "{error}");
    let out = String::from_utf8(run.stdout).unwrap();
    let native = fs::read_to_string(root.join("catalog_eye.native")).unwrap();
    // This transcript was captured from the previous Waveform Studio application.
    // Its data-derived eye width, phase, aperture and mask differ from the b04 algorithm.
    let studio = fs::read_to_string(root.join("catalog_eye.studio")).unwrap();
    let lines: Vec<_> = out.lines().collect();
    let original: Vec<_> = native.lines().collect();
    assert_eq!(lines.len(), 22);
    assert_eq!(original.len(), 22);
    assert_eq!(studio.lines().count(), 22);
    // All three create calls, all three large masks, and the automatic-UI small mask.
    for n in [1, 6, 8, 13, 15, 19, 20] {
        assert_eq!(lines[n - 1], original[n - 1], "b04 line {n}");
    }
    for (i, (actual, expected)) in lines.iter().zip(studio.lines()).enumerate() {
        if actual.starts_with("RES ") {
            let value = |line: &str| {
                line.rsplit_once('<')
                    .unwrap()
                    .1
                    .trim_end_matches('>')
                    .parse::<f64>()
                    .unwrap()
            };
            assert_eq!(actual.split('<').next(), expected.split('<').next());
            let (a, b) = (value(actual), value(expected));
            assert!(
                (a - b).abs() <= b.abs() * 2e-11 + 2e-25,
                "independent eye measurement on line {}: {a} != {b}",
                i + 1
            );
        } else if actual.starts_with("TEXT ") {
            let pairs = |line: &str| {
                line.trim_start_matches("TEXT ")
                    .replace(['{', '}', '\\'], " ")
                    .split_whitespace()
                    .map(|v| v.parse::<f64>().unwrap())
                    .collect::<Vec<_>>()
            };
            assert_eq!(pairs(actual), pairs(expected));
        } else {
            assert_eq!(*actual, expected);
        }
    }
}
