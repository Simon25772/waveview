use super::*;
use std::path::PathBuf;

fn fixture(file: &str) -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("../tests")
        .join(file)
}

fn values(signal: &Signal) -> &[f64] {
    let Values::Analog(values) = &signal.y else {
        panic!("expected analog samples")
    };
    values
}

#[test]
fn raw_time_and_complex_fixtures() {
    let data = load(&fixture("reference/ramp.raw")).unwrap().remove(0);
    assert_eq!(data.unit, "s");
    assert_eq!(values(&data.signals[1]), &[0., 0.25, 0.5, 0.75]);
    assert!(Arc::ptr_eq(&data.signals[0].x, &data.signals[1].x));
    let ac = load(&fixture("reference/linear_complex.raw"))
        .unwrap()
        .remove(0);
    assert_eq!(ac.signals.len(), 16);
    assert_eq!(ac.unit, "Hz");
    for entry in std::fs::read_dir(fixture("reference")).unwrap() {
        let file = entry.unwrap().path();
        if file.extension().is_some_and(|s| s == "raw") {
            assert!(load(&file).unwrap().iter().all(|d| !d.signals.is_empty()));
        }
    }
}

#[test]
fn numeric_and_logic_file_fixtures() {
    for file in [
        "fixtures/mixed_bridge.tr0",
        "fixtures/pam-link.tr0",
        "fixtures/measure_delay.tr0",
        "fixtures/current_debug.tr0",
        "fixtures/sweep_divider.sw0",
        "fixtures/mixed_bridge.vcd",
    ] {
        let data = load(&fixture(file)).unwrap();
        assert!(
            data.iter()
                .all(|d| !d.signals.is_empty() && !d.signals[0].x.is_empty()),
            "{file}"
        );
    }
    let noise = load(&fixture("reference/noise.s2p")).unwrap();
    assert_eq!(noise[0].signals[0].x[0], 1e9);
    assert_eq!(
        values(
            &noise[0]
                .signals
                .iter()
                .find(|s| s.name == "S(2,1) · Re")
                .unwrap()
        )[0],
        1.5
    );
    assert_eq!(values(&noise[1].signals[3])[0], 15.);
}

#[test]
fn tables_and_vcd_aliases() {
    let data = csv::read("time (ns),\"v(1,2)\",b\n0,1,2\n1,3,4\n", "file".into(), ',').unwrap();
    assert_eq!(data[0].signals[0].name, "v(1,2)");
    assert_eq!(values(&data[0].signals[0]), &[1., 3.]);
    assert!(csv::read("t,a\n1,2\n0,3", "bad".into(), ',').is_err());
    let data = vcd::read("$timescale 10ps $end $scope module top $end $var wire 1 ! clk $end $var wire 1 ! alias $end $enddefinitions $end #0 0! #2 1! #3 x! #4 z!", "vcd".into()).unwrap();
    assert_eq!(data[0].unit, "ps");
    assert_eq!(&*data[0].signals[0].x, &[0., 20., 30., 40.]);
    let Values::Logic(samples) = &data[0].signals[1].y else {
        panic!()
    };
    assert_eq!(samples.iter().collect::<Vec<_>>(), ["0", "1", "x", "z"]);
}

#[test]
fn binary_raw_fast_access_and_interleaved() {
    for fast in [false, true] {
        let flag = if fast { "real fastaccess" } else { "real" };
        let mut data = format!("Title: test\nPlotname: Transient Analysis\nFlags: {flag}\nCommand: LTspice\nNo. Variables: 2\nNo. Points: 2\nVariables:\n0 time time\n1 v(out) voltage\nBinary:\n").into_bytes();
        if fast {
            for t in [0., 1e-9f64] {
                data.extend(t.to_le_bytes());
            }
            for y in [1., 2f32] {
                data.extend(y.to_le_bytes());
            }
        } else {
            for (t, y) in [(0., 1.), (1e-9f64, 2f32)] {
                data.extend(t.to_le_bytes());
                data.extend(y.to_le_bytes());
            }
        }
        let result = raw::read(&data).unwrap();
        assert_eq!(values(&result[0].signals[0]), &[1., 2.]);
        assert_eq!(&*result[0].signals[0].x, &[0., 1e-9]);
        data.pop();
        assert!(raw::read(&data).is_err());
    }
}

