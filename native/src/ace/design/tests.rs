use super::*;
use std::fs;
fn fixture(n: &str) -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("../tests")
        .join(n)
}
const DECK: &str = "* local hierarchy
.subckt FILTER input output g PARAMS: rval=1k cv=1p
R1 input internal 'rval'
C1 internal g 'cv'
Vsense internal output DC 0
Fcopy follower g Vsense 2
Rlocal follower g 1k
.ends
.param resist=2k
V1 in 0 DC 0 AC 1 PWL(0 0 2n 1 4n 1)
XU in out 0 FILTER PARAMS: rval='resist*2' cv=2p
Rload out 0 5k
.tran 1n 5n
.end
";
#[test]
fn real_hierarchy_probing_and_non_destructive_flattening() {
    let work = tempfile::tempdir().unwrap();
    let src = work.path().join("hierarchy.sp");
    fs::write(&src, DECK).unwrap();
    let mut s = State::new("");
    let mut call = |v: &[&str]| run(&mut s, v);
    let id = call(&[
        "sx_import_design",
        "-design",
        "filter",
        "-spice",
        src.to_str().unwrap(),
    ])
    .unwrap();
    assert_eq!(call(&["sx_current_design", "filter"]).unwrap(), id);
    assert_eq!(
        call(&["sx_get_instance_definition", "XU"]).unwrap(),
        "FILTER"
    );
    assert_eq!(
        call(&["sx_get_instance_parameter", "XU", "rval"]).unwrap(),
        "4000"
    );
    call(&["sx_design_scope", "topcell/XU"]).unwrap();
    assert_eq!(
        call(&["sx_get_instance_parameter", "R1", "R"]).unwrap(),
        "4000"
    );
    assert!(call(&["sx_trace_connection", "output"])
        .unwrap()
        .contains("XU/output"));
    assert!(call(&["sx_dump_connections", "output"])
        .unwrap()
        .contains("Rload"));
    let result = call(&["sx_show_parasitic", "output"]).unwrap();
    assert!(result.contains("Rload") && result.contains("5000"));
    let linked = call(&[
        "sx_bind_waveform",
        &id,
        fixture("fixtures/mixed_bridge.tr0").to_str().unwrap(),
    ])
    .unwrap();
    assert!(linked.starts_with("wvs_file_"));
    let matched = call(&["sx_design_signal", "output"]).unwrap();
    assert!(matched.starts_with("wvs_wave_"));
    assert_eq!(
        call(&["sx_get_wave_schematic_name", &matched]).unwrap(),
        "XU/output"
    );
    let output = work.path().join("flat.sp");
    call(&["sx_write_flatten_netlist", output.to_str().unwrap()]).unwrap();
    let text = fs::read_to_string(&output).unwrap();
    assert!(text.contains("XU/R1 (hierarchy.sp:3)") && text.contains("in n__XU__internal 4000"));
    assert!(text.contains("V__XU__Vsense 2"));
    assert!(call(&["sx_write_flatten_netlist", src.to_str().unwrap()]).is_err());
    assert_eq!(fs::read_to_string(src).unwrap(), DECK);
}

