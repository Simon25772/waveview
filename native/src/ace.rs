//! Waveform ACE commands. Tcl itself parses programs, expands lists, and runs control flow.
mod design;
mod dsp;
mod export;
mod eye;
mod files;
mod formula;
mod graph;
mod measure_cmds;
pub(crate) mod perl;
mod preferences;
mod scan;
mod stateye;
mod tcl;
use crate::{
    analysis,
    io::{self, Signal, Values},
};
use std::{
    collections::BTreeMap,
    path::{Path, PathBuf},
};
pub fn run(script: &Path, arg: &str, gui: bool) -> Result<i32, String> {
    tcl::run(script, arg, gui)
}

pub fn open_console_window(path: Option<&Path>) -> Result<(), String> {
    let mut command =
        std::process::Command::new(std::env::current_exe().map_err(|e| e.to_string())?);
    command.arg("-console");
    if let Some(path) = path {
        command.arg("-wf").arg(path);
    }
    let mut window = command.spawn().map_err(|e| e.to_string())?;
    std::thread::spawn(move || {
        let _ = window.wait();
    });
    Ok(())
}

pub fn console(paths: &[PathBuf], arg: &str) -> Result<i32, String> {
    use std::io::Write;
    let mut startup = tempfile::NamedTempFile::new().map_err(|e| e.to_string())?;
    for path in paths {
        let path = path
            .canonicalize()
            .map_err(|e| format!("{}: {e}", path.display()))?;
        let path = path.to_str().ok_or("Tcl console requires a Unicode path")?;
        let name = list([path]);
        let command = if path.to_ascii_lowercase().ends_with(".sx") {
            "sx_load_session"
        } else {
            "sx_open_sim_file_read"
        };
        writeln!(startup, "{command} {name}").map_err(|e| e.to_string())?;
    }
    writeln!(startup, "::waveformstudio::console::show").map_err(|e| e.to_string())?;
    tcl::run(startup.path(), arg, true)
}

// HSPICE carries the carrier voltage in its fixed header. The header precedes
// waveform samples in both ASCII POST and framed binary POST files.
fn carrier_magnitude(path: &Path) -> Option<f64> {
    use std::io::Read;
    let ext = path.extension()?.to_str()?.to_ascii_lowercase();
    let run = ext.strip_prefix("pn")?;
    if run.is_empty() || !run.bytes().all(|c| c.is_ascii_digit()) {
        return None;
    }
    let mut header = vec![];
    std::fs::File::open(path)
        .ok()?
        .take(4096)
        .read_to_end(&mut header)
        .ok()?;
    let header = String::from_utf8_lossy(&header).to_ascii_lowercase();
    let header = header.split("$&%#").next()?;
    let raw = header.split_once("carrier_mag:")?.1.trim_start();
    let raw = raw
        .split(|c: char| !matches!(c, '0'..='9' | '.' | '+' | '-' | 'e' | 'd'))
        .next()?;
    raw.replace('d', "e")
        .parse::<f64>()
        .ok()
        .filter(|v| v.is_finite() && *v > 0.)
}

fn equation_name(expression: &str) -> (&str, &str) {
    let text = expression.trim();
    return text
        .split_once('=')
        .filter(|(n, e)| {
            !e.starts_with('=')
                && !n.is_empty()
                && n.trim()
                    .chars()
                    .all(|c| c.is_alphanumeric() || matches!(c, '_' | '.' | ':'))
        })
        .map_or((text, text), |(n, e)| (n.trim(), e));
}

/// Evaluate the same expression language the -ace_no_gui command uses on an open dataset.
/// A scalar is returned as a single sample. Source coordinates stay in their displayed units.
pub fn calculate(data: &io::Dataset, expression: &str) -> Result<io::Dataset, String> {
    let (name, body) = equation_name(expression);
    let value = formula::evaluate(
        body,
        |raw, _| {
            let raw = raw.strip_prefix("0|").unwrap_or(raw);
            let raw = raw.strip_prefix("S-Par.").unwrap_or(raw);
            if let Some(logic) = data.signals.iter().find(|s| {
                s.name == raw
                    || matches!(&s.y, Values::Logic(_))
                        && s.name.replace('.', "/") == raw.replace('.', "/")
            }) {
                if let Values::Logic(c) = &logic.y {
                    return Ok(formula::Value::Logic(
                        formula::digital::Logic::from_samples(
                            &logic.x,
                            formula::digital::Words::Packed(c),
                            &data.unit,
                        )?,
                    ));
                }
            }
            let parts = |n: &str| {
                let s = data.signals.iter().find(|s| s.name == n)?;
                let Values::Analog(y) = &s.y else {
                    return None;
                };
                formula::Trace::from_samples(&s.x, y, &data.unit).ok()
            };
            if let Some(w) = parts(raw) {
                return Ok(formula::Value::Wave(w));
            }
            if let (Some(r), Some(i)) =
                (parts(&format!("{raw} · Re")), parts(&format!("{raw} · Im")))
            {
                return Ok(formula::Value::ComplexWave(r, i));
            }
            Err(format!("unknown analog signal {raw}"))
        },
        |op, args| formula::rf_value(&data.name, data.signals.iter(), op, args),
    )?;
    let scalar = |name: String, v| Signal {
        name,
        x: vec![0.0].into(),
        y: Values::Analog(vec![v]),
    };
    let mut output_unit = data.unit.clone();
    let mut trace = |label: String, w: formula::Trace| {
        let input_base = match data.unit.as_str() {
            "as" | "fs" | "ps" | "ns" | "us" | "µs" | "μs" | "ms" | "ks" => "s",
            "kHz" | "MHz" | "GHz" | "THz" => "Hz",
            u => u,
        };
        output_unit = if w.unit == input_base {
            data.unit.clone()
        } else {
            w.unit.into()
        };
        let scale = analysis::scale(&output_unit);
        let mut x = w.x.into_owned();
        if scale != 1.0 {
            for t in &mut x {
                *t /= scale;
            }
        }
        Signal {
            name: label,
            x: x.into(),
            y: Values::Analog(w.y.into_owned()),
        }
    };
    let signals = match value {
        formula::Value::Eye(e) => {
            return Ok(io::Dataset {
                name: name.into(),
                unit: "s".into(),
                signals: e
                    .folded
                    .paths
                    .iter()
                    .enumerate()
                    .map(|(i, path)| Signal {
                        name: format!("{name} · {}", i + 1),
                        x: path.iter().map(|p| p[0]).collect::<Vec<_>>().into(),
                        y: Values::Analog(path.iter().map(|p| p[1]).collect()),
                    })
                    .collect(),
            })
        }
        formula::Value::Logic(w) => {
            let scale = analysis::scale(&data.unit);
            let label = if name == body {
                w.label.clone().unwrap_or_else(|| name.into())
            } else {
                name.into()
            };
            let (mut x, ys, _) = w.finish();
            if scale != 1.0 {
                x.iter_mut().for_each(|t| *t /= scale);
            }
            vec![Signal {
                name: label,
                x: x.into(),
                y: Values::Logic(ys.into()),
            }]
        }
        formula::Value::Symbol(n) => return Err(format!("unknown signal {n}")),
        formula::Value::Missing => return Err("missing formula parameter".into()),
        formula::Value::Family(rows) => {
            let mut out = Vec::new();
            for (params, member) in rows {
                let label = format!(
                    "{name} [{}]",
                    params
                        .iter()
                        .map(|(k, v)| format!("{k}={v}"))
                        .collect::<Vec<_>>()
                        .join(", ")
                );
                match member {
                    formula::Value::Wave(w) => out.push(trace(label, w)),
                    formula::Value::ComplexWave(r, i) => {
                        out.push(trace(format!("{label} · Re"), r));
                        out.push(trace(format!("{label} · Im"), i));
                    }
                    _ => return Err("family members must be numeric waveforms".into()),
                }
            }
            out
        }
        formula::Value::ComplexWave(r, i) => vec![
            trace(format!("{name} · Re"), r),
            trace(format!("{name} · Im"), i),
        ],
        formula::Value::Real(v) => vec![scalar(name.into(), v)],
        formula::Value::Complex(r, i) => vec![
            scalar(format!("{name} · Re"), r),
            scalar(format!("{name} · Im"), i),
        ],
        formula::Value::Wave(w) | formula::Value::Annotated(w, _) => vec![trace(name.into(), w)],
    };
    Ok(io::Dataset {
        name: name.into(),
        unit: output_unit,
        signals,
    })
}