#[test]
fn legacy_workspace_data_and_views() {
    use serde_json::json;
    use std::io::Write;
    use zip::{write::SimpleFileOptions, CompressionMethod, ZipWriter};
    let temp = tempfile::tempdir().unwrap();
    let path = temp.path().join("old.wvs");
    let mut run = json!({"name":"demo","unit":"ns","start":0,"end":1,"view":{"left":0,"right":1,"selected":[1],"cursors":[0.25,null]}});
    run["axes"] = json!([[0., 1.]]);
    run["traces"] = json!([
        ["a", "analog", 0, [0.5, "nan"]],
        ["b", "bus", 0, ["01", "xz"]]
    ]);
    let doc = json!({"version":1,"active":0,"runs":[run.clone()]});
    let mut writer = flate2::write::GzEncoder::new(
        std::fs::File::create(&path).unwrap(),
        flate2::Compression::fast(),
    );
    serde_json::to_writer(&mut writer, &doc).unwrap();
    writer.finish().unwrap();
    let old = read_legacy_session(&path).unwrap();
    assert_eq!(old.views[0].selected, [1]);
    assert_eq!(old.views[0].cursors[0], Some(0.25));
    assert!(values(&old.datasets[0].signals[0])[1].is_nan());

    run.as_object_mut().unwrap().remove("axes");
    run["traces"] = json!([
        ["a", "analog", 0, 1],
        ["b", "bus", 0, 2],
        ["c", "digital", 0, 3]
    ]);
    let doc = json!({"version":2,"active":0,"runs":[run],"columns":[["double",2],["double",2],["bus",2],["digital",2]]});
    let mut archive = ZipWriter::new(std::fs::File::create(&path).unwrap());
    let opts = SimpleFileOptions::default().compression_method(CompressionMethod::Deflated);
    archive.start_file("workspace.json", opts).unwrap();
    serde_json::to_writer(&mut archive, &doc).unwrap();
    for (i, s) in [vec![0f64, 1.], vec![0.5, 2.]].iter().enumerate() {
        archive.start_file(format!("columns/{i}"), opts).unwrap();
        for v in s {
            archive.write_all(&v.to_le_bytes()).unwrap()
        }
    }
    for (id, states) in [(2, "01\nxz\n"), (3, "01")] {
        archive.start_file(format!("columns/{id}"), opts).unwrap();
        archive.write_all(states.as_bytes()).unwrap();
    }
    archive.finish().unwrap();
    let stored = load(&path).unwrap().remove(0);
    assert!(Arc::ptr_eq(&stored.signals[0].x, &stored.signals[2].x));
    assert_eq!(values(&stored.signals[0]), &[0.5, 2.]);
    let Values::Logic(bus) = &stored.signals[1].y else {
        panic!()
    };
    assert_eq!(bus.get(1), Some("xz"));
}

#[test]
fn spectre_binary_and_ascii_agree_on_measured_waveforms() {
    let ascii = load(&fixture("fixtures/mixed_ams.psf")).unwrap().remove(0);
    let binary = load(&fixture("fixtures/mixed_ams.tran")).unwrap().remove(0);
    assert_eq!(binary.unit, "s");
    assert_eq!(binary.name, ascii.name);
    assert_eq!(binary.signals.len(), 2);
    for (a, b) in ascii.signals.iter().zip(&binary.signals) {
        assert_eq!(a.name, b.name);
        assert!(a.x.len() > 350);
        assert_eq!(a.x.len(), b.x.len());
        for (a, b) in
            a.x.iter()
                .zip(b.x.iter())
                .chain(values(a).iter().zip(values(b)))
        {
            assert!((a - b).abs() <= 1e-15 + 1e-5 * b.abs());
        }
    }
}