#[test]
fn original_source_stimuli_and_hspice_measurement_results() {
    let dir = tempfile::tempdir().unwrap();
    let mut s = State::new("");
    let deck = fixture("reference/stimuli.sp");
    run(
        &mut s,
        &["sx_import_design", "-spice", deck.to_str().unwrap()],
    )
    .unwrap();
    let path = dir.path().join("export.pwl");
    let target = path.to_str().unwrap();
    run(&mut s, &["sx_convert_stimuli", target, "5n"]).unwrap();
    let got = crate::io::load(&path).unwrap().remove(0);
    let oracle = crate::io::load(&fixture("reference/stimuli.pwl"))
        .unwrap()
        .remove(0);
    for sig in &oracle.signals {
        let y = |s: &crate::io::Signal, t| {
            if let crate::io::Values::Analog(values) = &s.y {
                crate::analysis::interpolate(&s.x, values, t).unwrap()
            } else {
                panic!()
            }
        };
        let a = got.signals.iter().find(|n| n.name == sig.name).unwrap();
        for i in 0..=100 {
            let t = i as f64 * 5e-11;
            assert!((y(a, t) - y(sig, t)).abs() < 1e-10);
        }
    }
    run(&mut s, &["sx_extract_PWL_source", target]).unwrap();
    assert!(fs::read_to_string(&path)
        .unwrap()
        .contains("Vdata in 0 PWL"));
    run(&mut s, &["sx_extract_meas", target]).unwrap();
    assert!(fs::read_to_string(&path).unwrap().contains("*.PROBE V(in)"));
    let handle = s
        .open(fixture("fixtures/measure_delay.tr0").to_str().unwrap())
        .unwrap();
    let dest = dir.path().join("delay.mt0");
    run(
        &mut s,
        &[
            "sx_hspice_measure",
            &handle,
            fixture("fixtures/measure_delay.sp").to_str().unwrap(),
            dest.to_str().unwrap(),
            "10",
            "mt0",
        ],
    )
    .unwrap();
    let af = crate::io::load(&dest).unwrap().remove(0);
    let ef = crate::io::load(&fixture("fixtures/measure_delay.mt0"))
        .unwrap()
        .remove(0);
    let device_vals = |s: &crate::io::Signal| match &s.y {
        crate::io::Values::Analog(v) => v[0],
        _ => panic!(),
    };
    let mut compared = 0;
    for expected in &ef.signals {
        if expected.name == "temper" {
            continue;
        }
        let actual = af.signals.iter().find(|a| a.name == expected.name).unwrap();
        let a = device_vals(actual);
        let b = device_vals(expected);
        assert!(
            (a - b).abs() <= 1e-20_f64.max(b.abs() * 1e-8),
            "{} {a} != {b}",
            expected.name
        );
        compared += 1;
    }
    assert_eq!(compared, 17);
}

#[test]
fn included_mos_parameters_passive_paths_and_unsupported_flattening() {
    let dir = tempfile::tempdir().unwrap();
    let inc = dir.path().join("process section.inc");
    fs::write(&inc,"* MOS parameters\n.param base=1u\n.subckt gate d g\nM1 d g 0 0 NMOS w='2*base' l=.5u m=3\n.ends\n").unwrap();
    let deck = dir.path().join("mos.sp");
    fs::write(&deck,"* hierarchical MOS\n.include 'process section.inc'\nX1 out gate gate\nRload out 0 5k\n.end\n").unwrap();
    let mut state = State::new("");
    run(
        &mut state,
        &["sx_import_design", "-spice", deck.to_str().unwrap()],
    )
    .unwrap();
    let actual = run(&mut state, &["sx_report_net_wl", "out"]).unwrap();
    assert!(
        actual.contains("X1/M1") && actual.contains("0.000002") && actual.contains("0.0000005")
    );
    let output = dir.path().join("flat.sp");
    fs::write(&output, "keep").unwrap();
    assert!(run(
        &mut state,
        &["sx_write_flatten_netlist", output.to_str().unwrap()]
    )
    .is_err());
    assert_eq!(fs::read_to_string(&output).unwrap(), "keep");
    assert!(run(&mut state, &["sx_extract_meas", inc.to_str().unwrap()]).is_err());
    let other = dir.path().join("network.sp");
    fs::write(&other,"* local parameters\n.param k=1\n.subckt inner p params: k=2 a='3*k'\nR1 p 0 'a'\n.ends\nX1 x inner\nX2 y inner k=8\n.end\n").unwrap();
    run(
        &mut state,
        &["sx_import_design", "-spice", other.to_str().unwrap()],
    )
    .unwrap();
    assert_eq!(
        run(&mut state, &["sx_get_instance_parameter", "X1", "k"]).unwrap(),
        "2"
    );
    assert_eq!(
        run(&mut state, &["sx_get_instance_parameter", "X1/R1", "r"]).unwrap(),
        "6"
    );
    assert_eq!(
        run(&mut state, &["sx_get_instance_parameter", "X2/R1", "r"]).unwrap(),
        "24"
    );
}

