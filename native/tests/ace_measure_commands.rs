use std::fs;
use std::process::Command;

#[test]
fn numeric_measurements_and_reduction_through_tcl() {
    let work = tempfile::tempdir().unwrap();
    fs::write(work.path().join("pulse.csv"),"time [ns],VIN,v(out)\n0,0,0\n1,0,0\n3,2,1\n4,2,2\n5,2,2\n6,1,2\n7,0,1\n8,0,0\n11,0,0\n13,2,1\n14,2,2\n15,2,2\n16,1,2\n17,0,1\n18,0,0\n21,0,0\n23,2,1\n24,2,2\n25,2,2\n26,1,2\n27,0,1\n28,0,0\n").unwrap();
    fs::write(
        work.path().join("sweep.dat"),
        "#format 2dsweep temp\nTIME Y\n#sweep 20\n0 0\n1n 1\n2n 1\n#sweep 40\n0 0\n1n 2\n2n 2\n",
    )
    .unwrap();
    let script = work.path().join("measure.tcl");
    fs::write(&script, include_str!("fixtures/measure_commands.tcl")).unwrap();
    let run = Command::new(env!("CARGO_BIN_EXE_waveview-rust"))
        .current_dir(work.path())
        .arg("-ace_no_gui")
        .arg(script)
        .output()
        .unwrap();
    let error = String::from_utf8_lossy(&run.stderr);
    if error.contains("ACE requires Tcl") && std::env::var_os("WAVEVIEW_TCL_LIBRARY").is_none() {
        return;
    }
    assert!(run.status.success(), "{error}");
    assert_eq!(
        fs::read_to_string(work.path().join("loop.csv"))
            .unwrap()
            .lines()
            .next(),
        Some("frequency [Hz],v(loop) · Re,v(loop) · Im")
    );
    assert_eq!(
        String::from_utf8(run.stdout).unwrap().trim(),
        "all measurement commands passed"
    );
}

fn adc_export(gui: bool) {
    let work = tempfile::tempdir().unwrap();
    let source =
        std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join("../tests/reference/adc.raw");
    fs::copy(source, work.path().join("adc.raw")).unwrap();
    let script = work.path().join("adc.tcl");
    fs::write(&script, include_str!("fixtures/adc_export.tcl")).unwrap();
    let run = Command::new(env!("CARGO_BIN_EXE_waveview-rust"))
        .current_dir(work.path())
        .arg(if gui { "-ace_gui" } else { "-ace_no_gui" })
        .arg(script)
        .output()
        .unwrap();
    let error = String::from_utf8_lossy(&run.stderr);
    if error.contains("ACE requires Tcl") && std::env::var_os("WAVEVIEW_TCL_LIBRARY").is_none() {
        return;
    }
    assert!(run.status.success(), "{error}");
    for (format, signature) in [
        ("bmp", b"BM".as_slice()),
        ("png", b"\x89PNG".as_slice()),
        ("jpg", b"\xff\xd8\xff".as_slice()),
    ] {
        let data = fs::read(work.path().join(format!("spectrum {format}"))).unwrap();
        assert!(data.starts_with(signature));
        let image = image::load_from_memory(&data).unwrap().to_rgb8();
        assert_eq!(image.dimensions(), (1000, 500));
        // The measured tone has bin 5 of 64 and power 0 dBc, at pixel (122,80).
        assert!((118..126).any(|x| (78..87).any(|y| {
            let [r, g, b] = image.get_pixel(x, y).0;
            g.saturating_sub(r) > 15 && g > b
        })));
        // The metric table has ink at each of the 13 numerical values in the right column.
        for i in 0..13 {
            let baseline = 90 + i * 25;
            assert!(
                (850..980)
                    .any(|x| (baseline - 12..baseline + 12)
                        .any(|y| image.get_pixel(x, y).0[0] < 150)),
                "{format} export has no visible numeric value in ADC measurement row {}",
                i + 1
            );
        }
    }
    if gui {
        let samples = fs::read(work.path().join("samples.png")).unwrap();
        let err = fs::read(work.path().join("error.png")).unwrap();
        assert_ne!(
            fs::read(work.path().join("spectrum-bin.png")).unwrap(),
            fs::read(work.path().join("spectrum png")).unwrap()
        );
        assert_ne!(samples, err);
        assert_ne!(samples, fs::read(work.path().join("spectrum png")).unwrap());
    }
}

#[test]
fn analysis_filter_and_adc_report_export() {
    adc_export(false)
}

#[test]
#[ignore = "requires a real Tk display"]
fn adc_dashboard_exports_the_selected_graph() {
    adc_export(true)
}