#[test]
fn tables_support_measurements_logic_and_outer_sweeps() {
    for name in [
        "fixtures/rc_network.ma0",
        "fixtures/rc_network.ms0",
        "fixtures/measure_delay.mt0",
    ] {
        let d = load(&fixture(name)).unwrap().remove(0);
        assert_eq!(d.unit, "alter");
        assert_eq!(d.signals[0].x[0], 1.);
    }
    let d = load(&fixture("fixtures/measure_delay.mt0"))
        .unwrap()
        .remove(0);
    assert_eq!(values(&d.signals[0])[0], 4.5e-9);
    let d = load(&fixture("fixtures/stateye-link.dat.gz")).unwrap();
    assert!(d.len() > 30);
    assert_eq!(d[2].signals.len(), 2);
    let d = load(&fixture("reference/adc_text_columns.dat")).unwrap();
    assert_eq!(values(&d[0].signals[1]), &[3., 8.]);
    let d=table::read("#format table #csv (Waveform Studio)\n#logic 0 8\n#radix hex\nTIME,voltage,word\n0,1.5,fe\n1,800m,11\n","table".into()).unwrap();
    let Values::Logic(bits) = &d[0].signals[1].y else {
        panic!()
    };
    assert_eq!(bits.get(0), Some("11111110"));
    assert_eq!(values(&d[0].signals[0])[1], 0.8);
    let plots = spice_table::print(
        "Index time v(x)\n0 0 0\n1 1n 1\nIndex time v(x)\n2 2n 2\nIndex freq v(z)\n0 1k 0.5\n",
    )
    .unwrap();
    assert_eq!(plots.len(), 2);
    assert_eq!(plots[0].signals[0].x.len(), 3);
    assert_eq!(plots[1].signals[0].x[0], 1e3);
}

#[test]
fn csdf_sparse_citi_sweeps_and_spice_sources() {
    let citi="CITIFILE A.01.01\nNAME RF\nVAR bias MAG 2\nVAR FREQ MAG 2\nDATA S[1,1] RI\nVAR_LIST_BEGIN\n1 2\nVAR_LIST_END\nSEG_LIST_BEGIN\nSEG 1e6 2e6 2\nSEG_LIST_END\nBEGIN\n1,2\n3,4\n5,6\n7,8\nEND\n";
    let result = citi::read(citi).unwrap();
    assert_eq!(result.len(), 2);
    assert_eq!(result[1].unit, "Hz");
    assert_eq!(values(&result[1].signals[0]), &[5., 7.]);
    assert_eq!(result[0].signals[0].x[1], 2e6);
    let csdf="#H\nSOURCE='PSpice' ANALYSIS='AC' SWEEPVAR='HERTZ' NODES='2'\n#N 'out' 'in'\n#C 1 1 3 / 4 : 1\n#C 2 2 1/0:1 0/2:2\n#;\n";
    let d = csdf::read(csdf).unwrap().remove(0);
    assert_eq!(d.unit, "Hz");
    assert_eq!(values(&d.signals[2]), &[5., 1.]);
    assert_eq!(d.signals[4].x.len(), 1);
    let stim = load(&fixture("reference/stimuli.pwl")).unwrap().remove(0);
    assert_eq!(stim.signals.len(), 3);
    assert_eq!(stim.signals[0].x.last(), Some(&5e-9));
    assert!((values(&stim.signals[2])[3] - 0.5).abs() < 1e-12);
}
#[test]
fn matlab_level_four_logic_analog_and_big_endian() {
    let data = csv::read("t,volts\n0,1.25\n1,3.5", "run".into(), ',')
        .unwrap()
        .remove(0);
    let mut signals = data.signals;
    signals.push(Signal {
        name: "bus".into(),
        x: signals[0].x.clone(),
        y: Values::Logic(vec!["xz".into(), "01".into()].into()),
    });
    let data = Dataset {
        name: "run".into(),
        unit: "s".into(),
        signals,
    };
    let mut file = Vec::new();
    write_mat(&mut file, &data, &[0, 1]).unwrap();
    let old = mat::read(&file).unwrap().remove(0);
    assert_eq!(values(&old.signals[0]), &[1.25, 3.5]);
    assert_eq!(old.unit, "s");
    let Values::Logic(bus) = &old.signals[1].y else {
        panic!()
    };
    assert_eq!(bus.get(0), Some("xz"));
    let mut binary = Vec::new();
    for (label, num) in [("time", [0., 2.]), ("out", [3., 5.])] {
        for v in [1000i32, 2, 1, 0, (label.len() + 1) as i32] {
            binary.extend(v.to_be_bytes())
        }
        binary.extend(label.as_bytes());
        binary.push(0);
        for v in num {
            binary.extend(f64::to_be_bytes(v));
        }
    }
    let d = mat::read(&binary).unwrap().remove(0);
    assert_eq!(d.unit, "s");
    assert_eq!(values(&d.signals[0]), &[3., 5.]);
}
#[test]
fn hspice_framing_endian_and_mixed_precision() {
    for version in [9601, 2001, 2013] {
        for le in [false, true] {
            let to_u32 = |n: u32| if le { n.to_le_bytes() } else { n.to_be_bytes() };
            let mut data = Vec::new();
            let frame = |data: &mut Vec<u8>, body: &[u8]| {
                for n in [4, 0, 4, body.len() as u32] {
                    data.extend(to_u32(n));
                }
                data.extend(body);
                data.extend(to_u32(body.len() as u32));
            };
            let header = format!("0002000000000000{version:08} names 0 1 TIME v(out) $&%#");
            frame(&mut data, header.as_bytes());
            let mut points = Vec::new();
            let mut num = |x: f64, n: usize| {
                if n == 4 {
                    let x = x as f32;
                    points.extend(if le { x.to_le_bytes() } else { x.to_be_bytes() })
                } else {
                    points.extend(if le { x.to_le_bytes() } else { x.to_be_bytes() })
                }
            };
            let coord = if version == 9601 { 4 } else { 8 };
            let val = if version == 2001 { 8 } else { 4 };
            num(0., coord);
            num(1.5, val);
            num(2., coord);
            num(3., val);
            num(1e30, coord);
            // Split a numeric sample across two physical POST records.
            frame(&mut data, &points[..3]);
            frame(&mut data, &points[3..]);
            let d = hspice::read(&data, "tr").unwrap().remove(0);
            assert_eq!(&*d.signals[0].x, &[0., 2.]);
            assert_eq!(values(&d.signals[0]), &[1.5, 3.]);
            data.pop();
            assert!(hspice::read(&data, "tr").is_err());
        }
    }
}