const COMMANDS: &[&str] = &[
    "sx_a2d",
    "sx_d2a",
    "sx_adc_ac_noise",
    "sx_dump_adc",
    "sx_analysis_type",
    "::waveformstudio::adc_chart",
    "sx_wf_fft",
    "sx_export_data",
    "sx_export_pwl",
    "sx_export_range",
    "sx_export_precision",
    "sx_export_offset",
    "sx_export_csv",
    "sx_export_delimiter",
    "sx_export_pwl_slew",
    "sx_export_pwl_level",
    "sx_export_bus_index_style",
    "sx_create_eye",
    "sx_measure_eye",
    "sx_query_eye",
    "sx_measure_stateye",
    "sx_current_wv",
    "sx_new_wv",
    "sx_first_wv",
    "sx_get_cmd_arg",
    "sx_open_sim_file_read",
    "sx_open_wdf",
    "sx_close_sim_file",
    "sx_close_wdf",
    "sx_close_all_wdf",
    "sx_current_sim_file",
    "sx_first_wdf",
    "sx_next_wdf",
    "sx_find_wdf",
    "sx_wdf_info",
    "sx_get_sweep_parameters",
    "sx_get_sweep_conditions",
    "sx_get_num_sweeps",
    "sx_get_sim_file_index",
    "sx_first_wave",
    "sx_next_wave",
    "sx_find_wave_in_file",
    "sx_find_wave_in_all_files",
    "sx_signal",
    "sx_get_wave_fullname",
    "sx_get_name",
    "sx_get_filename",
    "sx_get_wdf",
    "sx_wave_is_logic",
    "sx_wave_is_analog",
    "sx_number_of_bits",
    "sx_get_x_unit",
    "sx_wave_to_list",
    "sx_get_real_at_x",
    "sx_get_deriv_at_x",
    "sx_get_wave_alias",
    "sx_set_wave_alias",
    "sx_is_obj",
    "sx_meas_delay",
    "sx_meas_delay2",
    "sx_meas_duty",
    "sx_meas_fail_return_NULL",
    "sx_meas_freq",
    "sx_meas_gain_m",
    "sx_meas_lowpass",
    "sx_meas_highpass",
    "sx_meas_period",
    "sx_meas_phase_m",
    "sx_meas_risefall",
    "sx_meas_slewrate",
    "sx_meas_threshold",
    "sx_meas_width",
    "sx_meas_yield",
    "sx_meas_baseline",
    "sx_meas_topline",
    "sx_meas_crossing",
    "sx_reduce",
    "sx_wf_derivative",
    "sx_meas_min",
    "sx_meas_max",
    "sx_meas_peak2peak",
    "sx_meas_average",
    "sx_get_waveform_prop",
    "sx_get_waveform_prop_between",
    "sx_create_scan",
    "sx_scan_data_points",
    "sx_scan_first",
    "sx_scan_last",
    "sx_scan_next",
    "sx_scan_prev",
    "sx_scan_jump",
    "sx_fetch_x",
    "sx_x_value",
    "sx_fetch_real",
    "sx_y_value",
    "sx_fetch_vector",
    "sx_set_threshold",
    "sx_goto_x",
    "sx_free_scan",
    "sx_jump_to_x",
    "sx_release",
    "sx_create_signal",
    "sx_add_wave",
    "sx_append_real",
    "sx_append_vector",
    "sx_append_data",
    "sx_signal_attribute",
    "sx_set_signal_attribute",
    "sx_fetch_imag",
    "sx_wave_is_complex",
    "sx_get_imag_at_x",
    "sx_append_complex",
    "sx_equation",
    "sx_equation_precision",
    "sx_get_x_from_y",
    "sx_load_signal",
    "sx_get_unit",
    "sx_version",
];
const NULL: &str = "NULL";
type Answer = Result<String, String>;

