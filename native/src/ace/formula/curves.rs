use super::{Calc, Trace, Value};

pub(super) fn supports(op: &str) -> bool {
    matches!(
        op,
        "median"
            | "smooth"
            | "pwc"
            | "repeat"
            | "tangent"
            | "concat"
            | "join"
            | "correlation"
            | "x_at_y"
            | "peak"
            | "pavg"
            | "prms"
            | "pstddev"
            | "func"
            | "slope"
            | "yvsi"
    )
}
fn new<'a>(x: Vec<f64>, y: Vec<f64>, unit: &'a str) -> Value<'a> {
    Value::Wave(Trace {
        x: x.into(),
        y: y.into(),
        unit,
    })
}
fn positive_index(x: f64) -> Result<usize, String> {
    if (1.0..=10_000_000.0).contains(&x) && x.fract() == 0.0 {
        Ok(x as usize)
    } else {
        Err("expected a positive integer".into())
    }
}
pub(super) fn apply<'a>(op: &str, first: Value<'a>, mut args: Vec<Value<'a>>) -> Calc<'a> {
    if op == "concat" {
        let mut y = Vec::new();
        for part in std::iter::once(first).chain(args) {
            match part {
                Value::Wave(w) => y.extend_from_slice(&w.y),
                Value::Real(v) => y.push(v),
                _ => return Err("concat needs real operands".into()),
            }
        }
        return Ok(new((1..=y.len()).map(|v| v as f64).collect(), y, "index"));
    }
    let Value::Wave(mut w) = first else {
        return Err(format!("{op} requires a waveform"));
    };
    if matches!(op, "func" | "join") && args.len() == 1 {
        let Value::Wave(mut b) = args.remove(0) else {
            return Err(format!("{op} needs two waveforms"));
        };
        if w.unit != b.unit {
            return Err("waveforms use different units".into());
        }
        if op == "join" {
            if w.x[0] > b.x[0] {
                std::mem::swap(&mut w, &mut b);
            }
            let i = b.x.partition_point(|x| x <= w.x.last().unwrap());
            w.x.to_mut().extend_from_slice(&b.x[i..]);
            w.y.to_mut().extend_from_slice(&b.y[i..]);
            return Ok(Value::Wave(w));
        }
        let mut x = Vec::new();
        let mut y = Vec::new();
        for (&t, &v) in w.x.iter().zip(&w.y[..]) {
            if t >= b.x[0] && t <= *b.x.last().unwrap() {
                let u = b.at(t);
                if !u.is_finite() || x.last().is_some_and(|p| *p > u) {
                    return Err("shared x values must be finite and nondecreasing".into());
                }
                x.push(u);
                y.push(v);
            }
        }
        if x.is_empty() {
            return Err("waveforms have no shared x coordinates".into());
        }
        return Ok(new(x, y, "value"));
    }
    let p = args
        .into_iter()
        .map(Value::scalar)
        .collect::<Result<Vec<_>, _>>()?;
    let unit = w.unit;
    let t = &w.x;
    let y = &w.y;
    match (op, p.as_slice()) {
        ("yvsi", []) => Ok(new(
            (1..=t.len()).map(|i| i as f64).collect(),
            w.y.into_owned(),
            "index",
        )),
        ("median", [radius]) => {
            let r = positive_index(*radius)?.min(y.len());
            // Maintain the sorted window incrementally. At the boundaries use the upper median.
            let mut sorted = y[..y.len().min(r + 1)].to_vec();
            sorted.sort_by(f64::total_cmp);
            let mut out = Vec::with_capacity(y.len());
            for i in 0..y.len() {
                if i > r {
                    let old = y[i - r - 1];
                    let j = sorted.partition_point(|a| a.total_cmp(&old).is_lt());
                    sorted.remove(j);
                }
                if i > 0 && i + r < y.len() {
                    let v = y[i + r];
                    let j = sorted.partition_point(|a| a.total_cmp(&v).is_le());
                    sorted.insert(j, v);
                }
                out.push(sorted[sorted.len() / 2]);
            }
            w.y = out.into();
            Ok(Value::Wave(w))
        }
        ("smooth", [half]) if *half > 0.0 => {
            let mut areas = vec![0.0];
            for i in 1..t.len() {
                areas.push(areas[i - 1] + (t[i] - t[i - 1]) * (y[i] + y[i - 1]) * 0.5);
            }
            let area = |x: f64| {
                let j = t.partition_point(|&a| a <= x);
                if j == 0 {
                    (x - t[0]) * y[0]
                } else if j == t.len() {
                    areas[j - 1] + (x - t[j - 1]) * y[j - 1]
                } else {
                    areas[j - 1] + (x - t[j - 1]) * (y[j - 1] + w.at(x)) * 0.5
                }
            };
            w.y = t
                .iter()
                .map(|x| (area(x + half) - area(x - half)) / (2.0 * half))
                .collect::<Vec<_>>()
                .into();
            Ok(Value::Wave(w))
        }
        ("pwc", []) => {
            let mut x = vec![t[0]];
            let mut v = vec![y[0]];
            for j in 1..t.len() {
                x.extend([t[j]; 2]);
                v.extend([y[j - 1], y[j]]);
            }
            Ok(new(x, v, unit))
        }
        ("repeat", [period, n]) if *period > 0.0 => {
            let n = positive_index(*n)? + 1;
            let end = if t[0] + period >= *t.last().unwrap() {
                t.len()
            } else {
                t.partition_point(|&v| v < t[0] + period)
            };
            if n.checked_mul(end).is_none_or(|k| k > 10_000_000) {
                return Err("repeat would create more than ten million samples".into());
            }
            let mut x = Vec::with_capacity(n * end);
            let mut v = Vec::with_capacity(n * end);
            for i in 0..n {
                x.extend(t[..end].iter().map(|a| a + i as f64 * period));
                v.extend_from_slice(&y[..end]);
            }
            Ok(new(x, v, unit))
        }
        ("tangent", v) if v.len() <= 3 => {
            let origin = v.first().copied().unwrap_or(t[0]);
            let level = v.get(1).copied().unwrap_or_else(|| w.at(origin));
            let m = v.get(2).copied().unwrap_or(1.0);
            let x = vec![t[0], *t.last().unwrap()];
            let ys = x.iter().map(|a| level + (a - origin) * m).collect();
            Ok(new(x, ys, unit))
        }
        ("slope", [x]) if *x >= t[0] && *x <= *t.last().unwrap() && t.len() >= 2 => {
            let j = t.partition_point(|&a| a < *x).clamp(1, t.len() - 1);
            Ok(Value::Real((y[j] - y[j - 1]) / (t[j] - t[j - 1])))
        }
        ("correlation", []) => {
            let n = t.len() as f64;
            let xm = t.iter().sum::<f64>() / n;
            let ym = y.iter().sum::<f64>() / n;
            let (mut xx, mut yy, mut xy) = (0.0, 0.0, 0.0);
            for (&x, &v) in t.iter().zip(y.iter()) {
                xx += (x - xm).powi(2);
                yy += (v - ym).powi(2);
                xy += (x - xm) * (v - ym);
            }
            Ok(Value::Real(if xx * yy > 0.0 {
                xy / (xx * yy).sqrt()
            } else {
                0.0
            }))
        }
        ("x_at_y", [v]) => {
            let mut x = Vec::new();
            if y[0] == *v {
                x.push(t[0]);
            }
            for i in 1..t.len() {
                let a = y[i - 1];
                let b = y[i];
                if a != b && *v >= a.min(b) && *v <= a.max(b) {
                    let at = if *v == a {
                        t[i - 1]
                    } else if *v == b {
                        t[i]
                    } else {
                        t[i - 1] + (t[i] - t[i - 1]) * (v - a) / (b - a)
                    };
                    if x.last() != Some(&at) {
                        x.push(at);
                    }
                }
            }
            Ok(new(x.clone(), x, unit))
        }
        ("peak", v) if v.is_empty() || (2..=5).contains(&v.len()) => {
            let w = if v.is_empty() { w } else { w.crop(v[0], v[1])? };
            let dx = v.get(2).copied().unwrap_or(0.0);
            let dy = v.get(3).copied().unwrap_or(0.0);
            if dx < 0.0 || dy < 0.0 {
                return Err("negative peak tolerance".into());
            }
            let mut x: Vec<f64> = Vec::new();
            let mut y: Vec<f64> = Vec::new();
            for i in 1..w.y.len().saturating_sub(1) {
                let (a, b, c) = (w.y[i - 1], w.y[i], w.y[i + 1]);
                if b >= a
                    && b >= c
                    && (a < b || c < b)
                    && x.last().is_none_or(|p| w.x[i] - *p >= dx)
                    && y.last().is_none_or(|p| (b - *p).abs() >= dy)
                {
                    x.push(w.x[i]);
                    y.push(b);
                }
            }
            Ok(new(x, y, unit))
        }
        ("pavg" | "prms" | "pstddev", p) if (2..=4).contains(&p.len()) => {
            let start = p[0];
            let stop = p[1];
            let period = p.get(2).copied().unwrap_or(stop - start);
            let factor = p.get(3).copied().unwrap_or(1.0);
            if start < t[0]
                || stop > *t.last().unwrap() * (1.0 + 4e-15)
                || start >= stop
                || period <= 0.0
                || period > stop - start
                || factor <= 0.0
            {
                return Err("invalid phase statistics range".into());
            }
            let shortest = t
                .windows(2)
                .map(|t| t[1] - t[0])
                .filter(|d| *d > 0.0)
                .fold(f64::INFINITY, f64::min);
            let bins = ((period / shortest * factor) as usize).max(1);
            let cycles = (((stop - start) / period + 1e-12).floor()) as usize;
            if bins.saturating_add(1).saturating_mul(cycles) > 12_000_000 {
                return Err("phase statistics exceeds twelve million samples".into());
            }
            let mut xs = Vec::new();
            let mut out = Vec::new();
            for j in 0..=bins {
                let at = start + period * j as f64 / bins as f64;
                let (mut mean, mut sq, mut variance) = (0.0, 0.0, 0.0);
                for k in 0..cycles {
                    let v = w.at((at + k as f64 * period).min(stop));
                    let delta = v - mean;
                    mean += delta / (k + 1) as f64;
                    variance += delta * (v - mean);
                    sq += v * v;
                }
                xs.push(at);
                out.push(match op {
                    "pavg" => mean,
                    "prms" => (sq / cycles as f64).sqrt(),
                    _ => (variance / cycles as f64).sqrt(),
                });
            }
            Ok(new(xs, out, unit))
        }
        _ => Err(format!("invalid arguments to {op}")),
    }
}