#[test]
fn wfm_scaling_and_indexed_out_events() {
    let mut data = vec![0u8; 838];
    data[..10].copy_from_slice(b"\xf0\xf0:WFM#003");
    data[15] = 2;
    for (off, v) in [
        (16, 838u32),
        (114, 1),
        (118, 1),
        (122, 2),
        (822, 2),
        (826, 8),
        (830, 10),
        (834, 10),
    ] {
        data[off..off + 4].copy_from_slice(&v.to_be_bytes());
    }
    for (off, v) in [(168, 0.5f64), (176, -2.), (488, 2e-9), (496, -1e-9)] {
        data[off..off + 8].copy_from_slice(&v.to_be_bytes());
    }
    for v in [9i16, 2, 3, 4, 8] {
        data.extend(v.to_be_bytes());
    }
    let d = scope::tek(&data, "capture".into()).unwrap().remove(0);
    assert_eq!(values(&d.signals[0]), &[-1., -0.5, 0.]);
    assert_eq!(d.signals[0].x[0], -1e-9);
    let d=table::indexed_out(";! output_format 5.3\n.time_resolution 1e-5\n.index v(out) 0 v\n.index flag 1 l\n0\n0 0\n1 0\n100000\n0 .75\n1 10\n").unwrap().remove(0);
    assert_eq!(values(&d.signals[0]), &[0., 0.75]);
    let Values::Logic(v) = &d.signals[1].y else {
        panic!()
    };
    assert_eq!(v.get(1), Some("x"));
}

#[test]
fn portable_workspace_keeps_all_runs_after_source_removal_and_publishes_atomically() {
    let temp = tempfile::tempdir().unwrap();
    let source = temp.path().join("source.raw");
    std::fs::copy(fixture("reference/ramp.raw"), &source).unwrap();
    let analog = load(&source).unwrap().remove(0);
    let digital = load(&fixture("fixtures/mixed_bridge.vcd"))
        .unwrap()
        .remove(0);
    let a = LegacyView {
        group_lanes: vec![],
        overlay: false,
        rf: None,
        left: 0.,
        right: 3e-9,
        cursors: [Some(1e-9), None],
        selected: vec![1],
        log: true,
        radix: Some("十六进制".into()),
    };
    let b = LegacyView {
        group_lanes: vec![],
        overlay: false,
        rf: None,
        left: 0.,
        right: 5.,
        cursors: [None, Some(2.)],
        selected: vec![0],
        log: false,
        radix: None,
    };
    let target = temp.path().join("self-contained.wvs");
    write_portable_session(&target, &[(&analog, a.clone()), (&digital, b)], 1).unwrap();
    std::fs::remove_file(source).unwrap();
    let restored = read_legacy_session(&target).unwrap();
    assert_eq!(restored.active, 1);
    assert!(restored.views[0].log);
    assert_eq!(restored.views[0].radix.as_deref(), Some("十六进制"));
    assert_eq!(restored.datasets.len(), 2);
    assert_eq!(restored.views[0].selected, [1]);
    assert_eq!(restored.views[0].cursors, [Some(1e-9), None]);
    assert!(Arc::ptr_eq(
        &restored.datasets[0].signals[0].x,
        &restored.datasets[0].signals[1].x
    ));
    assert_eq!(
        values(&restored.datasets[0].signals[1]),
        values(&analog.signals[1])
    );
    let kept = std::fs::read(&target).unwrap();
    let mut bad = analog.clone();
    bad.signals[0].y = Values::analog(vec![3.]);
    assert!(write_portable_session(&target, &[(&bad, a)], 0).is_err());
    assert_eq!(std::fs::read(target).unwrap(), kept);
}

