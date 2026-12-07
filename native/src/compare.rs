//! Comparison and assertion report compatible with the waveform rule-file command.
mod pair;
mod rules;
mod unary;
use crate::{
    analysis,
    io::{self, Dataset, Signal, Values},
    session,
};
use rules::{Job, Options};
use std::{
    borrow::Cow,
    collections::HashMap,
    io::{BufWriter, Write},
    path::{Path, PathBuf},
    sync::Arc,
};

type Res<T> = Result<T, String>;
const HEADER: [&str; 11] = [
    "规则",
    "参考",
    "目标",
    "信号",
    "判定",
    "有效点数",
    "超差点数",
    "最大绝对差",
    "首个超差坐标",
    "横轴单位",
    "说明",
];
#[derive(Default)]
struct Row {
    name: String,
    status: &'static str,
    points: u64,
    violations: u64,
    worst: Option<f64>,
    first: Option<f64>,
    unit: String,
    detail: String,
}
impl Row {
    fn new(name: &str, unit: &str) -> Self {
        Self {
            name: name.into(),
            unit: unit.into(),
            status: "PASS",
            ..Self::default()
        }
    }
    fn error(name: &str, msg: impl Into<String>) -> Self {
        Self {
            name: name.into(),
            status: "ERROR",
            detail: msg.into(),
            ..Self::default()
        }
    }
}
fn scalar(s: &str) -> Res<f64> {
    let raw = s.trim();
    let mut end = raw.len();
    for suf in ["Hz", "s", "S", "v", "V", "a", "A"] {
        if raw.ends_with(suf) {
            end -= suf.len();
            break;
        }
    }
    let mut body = &raw[..end];
    let mut factor = 1.;
    for (suffix, k) in [
        ("meg", 1e6),
        ("f", 1e-15),
        ("p", 1e-12),
        ("n", 1e-9),
        ("u", 1e-6),
        ("m", 1e-3),
        ("k", 1e3),
        ("M", 1e6),
        ("G", 1e9),
    ] {
        if let Some(v) = body.strip_suffix(suffix) {
            body = v;
            factor = k;
            break;
        }
    }
    body.parse::<f64>()
        .ok()
        .map(|n| n * factor)
        .filter(|v| v.is_finite())
        .ok_or_else(|| format!("invalid finite value {s}"))
}
fn optional(o: &Options, k: &str, default: f64) -> Res<f64> {
    o.get(k).map_or(Ok(default), scalar)
}
fn time_unit(unit: &str) -> bool {
    analysis::compatible_units(unit, "s").is_some()
}
fn factor(d: &Dataset) -> f64 {
    if time_unit(&d.unit) {
        analysis::scale(&d.unit)
    } else {
        1.
    }
}
fn unit(d: &Dataset) -> &str {
    if time_unit(&d.unit) {
        "s"
    } else {
        &d.unit
    }
}
fn interval(d: &Dataset) -> [f64; 2] {
    let a = d
        .signals
        .iter()
        .filter_map(|s| s.x.first().copied())
        .reduce(f64::min)
        .unwrap_or(0.);
    let b = d
        .signals
        .iter()
        .filter_map(|s| s.x.last().copied())
        .reduce(f64::max)
        .unwrap_or(a);
    [a * factor(d), b * factor(d)]
}
fn bounds(o: &Options, base: [f64; 2], clock: bool) -> Res<[f64; 2]> {
    let mut v = if let [a, b] = o.vals("time_range") {
        [scalar(a)?, scalar(b)?]
    } else {
        base
    };
    if !clock {
        v = [optional(o, "start", v[0])?, optional(o, "stop", v[1])?];
    }
    if v[0] > v[1] {
        return Err("invalid comparison time range".into());
    }
    Ok(v)
}
fn close(a: f64, b: f64) -> bool {
    (a - b).abs() <= 2e-15 * a.abs().max(b.abs())
}
fn analog(s: &Signal, t: f64) -> Option<f64> {
    let y = if let Values::Analog(v) = &s.y {
        v
    } else {
        return None;
    };
    let a = *s.x.first()?;
    let b = *s.x.last()?;
    if t < a && !close(a, t) || t > b && !close(b, t) {
        return None;
    }
    analysis::interpolate(&s.x, y, t.clamp(a, b)).filter(|v| v.is_finite())
}
fn held(s: &Signal, t: f64) -> Option<&str> {
    let Values::Logic(v) = &s.y else { return None };
    let i = s.x.partition_point(|x| *x <= t).checked_sub(1)?;
    v.get(i)
}
fn bus(s: &Signal) -> bool {
    matches!(&s.y,Values::Logic(v) if v.iter().any(|word|word.len()>1))
}
fn names(s: &Signal) -> [Cow<'_, str>; 2] {
    [
        Cow::Borrowed(&s.name),
        if matches!(s.y, Values::Logic(_)) {
            Cow::Owned(s.name.replace('.', "/"))
        } else {
            Cow::Borrowed(&s.name)
        },
    ]
}
fn signal<'a>(d: &'a Dataset, name: &str) -> Option<&'a Signal> {
    d.signals
        .iter()
        .find(|s| names(s).iter().any(|v| v == name))
}
struct Selection(Vec<(String, glob::Pattern)>);
impl Selection {
    fn new(o: &Options) -> Res<Self> {
        let mut v = o.vals("signal").to_vec();
        if v.is_empty() {
            v.push("*".into())
        }
        let patterns = v
            .into_iter()
            .map(|s| {
                let p = glob::Pattern::new(&s)
                    .or_else(|_| glob::Pattern::new(&glob::Pattern::escape(&s)))
                    .map_err(|e| e.to_string())?;
                Ok((s, p))
            })
            .collect::<Res<_>>()?;
        Ok(Self(patterns))
    }
    fn has(&self, s: &Signal) -> bool {
        names(s).iter().any(|n| {
            self.0
                .iter()
                .any(|(text, p)| n.as_ref() == text || p.matches(n))
        })
    }
    fn label(&self) -> String {
        self.0
            .iter()
            .map(|(k, _)| k.as_str())
            .collect::<Vec<_>>()
            .join(", ")
    }
}
fn py_num(v: f64) -> String {
    let t = format!("{v:?}");
    if let Some((m, e)) = t.split_once('e') {
        format!("{m}e{:+03}", e.parse::<i32>().unwrap())
    } else {
        t
    }
}
fn csv_record(out: &mut dyn Write, values: &[&str]) -> std::io::Result<()> {
    for (i, v) in values.iter().enumerate() {
        if i != 0 {
            out.write_all(b",")?
        }
        if v.contains([',', '"', '\n', '\r']) {
            write!(out, "\"{}\"", v.replace('"', "\"\""))?
        } else {
            out.write_all(v.as_bytes())?
        }
    }
    out.write_all(b"\r\n")
}
struct Report {
    rows: Vec<(String, String, String, Row)>,
    ok: bool,
}
impl Report {
    fn write(&self, out: &mut dyn Write) -> std::io::Result<()> {
        csv_record(out, &HEADER)?;
        for (job, a, b, r) in &self.rows {
            csv_record(
                out,
                &[
                    job,
                    a,
                    b,
                    &r.name,
                    r.status,
                    &r.points.to_string(),
                    &r.violations.to_string(),
                    &r.worst.map(py_num).unwrap_or_default(),
                    &r.first.map(py_num).unwrap_or_default(),
                    &r.unit,
                    &r.detail,
                ],
            )?
        }
        Ok(())
    }
}
fn source(cache: &mut HashMap<PathBuf, Arc<Dataset>>, dir: &Path, name: &str) -> Res<Arc<Dataset>> {
    let raw = Path::new(name);
    let p = if raw.is_absolute() || raw.exists() {
        raw.to_owned()
    } else {
        dir.join(raw)
    };
    let p = p
        .canonicalize()
        .map_err(|e| format!("{}: {e}", p.display()))?;
    if let Some(d) = cache.get(&p) {
        return Ok(d.clone());
    }
    let mut sets = io::load(&p)?;
    if sets.len() != 1 {
        return Err(format!(
            "{} contains {} datasets; select a single dataset for comparison",
            p.display(),
            sets.len()
        ));
    }
    let d = Arc::new(sets.pop().unwrap());
    cache.insert(p, d.clone());
    Ok(d)
}
pub fn run(rule: &Path, output: Option<&Path>, fail_on_diff: bool) -> Res<i32> {
    let rule = rule
        .canonicalize()
        .map_err(|e| format!("{}: {e}", rule.display()))?;
    let rules = rules::parse(&rule)?;
    let dir = rule.parent().ok_or("invalid comparison rule path")?;
    let mut cache = HashMap::new();
    let mut report = Report {
        rows: vec![],
        ok: true,
    };
    for Job { name, options } in rules.jobs {
        let master = options.get("master");
        let unary = [
            "upper_bound",
            "lower_bound",
            "bound_sig1",
            "bound_sig2",
            "monotonicity_check",
            "pattern_check",
        ]
        .iter()
        .any(|k| options.has(k));
        if (!unary && master.is_none()) || options.vals("target").is_empty() {
            return Err("comparison rule requires its waveform files".into());
        }
        let a = master.map(|p| source(&mut cache, dir, p)).transpose()?;
        for target in options.vals("target") {
            let b = source(&mut cache, dir, target)?;
            let selection = Selection::new(&options)?;
            let rows = if unary {
                unary::check(&b, a.as_deref(), &options, &selection)?
            } else {
                pair::check(a.as_ref().unwrap(), &b, &options, &selection)?
            };
            for r in rows {
                if r.status != "PASS" {
                    report.ok = false
                } else if options.has("report_vio_sig_only") {
                    continue;
                }
                report
                    .rows
                    .push((name.clone(), master.unwrap_or("").into(), target.clone(), r));
            }
        }
    }
    if let Some(p) = output {
        session::check_destination(
            p,
            rules
                .inputs
                .iter()
                .chain(cache.keys())
                .map(PathBuf::as_path),
        )?;
        session::atomic_write(p, |w| report.write(w))?
    } else {
        let stdout = std::io::stdout();
        let mut out = BufWriter::new(stdout.lock());
        report
            .write(&mut out)
            .and_then(|_| out.flush())
            .map_err(|e| e.to_string())?
    }
    Ok(if !report.ok && fail_on_diff { 2 } else { 0 })
}
