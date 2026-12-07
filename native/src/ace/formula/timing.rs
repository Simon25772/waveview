use super::{binary, Calc, Trace, Value};
use crate::analysis;
use std::f64::consts::TAU;
pub(super) fn supports(op: &str) -> bool {
    matches!(
        op,
        "histo"
            | "bw"
            | "bw3db"
            | "gain1_f"
            | "gbp"
            | "dutycycle"
            | "duty_vs_t"
            | "avgfreq"
            | "fvst"
            | "risetime"
            | "falltime"
            | "risevst"
            | "fallvst"
            | "slewrate"
            | "gdelay"
            | "crossings"
            | "risetrig"
            | "falltrig"
    )
}
fn real<'a>(w: Value<'a>) -> Result<Trace<'a>, String> {
    match w {
        Value::Wave(t) => Ok(t),
        Value::ComplexWave(mut r, i) => {
            for (p, q) in r.y.to_mut().iter_mut().zip(i.y.iter()) {
                *p = p.hypot(*q);
            }
            Ok(r)
        }
        _ => Err("measurement needs a waveform".into()),
    }
}
pub(super) fn num(args: &[Value], i: usize, default: Option<f64>) -> Result<f64, String> {
    match args.get(i) {
        None | Some(Value::Missing) => {
            default.ok_or_else(|| format!("missing parameter {}", i + 1))
        }
        Some(Value::Real(v)) if v.is_finite() => Ok(*v),
        _ => Err("expected a numeric parameter".into()),
    }
}
pub(super) fn text<'a>(args: &'a [Value], i: usize, default: &'a str) -> Result<&'a str, String> {
    match args.get(i) {
        None | Some(Value::Missing) => Ok(default),
        Some(Value::Symbol(s)) => Ok(s),
        _ => Err("expected a choice name".into()),
    }
}
fn which(n: f64) -> Result<usize, String> {
    if n >= 1.0 && n.fract() == 0.0 {
        Ok(n as usize - 1)
    } else {
        Err("occurrence must be a positive integer".into())
    }
}
pub(super) fn events(w: &Trace, level: f64) -> Vec<(f64, i8)> {
    let mut out = vec![];
    if w.y[0] == level {
        out.push((w.x[0], 0));
    }
    for (t, y) in w.x.windows(2).zip(w.y.windows(2)) {
        let (a, b) = (y[0], y[1]);
        if a == b || level < a.min(b) || level > a.max(b) {
            continue;
        }
        let x = if level == a {
            t[0]
        } else if level == b {
            t[1]
        } else {
            t[0] + (t[1] - t[0]) * (level - a) / (b - a)
        };
        if out.last().is_none_or(|(last, _)| *last != x) {
            out.push((x, if b > a { 1 } else { -1 }));
        }
    }
    out
}
fn edges(ev: &[(f64, i8)], direction: i8) -> Vec<f64> {
    ev.iter()
        .filter(|(_, d)| direction == 0 || *d == 0 || *d == direction)
        .map(|p| p.0)
        .collect()
}
fn range<'a>(
    w: Trace<'a>,
    args: &[Value],
    a: Option<usize>,
    b: Option<usize>,
) -> Result<Trace<'a>, String> {
    let lo = w.x[0];
    let hi = *w.x.last().unwrap();
    let a = a.map(|i| num(args, i, Some(lo))).transpose()?.unwrap_or(lo);
    let b = b.map(|i| num(args, i, Some(hi))).transpose()?.unwrap_or(hi);
    if a < lo - 4e-15 * lo.abs() || b > hi + 4e-15 * hi.abs() || a >= b {
        return Err("invalid measurement interval".into());
    }
    if (a - lo).abs() <= lo.abs() * 4e-15 && (b - hi).abs() <= hi.abs() * 4e-15 {
        Ok(w)
    } else {
        w.crop(a, b)
    }
}
fn at_level(
    w: &Trace,
    level: f64,
    p: f64,
    min: Option<f64>,
    max: Option<f64>,
) -> Result<f64, String> {
    match p {
        0.0 => Ok(level),
        1.0 => {
            let a = min.unwrap_or_else(|| w.y.iter().copied().fold(f64::INFINITY, f64::min));
            let b = max.unwrap_or_else(|| w.y.iter().copied().fold(f64::NEG_INFINITY, f64::max));
            Ok(a + (b - a) * level * 0.01)
        }
        _ => Err("percent flag must be zero or one".into()),
    }
}
fn series<'a>(pairs: Vec<(f64, f64)>, axis: &str, unit: &'a str, offset: usize) -> Calc<'a> {
    if pairs.is_empty() {
        return Err("no complete events in the selected interval".into());
    }
    let (mut x, y): (Vec<_>, Vec<_>) = pairs.into_iter().unzip();
    let unit = match axis {
        "time" => unit,
        "idx" => {
            for (i, t) in x.iter_mut().enumerate() {
                *t = (i + offset) as f64;
            }
            "index"
        }
        _ => return Err("expected time or idx axis".into()),
    };
    Ok(Value::Wave(Trace {
        x: x.into(),
        y: y.into(),
        unit,
    }))
}
pub(super) fn apply<'a>(op: &str, input: Value<'a>, mut args: Vec<Value<'a>>) -> Calc<'a> {
    if op == "gdelay" {
        let (mut re, im) = match input {
            Value::Wave(t) => (t, None),
            Value::ComplexWave(r, i) => (r, Some(i)),
            _ => return Err("group delay needs a waveform".into()),
        };
        if !args.is_empty() || re.x.len() < 2 {
            return Err("group delay requires at least two samples".into());
        }
        let mut out = vec![];
        let mut last = None;
        for (i, &r) in re.y.iter().enumerate() {
            let q = im.as_ref().map_or(0.0, |w| w.y[i]);
            if !r.is_finite() || !q.is_finite() || r == 0.0 && q == 0.0 {
                return Err("nonfinite or zero response".into());
            }
            let phase = q.atan2(r);
            if let Some(prev) = last {
                let d: f64 = phase - prev;
                let dt = re.x[i] - re.x[i - 1];
                if dt <= 0.0 {
                    return Err("group delay needs increasing x values".into());
                }
                let y = -(d - (d / TAU).round_ties_even() * TAU) / (TAU * dt);
                if out.is_empty() {
                    out.push(y);
                }
                out.push(y);
            }
            last = Some(phase);
        }
        re.y = out.into();
        return Ok(Value::Wave(re));
    }
    let mut w = real(input)?;
    if op == "crossings" {
        if args.is_empty() || args.len() > 4 {
            return Err("expected level[,edge,ordinate,axis]".into());
        }
        let a = args.remove(0);
        let found = match a {
            Value::Real(y) => events(&w, y),
            b => {
                let diff = real(binary("-", Value::Wave(w.clone()), Value::Wave(real(b)?))?)?;
                events(&diff, 0.0)
            }
        };
        let d = match text(&args, 0, "either")? {
            "rise" => 1,
            "fall" => -1,
            "either" => 0,
            _ => return Err("unknown crossing direction".into()),
        };
        let ordinate = text(&args, 1, "y")?;
        if !matches!(ordinate, "x" | "y") {
            return Err("expected x or y ordinate".into());
        }
        let pts = edges(&found, d)
            .into_iter()
            .map(|x| (x, if ordinate == "x" { x } else { w.at(x) }))
            .collect();
        return series(pts, text(&args, 2, "time")?, w.unit, 1);
    }
    if op == "histo" {
        let bins = which(num(&args, 0, Some(10.0))?)? + 1;
        if bins > 262144 || args.len() > 4 {
            return Err("invalid histogram bin count or options".into());
        }
        let min = w.y.iter().copied().fold(f64::INFINITY, f64::min);
        let max = w.y.iter().copied().fold(f64::NEG_INFINITY, f64::max);
        let a = num(&args, 1, Some(min))?;
        let b = num(&args, 2, Some(max))?;
        if b <= a {
            return Err("invalid histogram limits".into());
        }
        let step = (b - a) / bins as f64;
        let boundaries = (1..bins).map(|i| a + i as f64 * step).collect::<Vec<_>>();
        let mut y = vec![0.0; bins];
        for &v in w.y.iter() {
            if v >= a && v <= b {
                y[boundaries.partition_point(|&c| c < v)] += 1.0;
            }
        }
        match text(&args, 3, "standard")? {
            "standard" => {}
            "cumulativebox" | "cumulativeline" => {
                for i in 1..bins {
                    y[i] += y[i - 1];
                }
            }
            _ => return Err("unknown histogram type".into()),
        }
        return Ok(Value::Wave(Trace {
            x: (0..bins)
                .map(|i| a + (i as f64 + 0.5) * step)
                .collect::<Vec<_>>()
                .into(),
            y: y.into(),
            unit: "amplitude",
        }));
    }
    if matches!(op, "bw" | "bw3db" | "gbp" | "gain1_f") {
        if op == "gain1_f" {
            let mag = w.map(f64::abs);
            return Ok(Value::Real(
                events(&mag, 1.0).first().ok_or("no unity gain crossing")?.0,
            ));
        }
        if op == "bw3db" {
            args.insert(0, Value::Real(3.0));
        }
        let bound = num(&args, 0, if op == "gbp" { Some(3.0) } else { None })?;
        if bound <= 0.0 || w.y.iter().any(|y| *y == 0.0) {
            return Err("bandwidth requires positive attenuation and nonzero response".into());
        }
        let mode = text(&args, 1, "lowpass")?;
        let db = w.map(|v| 20.0 * v.abs().log10());
        let top = match args.get(2) {
            None | Some(Value::Missing) => db.y[0],
            Some(Value::Symbol(s)) if s == "firstpoint" => db.y[0],
            _ => at_level(
                &db,
                num(&args, 2, None)?,
                num(&args, 3, Some(0.0))?,
                None,
                None,
            )?,
        };
        let level = top - bound;
        let ev = events(&db, level);
        let dir = match mode {
            "lowpass" | "stopband" => -1,
            "highpass" | "bandpass" => 1,
            _ => return Err("unknown filter type".into()),
        };
        let a = *edges(&ev, dir).first().ok_or("no cutoff crossing")?;
        let v = if matches!(mode, "bandpass" | "stopband") {
            ev.iter()
                .find(|(t, d)| *t > a && *d == -dir)
                .ok_or("no second cutoff")?
                .0
                - a
        } else {
            a
        };
        return Ok(Value::Real(if op == "gbp" {
            v * 10.0_f64.powf(level / 20.0)
        } else {
            v
        }));
    }
    if matches!(op, "risetrig" | "falltrig") {
        w = range(w, &args, Some(2), None)?;
        let level = at_level(
            &w,
            num(&args, 0, None)?,
            num(&args, 3, Some(0.0))?,
            None,
            None,
        )?;
        let e = edges(&events(&w, level), if op == "risetrig" { 1 } else { -1 });
        return Ok(Value::Real(
            *e.get(which(num(&args, 1, None)?)?)
                .ok_or("trigger not found")?,
        ));
    }
    if matches!(
        op,
        "risetime" | "falltime" | "risevst" | "fallvst" | "slewrate"
    ) {
        let (p, from, to, nth, min, max) = if matches!(op, "risevst" | "fallvst") {
            (2, Some(3), Some(4), 1.0, None, None)
        } else if op == "slewrate" {
            (2, None, None, 1.0, Some(3), Some(4))
        } else {
            (
                3,
                Some(2),
                None,
                num(&args, 4, Some(1.0))?,
                Some(5),
                Some(6),
            )
        };
        w = range(w, &args, from, to)?;
        let optional = |i: Option<usize>| {
            i.filter(|j| *j < args.len())
                .map(|j| num(&args, j, None))
                .transpose()
        };
        let level = |i| {
            at_level(
                &w,
                num(&args, i, None)?,
                num(&args, p, Some(0.0))?,
                optional(min)?,
                optional(max)?,
            )
        };
        let (a, b) = (level(0)?, level(1)?);
        if a == b || a > b && op.starts_with("rise") || a < b && op.starts_with("fall") {
            return Err("threshold order does not match edge".into());
        }
        let dir = if a < b { 1 } else { -1 };
        let starts = edges(&events(&w, a), dir);
        let stops = edges(&events(&w, b), dir);
        let (mut i, mut j) = (0, 0);
        let mut pts = vec![];
        while i < starts.len() && j < stops.len() {
            let (s, e) = (starts[i], stops[j]);
            j += 1;
            if e < s {
                continue;
            }
            pts.push((s, e - s));
            i = starts.partition_point(|&x| x <= e);
        }
        if op.ends_with("vst") {
            return series(pts, "time", w.unit, 1);
        }
        let dt = pts.get(which(nth)?).ok_or("transition not found")?.1;
        return Ok(Value::Real(if op == "slewrate" {
            (b - a) / dt
        } else {
            dt
        }));
    }
    let (lo, hi, p, edge, axis, when, nth) = match op {
        "avgfreq" => (Some(0), Some(1), None, "either", "time", "cycle_end", 1.0),
        "fvst" => (
            Some(1),
            Some(2),
            Some(3),
            text(&args, 4, "either")?,
            text(&args, 5, "time")?,
            text(&args, 6, "cycle_end")?,
            1.0,
        ),
        "duty_vs_t" => (
            Some(2),
            Some(3),
            Some(4),
            if num(&args, 1, None)? == 0.0 {
                "fall"
            } else {
                "rise"
            },
            text(&args, 5, "time")?,
            text(&args, 6, "cycle_end")?,
            1.0,
        ),
        "dutycycle" => (
            None,
            None,
            Some(3),
            if num(&args, 1, Some(0.0))? == 0.0 {
                "fall"
            } else {
                "rise"
            },
            "time",
            "cycle_end",
            num(&args, 2, Some(1.0))?,
        ),
        _ => return Err("unsupported timing function".into()),
    };
    w = range(w, &args, lo, hi)?;
    let level = if op == "avgfreq" || args.is_empty() {
        analysis::statistics(&w.x, &w.y, w.x[0], *w.x.last().unwrap())?.average
    } else {
        at_level(
            &w,
            num(&args, 0, None)?,
            p.map(|i| num(&args, i, Some(0.0)))
                .transpose()?
                .unwrap_or(0.0),
            None,
            None,
        )?
    };
    let ev = events(&w, level);
    let dir = match edge {
        "either" => ev.iter().find(|(_, d)| *d != 0).map_or(1, |p| p.1),
        "rise" => 1,
        "fall" => -1,
        _ => return Err("unknown edge direction".into()),
    };
    let starts = edges(&ev, dir);
    let other = edges(&ev, -dir);
    let mut pts = vec![];
    for t in starts.windows(2) {
        let (a, b) = (t[0], t[1]);
        if b <= a {
            continue;
        }
        let v = if op.starts_with("duty") {
            let i = other.partition_point(|v| *v <= a);
            let Some(&o) = other.get(i) else { continue };
            if o >= b {
                continue;
            }
            if dir == 1 {
                (o - a) / (b - a)
            } else {
                (b - o) / (b - a)
            }
        } else {
            1.0 / (b - a)
        };
        pts.push((if when == "cycle_begin" { a } else { b }, v));
    }
    if op == "dutycycle" {
        return Ok(Value::Real(
            pts.get(which(nth)?).ok_or("cycle not found")?.1,
        ));
    }
    if op == "avgfreq" {
        if pts.is_empty() {
            return Err("not enough period crossings".into());
        }
        return Ok(Value::Real(
            pts.iter().map(|p| p.1).sum::<f64>() / pts.len() as f64,
        ));
    }
    series(pts, axis, w.unit, if op == "duty_vs_t" { 0 } else { 1 })
}