#[test]
fn digital_vectors_wsf_and_characterization_units() {
    let d = vector::read(
        "signal a b[3:0] c d\nradix 1 4 2\ntunit ns\nio iii\n0 1 f3\n#4 0 Z1\n# 2 1 2X\n",
        "vectors".into(),
    )
    .unwrap()
    .remove(0);
    let Values::Logic(bus) = &d.signals[1].y else {
        panic!()
    };
    assert_eq!(bus.iter().collect::<Vec<_>>(), ["1111", "zzzz", "0010"]);
    assert!((d.signals[0].x[2] - 6e-9).abs() < 1e-22);
    let wsf="HEADER\n\"WSFversion\" \"2.00\"\n\"#sweeps\" \"1\"\nTYPE\n\"#seconds\" FLOAT\n\"#volts\" FLOAT\nSWEEP\n\"time\" 1\nVARIABLE\n\"v(out)\" 2\nVALUE\n1 0 2 3\n1 1n 2 5\nEND\n";
    let d = characterization::wsf(wsf, "tran".into()).unwrap().remove(0);
    assert_eq!(d.unit, "s");
    assert_eq!(values(&d.signals[0]), &[3., 5.]);
    let ibis = "[IBIS Ver] 4.2\n[Model] driver\n[Pullup]\n1 2m 1m NA\n0 0 0 NA\n[End]\n";
    let d = characterization::ibis(ibis).unwrap().remove(0);
    assert_eq!(d.signals.len(), 2);
    assert_eq!(values(&d.signals[0]), &[0., 0.002]);
    let lib="library (lib) {time_unit : \"1ns\"; capacitive_load_unit (1,pf); lu_table_template (cap) {variable_1 : total_output_net_capacitance; index_1 (\"1,2\");} cell (INV){pin (Q){timing () {related_pin : \"A\"; cell_fall(cap) { values(\"2,3\");}}}}}";
    let d = liberty::read(lib).unwrap().remove(0);
    assert_eq!(d.unit, "F");
    assert_eq!(&*d.signals[0].x, &[1e-12, 2e-12]);
    assert!((values(&d.signals[0])[1] - 3e-9).abs() < 1e-22);
}

#[test]
fn ade_catalog_loads_only_declared_local_results() {
    let tmp = tempfile::tempdir().unwrap();
    let base = tmp.path();
    let index = base.join("runObjFile");
    std::fs::write(&index,"HEADER\nTYPE\nVALUE\n\"Root\" \"runObject\" ( (\"\") \"\" (\"temp\") )\n\"temp=25\" \"runObject\" ( (\"corner/logFile\") \"Root\" () ) PROP(\"temp\" 25)\nEND\n").unwrap();
    let corner = base.join("corner");
    std::fs::create_dir(&corner).unwrap();
    std::fs::write(
        corner.join("logFile"),
        "HEADER\nTYPE\nVALUE\n\"dc\" \"analysisInst\" (\"dc\" \"op.dc\" \"PSF\" \"\" ())\nEND",
    )
    .unwrap();
    std::fs::write(corner.join("op.dc"),"HEADER\n\"analysis name\" \"dc\"\nTYPE\n\"V\" FLOAT DOUBLE PROP(\"units\" \"V\")\nVALUE\n\"out\" \"V\" .75\nEND\n").unwrap();
    let d = load(&index).unwrap();
    assert_eq!(d.len(), 1);
    assert!(d[0].name.ends_with("temp=25"));
    assert_eq!(d[0].signals[0].name, "out.V");
    assert_eq!(values(&d[0].signals[0]), &[0.75]);
    std::fs::write(
        corner.join("logFile"),
        "HEADER\nTYPE\nVALUE\n\"dc\" \"analysisInst\" (\"dc\" \"../runObjFile\" \"PSF\")\nEND",
    )
    .unwrap();
    assert!(load(&index).is_err());
}
#[test]
fn line_models_statistics_and_hspice_operating_points() {
    let z=line_model::wzo("** [line] Characteristic Impedance Matrix\n.MODEL ZO SP N=1 MATRIX=SYMMETRIC\n+ DATA=2\n+ 2e6 2 3\n+ 1e6 5 7").unwrap();
    assert_eq!(&*z[0].signals[0].x, &[1e6, 2e6]);
    assert_eq!(values(&z[0].signals[0]), &[5., 2.]);
    let r = line_model::rlgc("2\n(1 2 3)\n[4 5 6]").unwrap();
    assert_eq!(r[0].signals.len(), 18);
    assert_eq!(values(&r[0].signals[4]), &[5.]);
    let st=convert::stat_eye("WVS_STATEYE_1\nMATRIX stateye-2\n#format 2dsweep Y\nTIME stateye-2\n#sweep 0.5\n0 .3\n1e-9 .4\nMATRIX ber-2\nTIME ber-2\n#sweep .5\n0 .08\n1e-9 .06\n").unwrap();
    assert_eq!(st[0].signals.len(), 2);
    assert_eq!(values(&st[0].signals[1]), &[0.08, 0.06]);
    let av=spice_table::variation("<<val>> # Global_Variation 20.0000% Local_Variation 79.0000% IRV_Variation 1%\nR1 78.0000% 0").unwrap();
    assert_eq!(values(&av[0].signals[3]), &[78.]);
    let op=spice_table::saved_op("*** BEGIN: Saved Operating Point ***\n.nodeset\n+ vin=500m\n*** END: Saved Operating Point ***","test".into()).unwrap();
    assert_eq!(values(&op[0].signals[0]), &[0.5]);
}