fn number(raw: &str) -> Result<f64, String> {
    let s = raw.trim();
    if let Ok(v) = s.parse::<f64>() {
        return v
            .is_finite()
            .then_some(v)
            .ok_or_else(|| "expected finite coordinate".into());
    }
    for (suffix, scale) in [
        ("meg", 1e6),
        ("G", 1e9),
        ("M", 1e6),
        ("k", 1e3),
        ("m", 1e-3),
        ("u", 1e-6),
        ("n", 1e-9),
        ("p", 1e-12),
        ("f", 1e-15),
    ] {
        if let Some(raw) = s.strip_suffix(suffix) {
            if let Ok(n) = raw.parse::<f64>() {
                let v = n * scale;
                if v.is_finite() {
                    return Ok(v);
                }
            }
        }
    }
    Err(format!("invalid number: {raw}"))
}
/// Produce one Tcl list element, including names with braces, brackets, spaces, and backslashes.
fn element(value: &str) -> String {
    if value.is_empty() {
        return "{}".into();
    }
    let mut out = String::new();
    for c in value.chars() {
        match c {
            '\n' => out.push_str("\\n"),
            '\t' => out.push_str("\\t"),
            '\r' => out.push_str("\\r"),
            ' ' | '\\' | '{' | '}' | '[' | ']' | '$' | ';' | '"' => {
                out.push('\\');
                out.push(c);
            }
            _ => out.push(c),
        }
    }
    out
}
fn list<I, S>(items: I) -> String
where
    I: IntoIterator<Item = S>,
    S: AsRef<str>,
{
    items
        .into_iter()
        .map(|s| element(s.as_ref()))
        .collect::<Vec<_>>()
        .join(" ")
}
fn truth(v: bool) -> String {
    if v {
        "1".into()
    } else {
        "0".into()
    }
}
fn next_in<'a>(list: &'a [String], s: &str) -> &'a str {
    list.iter()
        .position(|v| v == s)
        .and_then(|i| list.get(i + 1))
        .map_or(NULL, String::as_str)
}
struct File {
    path: PathBuf,
    title: String,
    unit: String,
    waves: Vec<String>,
}
enum Samples {
    Loaded(Signal),
    Analog(Vec<f64>, Vec<f64>),
    Logic(Vec<f64>, Vec<String>),
}
struct Wave {
    file: String,
    name: String,
    unit: String,
    samples: Samples,
    width: usize,
    alias: String,
    imag: Option<Vec<f64>>,
    direct_complex: bool,
    yunit: Option<String>,
    attributes: formula::Attributes,
    cache: std::cell::OnceCell<analysis::Metrics>,
}
impl Wave {
    fn x(&self) -> &[f64] {
        match &self.samples {
            Samples::Loaded(s) => &s.x,
            Samples::Analog(x, _) | Samples::Logic(x, _) => x,
        }
    }
    fn analog(&self) -> Option<&[f64]> {
        match &self.samples {
            Samples::Loaded(s) => match &s.y {
                Values::Analog(a) => Some(a),
                _ => None,
            },
            Samples::Analog(_, y) => Some(y),
            _ => None,
        }
    }
    fn val(&self, i: usize) -> String {
        match &self.samples {
            Samples::Loaded(s) => match &s.y {
                Values::Analog(v) => v[i].to_string(),
                Values::Logic(l) => l[i].to_string(),
            },
            Samples::Analog(_, v) => v[i].to_string(),
            Samples::Logic(_, v) => v[i].clone(),
        }
    }
    fn at(&self, t: f64) -> Answer {
        if self.x().is_empty() {
            return Err("empty waveform".into());
        }
        if let Some(y) = self.analog() {
            if let Some(im) = &self.imag {
                if !self.direct_complex {
                    return Ok(analysis::interpolate(self.x(), y, t)
                        .ok_or("invalid x")?
                        .hypot(analysis::interpolate(self.x(), im, t).ok_or("invalid x")?)
                        .to_string());
                }
            }
            return Ok(analysis::interpolate(self.x(), y, t)
                .ok_or("invalid x")?
                .to_string());
        }
        Ok(self.val(self.x().partition_point(|x| *x <= t).saturating_sub(1)))
    }
    fn factor(&self) -> f64 {
        analysis::scale(&self.unit)
    }
    fn metrics(&self, bounds: Option<(f64, f64)>) -> Result<analysis::Metrics, String> {
        let x = self.x();
        let y = self.analog().ok_or("measurement needs an analog signal")?;
        if bounds.is_none() {
            if let Some(m) = self.cache.get() {
                return Ok(*m);
            }
        }
        let magnitude;
        let y = if let Some(im) = &self.imag {
            magnitude = y
                .iter()
                .zip(im)
                .map(|(r, i)| r.hypot(*i))
                .collect::<Vec<_>>();
            &magnitude
        } else {
            y
        };
        if let Some((a, b)) = bounds {
            return analysis::statistics(x, y, a / self.factor(), b / self.factor());
        }
        if let Some(m) = self.cache.get() {
            return Ok(*m);
        }
        let m = analysis::statistics(
            x,
            y,
            *x.first().ok_or("empty waveform")?,
            *x.last().unwrap(),
        )?;
        let _ = self.cache.set(m);
        Ok(m)
    }
    fn prop(&self, key: &str, bounds: Option<(f64, f64)>) -> Answer {
        let m = self.metrics(bounds)?;
        let v = match key {
            "min" => m.min,
            "max" => m.max,
            "peak2peak" | "pp" => m.max - m.min,
            "average" | "avg" => m.average,
            "rms" => m.rms,
            "integral" => m.integral * self.factor(),
            _ => return Err(format!("unknown measurement {key}")),
        };
        Ok(v.to_string())
    }
    fn pairs(&self, opts: &[&str], precision: usize) -> Answer {
        let mut mode = "y";
        let mut count = "all";
        if opts.len() % 2 != 0 {
            return Err("missing waveform list option value".into());
        }
        for o in opts.chunks_exact(2) {
            match o[0] {
                "-out" if matches!(o[1], "x" | "y" | "xy") => mode = o[1],
                "-count" => count = o[1],
                _ => return Err("expected -out x|y|xy or -count all|last|N".into()),
            }
        }
        let n = self.x().len();
        let indices = match count {
            "0" | "all" => 0..n,
            "last" => n.saturating_sub(1)..n,
            s => {
                let i = s.parse::<usize>().map_err(|_| "invalid sample count")?;
                i.saturating_sub(1).min(n)..i.min(n)
            }
        };
        let mut result = String::new();
        for i in indices {
            if !result.is_empty() {
                result.push(' ');
            }
            let x = self
                .attributes
                .point_ids
                .as_ref()
                .map_or_else(|| self.x()[i] * self.factor(), |ids| ids[i]);
            let value = || {
                if let Some(im) = &self.imag {
                    let re = formula::general(self.analog().unwrap()[i], 6);
                    let im = im[i];
                    return if im == 0.0 {
                        re
                    } else {
                        format!(
                            "{re}{}{}i",
                            if im < 0.0 { "-" } else { "+" },
                            formula::general(im.abs(), 6)
                        )
                    };
                }
                self.analog()
                    .map(|y| formula::general(y[i], if precision == 0 { 16 } else { precision }))
                    .unwrap_or_else(|| self.val(i))
            };
            match mode {
                "x" => result.push_str(&x.to_string()),
                "y" => result.push_str(&element(&value())),
                _ => result.push_str(&element(&format!("{x} {}", element(&value())))),
            }
        }
        Ok(result)
    }
}
struct State {
    designs: design::Designs,
    results: files::Results,
    started: std::time::Instant,
    measure_fail_null: bool,
    analysis_filter: Option<measure_cmds::Analysis>,
    adc_report: Option<measure_cmds::adc::Report>,
    graph: Option<graph::Graph>,
    arg: String,
    seq: usize,
    order: Vec<String>,
    files: BTreeMap<String, File>,
    waves: BTreeMap<String, Wave>,
    families: BTreeMap<String, Vec<(Vec<(String, f64)>, String)>>,
    current: Option<String>,
    user: Option<String>,
    precision: usize,
    export: export::Settings,
    preferences: preferences::Preferences,
    eyes: BTreeMap<String, eye::Eye>,
    equation_eyes: BTreeMap<String, std::rc::Rc<formula::catalog_eye::CatalogEye>>,
    scans: BTreeMap<String, scan::Scan>,
}
impl State {
    fn new(arg: &str) -> Self {
        Self {
            designs: Default::default(),
            results: Default::default(),
            started: std::time::Instant::now(),
            graph: None,
            arg: arg.into(),
            measure_fail_null: false,
            analysis_filter: None,
            adc_report: None,
            seq: 0,
            order: vec![],
            files: BTreeMap::new(),
            waves: BTreeMap::new(),
            families: BTreeMap::new(),
            current: None,
            user: None,
            precision: 6,
            export: Default::default(),
            preferences: Default::default(),
            eyes: BTreeMap::new(),
            equation_eyes: BTreeMap::new(),
            scans: BTreeMap::new(),
        }
    }
    fn handle(&mut self, kind: &str) -> String {
        self.seq += 1;
        format!("wvs_{kind}_{}", self.seq)
    }
    fn open(&mut self, path: &str) -> Answer {
        let path = self
            .results
            .locate(Path::new(path))
            .canonicalize()
            .map_err(|e| format!("{path}: {e}"))?;
        let mut found: Vec<_> = self
            .order
            .iter()
            .filter(|f| self.files[*f].path == path)
            .cloned()
            .collect();
        if found.is_empty() {
            let carrier = carrier_magnitude(&path);
            let mut plots = io::load(&path)?;
            if let Some(filter) = self.analysis_filter {
                filter.select(&mut plots);
            }
            for data in plots {
                let f = self.handle("file");
                let mut waves = vec![];
                for s in data.signals {
                    let w = self.handle("wave");
                    let width = match &s.y {
                        Values::Analog(_) => 0,
                        Values::Logic(l) => l.iter().map(str::len).max().unwrap_or(1),
                    };
                    self.waves.insert(
                        w.clone(),
                        Wave {
                            file: f.clone(),
                            name: if path
                                .extension()
                                .is_some_and(|x| x.eq_ignore_ascii_case("vcd"))
                            {
                                s.name.replace('.', "/")
                            } else {
                                s.name.clone()
                            },
                            unit: data.unit.clone(),
                            samples: Samples::Loaded(s),
                            width,
                            alias: String::new(),
                            imag: None,
                            direct_complex: false,
                            yunit: None,
                            attributes: formula::Attributes {
                                carrier,
                                point_ids: None,
                            },
                            cache: Default::default(),
                        },
                    );
                    waves.push(w);
                }
                self.files.insert(
                    f.clone(),
                    File {
                        path: path.clone(),
                        unit: data.unit,
                        title: data.name,
                        waves,
                    },
                );
                self.order.push(f.clone());
                found.push(f);
            }
        }
        if found.len() > 1
            && found
                .iter()
                .all(|id| !Self::sweep_params(&self.files[id]).is_empty())
        {
            self.current = found.first().cloned();
            return Ok(found.remove(0));
        }
        self.current = found.last().cloned();
        Ok(list(&found))
    }
    fn close(&mut self, f: &str) -> Answer {
        let file = self.files.remove(f).ok_or("invalid file handle")?;
        if let Some(graph) = &mut self.graph {
            graph.detach_waves(&file.waves);
        }
        for w in &file.waves {
            self.results.remove_wave(w);
            self.waves.remove(w);
        }
        self.families
            .retain(|_, rows| rows.iter().all(|(_, w)| self.waves.contains_key(w)));
        self.scans.retain(|_, s| self.waves.contains_key(&s.wave));
        self.order.retain(|s| s != f);
        if self.current.as_deref() == Some(f) {
            self.current = self.order.last().cloned();
        }
        if self.user.as_deref() == Some(f) {
            self.user = None;
        }
        Ok(String::new())
    }
    fn wave(&self, w: &str) -> Result<&Wave, String> {
        self.waves.get(w).ok_or_else(|| format!("unknown wave {w}"))
    }
    fn file(&self, f: &str) -> Result<&File, String> {
        self.files.get(f).ok_or_else(|| format!("unknown file {f}"))
    }
    fn find(&self, file: &File, name: &str) -> String {
        file.waves
            .iter()
            .find(|w| self.waves[*w].name == name)
            .cloned()
            .unwrap_or(NULL.into())
    }
    fn create(&mut self, name: &str, kind: &str, width: &str) -> Answer {
        let width = width.parse::<usize>().map_err(|_| "invalid signal width")?;
        if width == 0 || width > 1_048_576 {
            return Err("invalid signal width".into());
        }
        let (samples, width) = match kind {
            "real" | "analog" | "complex" => (Samples::Analog(vec![], vec![]), 0),
            "digital" | "logic" => (Samples::Logic(vec![], vec![]), width),
            _ => return Err("expected real, analog, digital or logic".into()),
        };
        let f = if let Some(f) = self.user.as_ref() {
            f.clone()
        } else {
            let id = self.handle("file");
            self.files.insert(
                id.clone(),
                File {
                    path: "USER".into(),
                    title: "USER".into(),
                    unit: "s".into(),
                    waves: vec![],
                },
            );
            self.order.push(id.clone());
            self.user = Some(id.clone());
            id
        };
        let w = self.handle("wave");
        self.waves.insert(
            w.clone(),
            Wave {
                file: f.clone(),
                name: format!("USER.{name}"),
                unit: "s".into(),
                samples,
                width,
                alias: String::new(),
                imag: (kind == "complex").then(Vec::new),
                direct_complex: kind == "complex",
                yunit: None,
                attributes: Default::default(),
                cache: Default::default(),
            },
        );
        self.files.get_mut(&f).unwrap().waves.push(w.clone());
        Ok(w)
    }
    fn append(&mut self, w: &str, x: &str, y: &str, op: &str) -> Answer {
        let wave = self.waves.get_mut(w).ok_or("unknown wave")?;
        let x = number(x)?;
        if wave.x().last().is_some_and(|t| *t > x) {
            return Err("sample coordinates must be nondecreasing".into());
        }
        match &mut wave.samples {
            Samples::Analog(xs, ys) if op != "sx_append_vector" => {
                let (y, im) = if wave.imag.is_some() && op == "sx_append_data" {
                    let fields = y.split_whitespace().collect::<Vec<_>>();
                    match &fields[..] {
                        [r, i] => (number(r)?, number(i)?),
                        [r] => (number(r)?, 0.0),
                        _ => return Err("expected a real/imaginary pair".into()),
                    }
                } else {
                    (number(y)?, 0.0)
                };
                if let Some(v) = &mut wave.imag {
                    v.push(im);
                }
                xs.push(x);
                ys.push(y);
            }
            Samples::Logic(xs, ys) if op != "sx_append_real" => {
                let y = y.to_ascii_lowercase();
                if y.len() != wave.width || !y.bytes().all(|c| b"01xz".contains(&c)) {
                    return Err("invalid logic vector".into());
                }
                xs.push(x);
                ys.push(y);
            }
            Samples::Loaded(_) => return Err("only generated signals can be appended".into()),
            _ => return Ok("0".into()),
        }
        wave.cache.take();
        Ok("1".into())
    }
    fn formula_value<'a>(&'a self, name: &str) -> Result<formula::Value<'a>, String> {
        self.expression_operand(name, false)
    }
    fn expression_operand<'a>(
        &'a self,
        name: &str,
        input_only: bool,
    ) -> Result<formula::Value<'a>, String> {
        if let Some(eye) = self.equation_eyes.get(name) {
            return Ok(formula::Value::Eye(eye.clone()));
        }
        if let Some(rows) = self.families.get(name) {
            let members = rows
                .iter()
                .map(|(parameters, id)| {
                    self.single_operand(id, false)
                        .map(|v| (parameters.clone(), v))
                })
                .collect::<Result<_, _>>()?;
            return Ok(formula::Value::Family(members));
        }
        if !name.contains('|') && !self.waves.contains_key(name) {
            if let Some(f) = self.current.as_ref() {
                let file = &self.files[f];
                if !Self::sweep_params(file).is_empty() {
                    let ids = self.sweep_members(f);
                    if ids.len() > 1 {
                        let mut rows = Vec::new();
                        for id in ids {
                            let file = &self.files[id];
                            let native = file.waves.iter().any(|w| {
                                (self.waves[w].name == name
                                    || self.waves[w].name.strip_suffix(" · Re") == Some(name))
                                    && matches!(self.waves[w].samples, Samples::Loaded(_))
                            });
                            if !native {
                                rows.clear();
                                break;
                            }
                            let idx = self.order.iter().position(|s| s == id).unwrap();
                            rows.push((
                                Self::sweep_params(file),
                                self.single_operand(&format!("{idx}|{name}"), input_only)?,
                            ));
                        }
                        if !rows.is_empty() {
                            return Ok(formula::Value::Family(rows));
                        }
                    }
                }
            }
        }
        self.single_operand(name, input_only)
    }
    fn sweep_params(f: &File) -> Vec<(String, f64)> {
        let Some((_, text)) = f.title.rsplit_once(" · ") else {
            return vec![];
        };
        text.split(',')
            .map(|field| {
                let (k, v) = field.trim().split_once('=')?;
                Some((k.to_owned(), v.parse().ok()?))
            })
            .collect::<Option<_>>()
            .unwrap_or_default()
    }
    fn sweep_members(&self, f: &str) -> Vec<&String> {
        let file = &self.files[f];
        if Self::sweep_params(file).is_empty() {
            return self.order.iter().filter(|id| id.as_str() == f).collect();
        }
        self.order
            .iter()
            .filter(|id| {
                self.files[*id].path == file.path
                    && !Self::sweep_params(&self.files[*id]).is_empty()
            })
            .collect()
    }
    fn single_operand<'a>(
        &'a self,
        name: &str,
        input_only: bool,
    ) -> Result<formula::Value<'a>, String> {
        let resolve = |f: &File, n: &str| {
            let n = n.strip_prefix("S-Par.").unwrap_or(n);
            let look = |key: &str| {
                f.waves.iter().rev().find_map(|id| {
                    let w = &self.waves[id];
                    ((!input_only || matches!(w.samples, Samples::Loaded(_)))
                        && (w.name == key
                            || w.width > 0 && w.name.replace('.', "/") == key.replace('.', "/")))
                    .then_some(w)
                })
            };
            if let Some(w) = look(n) {
                return Some(Ok((w, None)));
            }
            look(&format!("{n} · Re"))
                .zip(look(&format!("{n} · Im")))
                .map(|(r, i)| Ok((r, Some(i))))
        };
        let result: Option<Result<(&Wave, Option<&Wave>), String>> =
            if let Some((index, n)) = name.split_once('|') {
                index
                    .parse::<usize>()
                    .ok()
                    .and_then(|i| self.order.get(i))
                    .and_then(|f| resolve(&self.files[f], n))
            } else if let Some(w) = self.waves.get(name) {
                Some(Ok((w, None)))
            } else {
                self.current
                    .as_ref()
                    .and_then(|f| resolve(&self.files[f], name))
                    .or_else(|| {
                        self.order
                            .iter()
                            .rev()
                            .find_map(|f| resolve(&self.files[f], name))
                    })
            };
        let (w, split_imag) = result.ok_or_else(|| format!("unknown signal {name}"))??;
        if let Some(i) = split_imag {
            return Ok(formula::Value::ComplexWave(
                formula::Trace::from_wave(w)?,
                formula::Trace::from_wave(i)?,
            ));
        }
        if w.width > 0 {
            let words = match &w.samples {
                Samples::Loaded(s) => match &s.y {
                    Values::Logic(v) => formula::digital::Words::Packed(v),
                    _ => return Err("invalid digital wave".into()),
                },
                Samples::Logic(_, v) => formula::digital::Words::Text(v.as_slice().into()),
                _ => return Err("invalid digital wave".into()),
            };
            return Ok(formula::Value::Logic(
                formula::digital::Logic::from_samples(w.x(), words, &w.unit)?,
            ));
        }
        let real = formula::Trace::from_wave(w)?;
        if let Some(im) = &w.imag {
            let imag = formula::Trace {
                x: real.x.clone(),
                unit: real.unit,
                y: im.as_slice().into(),
            };
            Ok(formula::Value::ComplexWave(real, imag))
        } else if w.attributes.carrier.is_some() || w.attributes.point_ids.is_some() {
            Ok(formula::Value::Annotated(real, w.attributes.clone()))
        } else {
            Ok(formula::Value::Wave(real))
        }
    }
    fn equation(&mut self, expression: &str) -> Answer {
        let (name, body) = equation_name(expression);
        let expanded = self.results.expand_equation(body)?;
        let body = expanded.as_str();
        let val = formula::evaluate(
            body,
            |n, input_only| self.expression_operand(n, input_only),
            |op, args| {
                let file =
                    self.file(self.current.as_ref().ok_or("RF requires an open dataset")?)?;
                // Touchstone stores its network and noise sweeps on separate frequency axes.
                let split_network = file
                    .path
                    .extension()
                    .and_then(|s| s.to_str())
                    .is_some_and(|s| s.eq_ignore_ascii_case("s2p") || s.eq_ignore_ascii_case("ts"));
                let siblings = self
                    .order
                    .iter()
                    .map(|id| &self.files[id])
                    .filter(|f| std::ptr::eq(*f, file) || split_network && f.path == file.path);
                let title = siblings
                    .clone()
                    .find(|f| analysis::rf::references(&f.title).is_some())
                    .map_or(file.title.as_str(), |f| &f.title);
                let source = siblings.flat_map(|f| f.waves.iter()).filter_map(|id| {
                    match &self.waves[id].samples {
                        Samples::Loaded(s) => Some(s),
                        _ => None,
                    }
                });
                formula::rf_value(title, source, op, args)
            },
        )?;
        let mut attributes = formula::Attributes::default();
        let (unit, samples, im, width, label) = match val {
            formula::Value::Eye(eye) => {
                let id = self.handle("eye");
                self.equation_eyes.insert(id.clone(), eye.clone());
                if name != body {
                    self.equation_eyes.insert(name.into(), eye);
                }
                return Ok(id);
            }
            formula::Value::Annotated(w, attr) => {
                attributes = attr;
                (
                    w.unit.to_owned(),
                    Samples::Analog(w.x.into_owned(), w.y.into_owned()),
                    None,
                    0,
                    None,
                )
            }
            formula::Value::Family(rows) => {
                let mut owned = Vec::with_capacity(rows.len());
                for (parameters, value) in rows {
                    let (w, im) = match value {
                        formula::Value::Wave(w) => (w, None),
                        formula::Value::ComplexWave(w, i) => (w, Some(i.y.into_owned())),
                        _ => return Err("family members must be numeric waveforms".into()),
                    };
                    owned.push((
                        parameters,
                        w.unit.to_owned(),
                        Samples::Analog(w.x.into_owned(), w.y.into_owned()),
                        im,
                    ));
                }
                let mut members = Vec::with_capacity(owned.len());
                for (parameters, unit, samples, im) in owned {
                    let id = self.publish(name, unit, samples, 0, im)?;
                    members.push((parameters, id));
                }
                let id = self.handle("family");
                self.families.insert(id.clone(), members);
                return Ok(id);
            }
            formula::Value::Real(v) => {
                return Ok(formula::general(
                    v,
                    if self.precision == 0 {
                        16
                    } else {
                        self.precision + 1
                    },
                ))
            }
            formula::Value::Complex(re, im) => return Ok(format!("({re:.6e}, {im:.6e})")),
            formula::Value::Wave(w) => (
                w.unit.to_owned(),
                Samples::Analog(w.x.into_owned(), w.y.into_owned()),
                None,
                0,
                None,
            ),
            formula::Value::ComplexWave(w, q) => (
                w.unit.to_owned(),
                Samples::Analog(w.x.into_owned(), w.y.into_owned()),
                Some(q.y.into_owned()),
                0,
                None,
            ),
            formula::Value::Logic(w) => {
                let unit = w.unit.to_owned();
                let label = w.label.clone();
                let (x, y, bits) = w.finish();
                (unit, Samples::Logic(x, y), None, bits, label)
            }
            formula::Value::Symbol(n) => return Err(format!("unknown signal {n}")),
            formula::Value::Missing => return Err("missing formula parameter".into()),
        };
        let name = if name == body {
            label.as_deref().unwrap_or(name)
        } else {
            name
        };
        let id = self.publish(name, unit, samples, width, im)?;
        self.waves.get_mut(&id).unwrap().attributes = attributes;
        Ok(id)
    }
    fn publish(
        &mut self,
        name: &str,
        unit: String,
        samples: Samples,
        width: usize,
        im: Option<Vec<f64>>,
    ) -> Answer {
        if let Some(f) = self.current.clone() {
            let id = self.handle("wave");
            self.waves.insert(
                id.clone(),
                Wave {
                    file: f.clone(),
                    name: name.into(),
                    unit,
                    samples,
                    width,
                    alias: String::new(),
                    imag: im,
                    direct_complex: false,
                    yunit: None,
                    attributes: Default::default(),
                    cache: Default::default(),
                },
            );
            self.files.get_mut(&f).unwrap().waves.push(id.clone());
            Ok(id)
        } else {
            let id = self.create(name, "real", "1")?;
            let wave = self.waves.get_mut(&id).unwrap();
            wave.name = name.into();
            wave.unit = unit;
            wave.samples = samples;
            wave.imag = im;
            wave.width = width;
            Ok(id)
        }
    }
    fn resolve_waves(&self, names: &str) -> Result<Vec<String>, String> {
        if let Some(rows) = self.families.get(names) {
            return Ok(rows.iter().map(|(_, id)| id.clone()).collect());
        }
        if self.waves.contains_key(names) {
            return Ok(vec![names.into()]);
        }
        let handle_list = names
            .split_whitespace()
            .map(str::to_owned)
            .collect::<Vec<_>>();
        if !handle_list.is_empty() && handle_list.iter().all(|w| self.waves.contains_key(w)) {
            return Ok(handle_list);
        }
        if let Some(file) = self.current.as_ref() {
            let mut found = Vec::new();
            for id in &self.files[file].waves {
                let name = &self.waves[id].name;
                if name == names
                    || name.replace('/', ".") == names.replace('/', ".")
                    || tcl::glob(names, name)
                {
                    found.push(id.clone());
                }
            }
            if !found.is_empty() {
                return Ok(found);
            }
        }
        Err(format!("no matching waveform {names}"))
    }
    fn dispatch(&mut self, args: &[&str]) -> Answer {
        if let Some(result) = design::dispatch(self, args) {
            return result;
        }
        if let Some(result) = self.result_command(args) {
            return result;
        }
        if args.first().is_some_and(|cmd| {
            cmd.starts_with("sx_meas_") || matches!(*cmd, "sx_reduce" | "sx_wf_derivative")
        }) {
            return self.measure_command(args);
        }

        if let Some(answer) = self.preferences.command(args) {
            return answer;
        }
        if let Some(mut graph) = self.graph.take() {
            let result = graph.dispatch(self, args);
            self.graph = Some(graph);
            if let Some(result) = result {
                return result;
            }
        }
        match args {
            ["sx_get_cmd_arg"] => Ok(self.arg.clone()),
            ["sx_equation" | "::waveformstudio::equation", expr] => self.equation(expr),
            [op @ ("sx_a2d" | "sx_d2a"), w, args @ ..] => self.convert_command(op, w, args),
            ["sx_adc_ac_noise", w, args @ ..] => self.adc_noise(w, args),
            ["sx_analysis_type", kind] => {
                self.analysis_filter = Some(measure_cmds::Analysis::parse(kind)?);
                Ok(String::new())
            }
            ["sx_dump_adc" | "::waveformstudio::adc::save", path, kind] => {
                let path = Path::new(path);
                self.guard_destination(path)?;
                self.adc_report
                    .as_ref()
                    .ok_or("run sx_adc_ac_noise before exporting the ADC report")?
                    .dump(path, kind)?;
                Ok(String::new())
            }
            ["::waveformstudio::adc_chart", mode, index] => {
                self.adc_report
                    .as_mut()
                    .ok_or("no ADC report")?
                    .select(mode, index)?;
                Ok(String::new())
            }
            ["sx_wf_fft", w, n, window, a, b] => {
                let key = self.resolve_waves(w)?.remove(0);
                let n = n.parse::<usize>().map_err(|_| "expected FFT length")?;
                let window = window.to_ascii_lowercase();
                let window = match window.as_str() {
                    "kaiser-bessel" => "kaiserbessel",
                    "blackman-harris" => "blkharris",
                    other => other,
                };
                if !window.chars().all(|c| c.is_ascii_alphabetic()) {
                    return Err("invalid FFT window".into());
                }
                self.equation(&format!(
                    "dft({key},{},{},{n},{window})",
                    number(a)?,
                    number(b)?
                ))
            }
            ["sx_equation_precision"] => Ok(self.precision.to_string()),
            ["sx_equation_precision", n] => {
                let p = n
                    .parse::<usize>()
                    .ok()
                    .filter(|n| *n <= 16)
                    .ok_or("precision must be 0 through 16")?;
                self.precision = p;
                Ok(String::new())
            }
            ["sx_open_sim_file_read" | "sx_open_wdf", p] => self.open(p),
            ["sx_close_sim_file" | "sx_close_wdf", f] => self.close(f),
            ["sx_close_all_wdf"] => {
                for f in self.order.clone() {
                    self.close(&f)?;
                }
                Ok(String::new())
            }
            ["sx_measure_stateye", w, opts @ ..] => self.measure_statistical_eye(w, opts),
            ["sx_current_sim_file"] => Ok(self.current.clone().unwrap_or_else(|| NULL.into())),
            ["sx_current_sim_file", f] => {
                self.file(f)?;
                self.current = Some((*f).into());
                Ok((*f).into())
            }
            ["sx_first_wdf"] => Ok(self.order.first().cloned().unwrap_or_else(|| NULL.into())),
            ["sx_next_wdf", f] => Ok(next_in(&self.order, f).into()),
            ["sx_find_wdf", name] => Ok(self
                .order
                .iter()
                .find(|f| {
                    let p = &self.files[*f].path;
                    p == Path::new(name) || p.file_name().and_then(|s| s.to_str()) == Some(name)
                })
                .cloned()
                .unwrap_or_else(|| NULL.into())),
            ["sx_wdf_info", "opened"] => Ok(list(&self.order)),
            ["sx_wdf_info", f, opt] => {
                let file = self.file(f)?;
                match *opt {
                    "-path" => Ok(file.path.to_string_lossy().into_owned()),
                    "-title" => Ok(file.title.clone()),
                    "-waveforms" => Ok(list(file.waves.iter().map(|w| &self.waves[w].name))),
                    _ => Err("expected -path, -title, or -waveforms".into()),
                }
            }
            ["sx_get_sim_file_index", f] => Ok(self
                .order
                .iter()
                .position(|s| s == f)
                .ok_or("unknown file")?
                .to_string()),
            ["sx_get_num_sweeps", f] => {
                self.file(f)?;
                Ok(self.sweep_members(f).len().to_string())
            }
            ["sx_get_sweep_parameters", f] => Ok(list(
                Self::sweep_params(self.file(f)?).into_iter().map(|p| p.0),
            )),
            ["sx_get_sweep_conditions", f] => {
                self.file(f)?;
                Ok(list(self.sweep_members(f).iter().map(|id| {
                    list(
                        Self::sweep_params(&self.files[*id])
                            .into_iter()
                            .map(|p| p.1.to_string()),
                    )
                })))
            }
            ["sx_first_wave", f] => Ok(self
                .files
                .get(*f)
                .and_then(|f| f.waves.first())
                .cloned()
                .unwrap_or_else(|| NULL.into())),
            ["sx_next_wave", w] => Ok(self
                .waves
                .get(*w)
                .map(|wave| next_in(&self.files[&wave.file].waves, w))
                .unwrap_or(NULL)
                .into()),
            ["sx_find_wave_in_file", f, name] => Ok(self.find(self.file(f)?, name)),
            ["sx_find_wave_in_all_files", name] => {
                let found = list(
                    self.order
                        .iter()
                        .flat_map(|f| &self.files[f].waves)
                        .filter(|w| self.waves[*w].name == *name),
                );
                Ok(if found.is_empty() { NULL.into() } else { found })
            }
            ["sx_signal", pattern] => Ok(self
                .current
                .as_ref()
                .map(|f| {
                    list(self.files[f].waves.iter().filter(|w| {
                        self.waves[*w].name == *pattern || tcl::glob(pattern, &self.waves[*w].name)
                    }))
                })
                .unwrap_or_default()),
            ["sx_get_wave_fullname" | "sx_get_name", w] => Ok(self.wave(w)?.name.clone()),
            ["sx_get_filename", w] => Ok(self
                .file(&self.wave(w)?.file)?
                .path
                .to_string_lossy()
                .into_owned()),
            ["sx_get_wdf", w] => Ok(self.wave(w)?.file.clone()),
            ["sx_wave_is_logic", w] => Ok(truth(self.waves.get(*w).is_some_and(|s| s.width > 0))),
            ["sx_wave_is_analog", w] => Ok(truth(self.waves.get(*w).is_some_and(|s| s.width == 0))),
            ["sx_number_of_bits", w] => Ok(self.wave(w)?.width.to_string()),
            ["sx_get_x_unit", w] => {
                let unit = &self.file(&self.wave(w)?.file)?.unit;
                Ok(match unit.as_str() {
                    "s" | "ms" | "us" | "µs" | "ns" | "ps" | "fs" | "as" => "s".into(),
                    _ => unit.clone(),
                })
            }
            ["sx_wave_to_list", w, opts @ ..] => {
                if let Some(rows) = self.families.get(*w) {
                    let curves = rows
                        .iter()
                        .map(|(_, h)| self.wave(h)?.pairs(opts, self.precision))
                        .collect::<Result<Vec<_>, _>>()?;
                    Ok(list(curves))
                } else {
                    self.wave(w)?.pairs(opts, self.precision)
                }
            }
            ["sx_get_real_at_x", w, x] => {
                let wave = self.wave(w)?;
                wave.at(number(x)? / wave.factor())
            }
            ["sx_get_deriv_at_x", w, x] => {
                let wave = self.wave(w)?;
                let scale = wave.factor();
                Ok((analysis::slope(
                    wave.x(),
                    wave.analog().ok_or("needs analog signal")?,
                    number(x)? / scale,
                )
                .ok_or("empty waveform")?
                    / scale)
                    .to_string())
            }
            ["sx_get_wave_alias", w] => Ok(self.wave(w)?.alias.clone()),
            ["sx_set_wave_alias", w, text] => {
                self.waves.get_mut(*w).ok_or("unknown wave")?.alias = (*text).into();
                Ok(String::new())
            }
            ["sx_get_unit", w] => {
                let name = self.wave(w)?.name.to_lowercase();
                Ok(if name.starts_with("v(") {
                    "V"
                } else if name.starts_with("i(") {
                    "A"
                } else {
                    ""
                }
                .into())
            }
            ["sx_is_obj", id] => Ok(truth(
                *id == NULL
                    || self.designs.is_object(id)
                    || self.results.writing(id)
                    || self.files.contains_key(*id)
                    || self.waves.contains_key(*id)
                    || self.families.contains_key(*id)
                    || self.scans.contains_key(*id)
                    || self.eyes.contains_key(*id),
            )),
            ["sx_get_waveform_prop", w, key] => self.wave(w)?.prop(key, None),
            ["sx_get_waveform_prop_between", w, key, x, y] => {
                self.wave(w)?.prop(key, Some((number(x)?, number(y)?)))
            }
            ["sx_create_signal" | "sx_add_wave", name, kind] => self.create(name, kind, "1"),
            ["sx_create_signal" | "sx_add_wave", name, kind, width] => {
                self.create(name, kind, width)
            }
            [op @ ("sx_append_real" | "sx_append_vector" | "sx_append_data"), w, x, y] => {
                self.append(w, x, y, op)
            }
            [op, ..] if op.starts_with("sx_export_") => self.export_command(args),
            ["sx_current_wv" | "sx_first_wv" | "sx_new_wv"] => Ok(NULL.into()),
            [op, ..] if matches!(*op, "sx_create_eye" | "sx_measure_eye" | "sx_query_eye") => {
                self.eye_command(args)
            }
            ["sx_wave_is_complex", w] => Ok(truth(self.wave(w)?.imag.is_some())),
            ["sx_get_imag_at_x", w, x] => {
                let wave = self.wave(w)?;
                Ok(wave
                    .imag
                    .as_ref()
                    .and_then(|im| {
                        analysis::interpolate(wave.x(), im, number(x).ok()? / wave.factor())
                    })
                    .unwrap_or(0.0)
                    .to_string())
            }
            ["sx_append_complex", w, x, re, im] => {
                if self.wave(w)?.imag.is_none() {
                    return Ok("0".into());
                }
                self.append(w, x, &format!("{re} {im}"), "sx_append_data")
            }
            ["sx_signal_attribute", w, opt] => {
                let wave = self.wave(w)?;
                match *opt {
                    "-name" => Ok(wave.name.clone()),
                    "-yunit" => Ok(wave.yunit.clone().unwrap_or_default()),
                    "-xunit" => Ok(wave.unit.clone()),
                    _ => Err("unsupported signal attribute".into()),
                }
            }
            ["sx_set_signal_attribute", w, "-yunit", unit] => {
                self.waves.get_mut(*w).ok_or("unknown wave")?.yunit = Some((*unit).into());
                Ok(String::new())
            }
            ["sx_load_signal", w] => {
                self.resolve_waves(w)?;
                Ok("1".into())
            }
            ["sx_version"] => Ok(format!(
                "Waveform Studio Rust {}",
                env!("CARGO_PKG_VERSION")
            )),
            _ => self.scan_command(args),
        }
    }
}