#[test]
fn differential_crossings_ac_units_and_failed_cards() {
    use serde_json::json;
    let root = tempfile::tempdir().unwrap();
    let mut s = State::new("");
    let check = |s: &mut State,
                 unit: &str,
                 x: &[f64],
                 columns: &[(&str, [f64; 3])],
                 text: &str,
                 expected: &str| {
        let file = root.path().join(format!("{unit}.wvs"));
        let traces = columns
            .iter()
            .map(|(name, values)| json!([name, "analog", 0, values]))
            .collect::<Vec<_>>();
        let run = json!({"name":"test","unit":unit,"start":x[0],"end":x[x.len()-1],"axes":[x],"traces":traces,"view":{"left":x[0],"right":x[x.len()-1],"selected":[0],"cursors":[null,null]}});
        fs::write(
            &file,
            json!({"version":1,"active":0,"runs":[run]}).to_string(),
        )
        .unwrap();
        let f = s.open(file.to_str().unwrap()).unwrap();
        let cmds = root.path().join("cards.sp");
        fs::write(&cmds, text).unwrap();
        let out = root.path().join("measure.lis");
        super::run(
            s,
            &[
                "sx_hspice_measure",
                &f,
                cmds.to_str().unwrap(),
                out.to_str().unwrap(),
                "8",
                "lis",
            ],
        )
        .unwrap();
        assert_eq!(fs::read_to_string(out).unwrap(), expected);
    };
    check(&mut s,"ns",&[0.,1.,2.],&[("x",[0.,2.,3.]),("y",[2.,1.,0.])],
        "* domain\n.meas tran cross when v(x)=v(y) rise=1\n.meas tran delta find v(x,y) at=1n\n.meas tran noedge when v(x)=999 rise=last\n",
        "cross = 6.6666667e-10\ndelta = 1\nnoedge = failed\n");
    check(&mut s,"MHz",&[1.,2.,3.],&[("v(out) · 幅值",[2.,1.,0.5]),("v(out) · 相位 °",[-80.,-110.,-140.])],
        "* domain\n.meas ac ugf when vdb(out)=0 fall=1\n.meas ac phase find vp(out) at=ugf\n.meas ac pm param='180 + phase'\n.meas tran wrong max v(out)\n",
        "ugf = 2000000\nphase = -110\npm = 70\nwrong = failed\n");
}

#[test]
fn error_report_preserves_headless_rows_and_handle_lifetime() {
    let dir = tempfile::tempdir().unwrap();
    let file = dir.path().join("tiny.errt");
    let path = file.to_str().unwrap();
    fs::write(path, "\u{feff}Violation #1: Setup: sig=foo ref=clk tsig=3e-9 tref=2e-9\nViolation #2: Hold: node = D[4]\n   time=2ns, ref = CLK\n#other\n-1.25  11 3 supply:out  too low\nFATAL: model missing\n").unwrap();
    let mut state = State::new("");
    let h = state.dispatch(&["sx_open_err_file", path]).unwrap();
    assert_eq!(state.dispatch(&["sx_is_obj", &h]).unwrap(), "1");
    let rows = &state.designs.reports[&h];
    assert_eq!(rows.len(), 4);
    assert_eq!(&rows[0][..5], ["1", "Setup", "foo", "clk", "s"]);
    assert_eq!(rows[0][5].parse::<f64>().unwrap(), 3e-9);
    assert_eq!(rows[0][6].parse::<f64>().unwrap(), 2e-9);
    assert_eq!(&rows[1][..5], ["2", "Hold", "D[4]", "CLK", "s"]);
    assert_eq!(rows[1][5].parse::<f64>().unwrap(), 2e-9);
    assert_eq!(
        &rows[2][1..6],
        ["电压越界 (11/3)", "supply:out", "", "原始单位", "-1.25"]
    );
    assert_eq!(&rows[3][1], "FATAL");
    let expected = list(rows.iter().map(|r| list(r.iter())));
    assert_eq!(
        state.dispatch(&["wvs_error_report_rows", &h]).unwrap(),
        expected
    );
    state.dispatch(&["sx_close_sim_file", &h]).unwrap();
    assert_eq!(state.dispatch(&["sx_is_obj", &h]).unwrap(), "0");
    assert!(state.dispatch(&["wvs_error_report_rows", &h]).is_err());
    fs::write(path, "# header\n").unwrap();
    assert!(state.dispatch(&["sx_open_err_file", path]).is_err());
}