#[test]
fn legacy_wvs_preserves_noise_and_per_port_impedance_under_a_custom_run_name() {
    use crate::{ace, analysis::rf};
    use serde_json::json;
    use std::io::Read;
    let temp = tempfile::tempdir().unwrap();
    let network = load(&fixture("fixtures/channel_unequal.s2p"))
        .unwrap()
        .remove(0);
    let noise = load(&fixture("reference/noise.s2p")).unwrap().remove(1);
    for (source, expected, equation) in [
        (&network, [25.0, 100.0], "real(rf('zp',1,1))"),
        (&noise, [75.0, 75.0], "rf('nf')"),
    ] {
        let axis = &*source.signals[0].x;
        let view = json!({"left":axis[0],"right":axis.last().unwrap(),"selected":[0],"cursors":[null,null]});
        let traces = source
            .signals
            .iter()
            .map(|s| {
                let ys = values(s)
                    .iter()
                    .map(|v| {
                        if v.is_finite() {
                            json!(v)
                        } else {
                            json!(v.to_string())
                        }
                    })
                    .collect::<Vec<_>>();
                json!([s.name, "analog", 0, ys])
            })
            .collect::<Vec<_>>();
        let old = temp.path().join("renamed.wvs");
        let run = json!({"name":"Archival run","unit":"Hz","start":axis[0],"end":axis.last().unwrap(),"axes":[axis],"traces":traces,"view":view,"port_impedances":expected});
        std::fs::write(
            &old,
            json!({"version":1,"active":0,"runs":[run]}).to_string(),
        )
        .unwrap();
        let restored = read_legacy_session(&old).unwrap();
        assert_eq!(rf::references(&restored.datasets[0].name), Some(expected));
        let a = ace::calculate(source, equation).unwrap();
        let b = ace::calculate(&restored.datasets[0], equation).unwrap();
        for (before, after) in values(&a.signals[0]).iter().zip(values(&b.signals[0])) {
            assert!((before - after).abs() < 1e-11);
        }
        let output = temp.path().join("portable.wvs");
        write_portable_session(
            &output,
            &[(&restored.datasets[0], restored.views[0].clone())],
            0,
        )
        .unwrap();
        let mut archive = zip::ZipArchive::new(std::fs::File::open(&output).unwrap()).unwrap();
        let mut manifest = String::new();
        archive
            .by_name("workspace.json")
            .unwrap()
            .read_to_string(&mut manifest)
            .unwrap();
        let doc: serde_json::Value = serde_json::from_str(&manifest).unwrap();
        assert_eq!(doc["runs"][0]["port_impedances"], json!(expected));
        assert_eq!(
            rf::references(&read_legacy_session(&output).unwrap().datasets[0].name),
            Some(expected)
        );
    }
}
