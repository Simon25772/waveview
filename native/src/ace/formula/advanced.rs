use super::{timing, Calc, Trace, Value};
use timing::{num, text};
mod edges;
pub(super) mod harmonic;
mod regression;
mod step;

pub(super) fn supports(op: &str) -> bool {
    matches!(
        op,
        "delay"
            | "settling_t"
            | "overshoot"
            | "dcgain"
            | "dcswing"
            | "dcgamos"
            | "signalcompare"
            | "pareto_r"
            | "pareto_s"
            | "pareto_r2"
            | "setup_times"
            | "setup_times2"
            | "hold_times"
            | "hold_times2"
            | "delayvst"
            | "slewratevst"
            | "jvst_ideal"
            | "jvst_refsig"
            | "jvst_freq"
            | "jvst_llse"
    )
}
pub(super) fn call<'a>(op: &str, first: Value<'a>, args: Vec<Value<'a>>) -> Calc<'a> {
    let Value::Wave(w) = first else {
        return Err(format!("{op} needs a real waveform"));
    };
    if w.y.iter().any(|y| !y.is_finite()) {
        return Err("wave contains nonfinite samples".into());
    }
    match op {
        "delay" | "settling_t" | "overshoot" => step::apply(op, &w, &args),
        "dcgain" | "dcswing" | "dcgamos" | "signalcompare" | "pareto_r" | "pareto_s"
        | "pareto_r2" => regression::apply(op, w, args),
        _ => edges::apply(op, &w, &args),
    }
}
#[derive(Copy, Clone)]
struct Edge {
    t: f64,
    dir: i8,
    lo: f64,
    hi: f64,
}
fn hits(w: &Trace, rise: f64, fall: f64, raw: bool) -> Vec<Edge> {
    let mut out: Vec<Edge> = vec![];
    for (i, p) in w.y.windows(2).enumerate() {
        let (a, b) = (p[0], p[1]);
        if a == b {
            continue;
        }
        let dir = if b > a { 1 } else { -1 };
        let v = if dir == 1 { rise } else { fall };
        if v < a.min(b) || v > a.max(b) {
            continue;
        }
        let (lo, hi) = (w.x[i], w.x[i + 1]);
        let t = if a == v {
            lo
        } else if b == v {
            hi
        } else {
            lo + (hi - lo) * (v - a) / (b - a)
        };
        if raw || out.last().is_none_or(|e| e.t != t) {
            out.push(Edge { t, dir, lo, hi });
        }
    }
    out
}
fn choice<'a>(
    args: &'a [Value],
    i: usize,
    default: &'a str,
    choices: &[&str],
) -> Result<&'a str, String> {
    let s = text(args, i, default)?;
    if choices.contains(&s) {
        Ok(s)
    } else {
        Err(format!("invalid choice {s}"))
    }
}
fn direction(s: &str) -> Result<i8, String> {
    match s {
        "rise" => Ok(1),
        "fall" => Ok(-1),
        "both" | "either" => Ok(0),
        _ => Err(format!("unknown edge direction {s}")),
    }
}
fn selected(events: &[Edge], d: i8) -> impl Iterator<Item = Edge> + '_ {
    events.iter().copied().filter(move |e| d == 0 || d == e.dir)
}
fn bool_flag(args: &[Value], i: usize, default: bool) -> Result<bool, String> {
    match args.get(i) {
        None | Some(Value::Missing) => Ok(default),
        Some(Value::Symbol(s)) if s == "true" => Ok(true),
        Some(Value::Symbol(s)) if s == "false" => Ok(false),
        Some(Value::Real(f)) if *f == 0. || *f == 1. => Ok(*f == 1.),
        _ => Err("expected a Boolean value".into()),
    }
}
fn count(args: &[Value], lo: usize, hi: usize) -> Result<(), String> {
    if (lo..=hi).contains(&args.len()) {
        Ok(())
    } else {
        Err(format!("expected {lo} to {hi} options"))
    }
}
fn span(w: &Trace) -> (f64, f64) {
    w.y.iter()
        .fold((f64::INFINITY, f64::NEG_INFINITY), |(a, b), &y| {
            (a.min(y), b.max(y))
        })
}
fn threshold(w: &Trace, value: f64, pct: bool) -> f64 {
    if pct {
        let (a, b) = span(w);
        a + (b - a) * value * 0.01
    } else {
        value
    }
}
fn peer<'b, 'a>(w: &Trace, args: &'b [Value<'a>], i: usize) -> Result<&'b Trace<'a>, String> {
    let Some(Value::Wave(r)) = args.get(i) else {
        return Err("reference waveform required".into());
    };
    if w.unit != r.unit || r.y.iter().any(|v| !v.is_finite()) {
        return Err("incompatible reference waveform".into());
    }
    Ok(r)
}
fn series<'a>(mut points: Vec<(f64, f64)>, unit: &'a str, index: Option<usize>) -> Calc<'a> {
    if points.is_empty() {
        return Err("no matching events".into());
    }
    let unit = if let Some(base) = index {
        for (i, p) in points.iter_mut().enumerate() {
            p.0 = (i + base) as f64;
        }
        "index"
    } else {
        unit
    };
    let (x, y) = points.into_iter().unzip::<_, _, Vec<_>, Vec<_>>();
    Ok(Value::Wave(Trace {
        x: x.into(),
        y: y.into(),
        unit,
    }))
}
fn median(mut x: Vec<f64>) -> Result<f64, String> {
    if x.is_empty() {
        return Err("clock has insufficient edges".into());
    }
    x.sort_by(f64::total_cmp);
    let mid = x.len() / 2;
    Ok(if x.len() % 2 == 0 {
        (x[mid - 1] + x[mid]) / 2.
    } else {
        x[mid]
    })
}
