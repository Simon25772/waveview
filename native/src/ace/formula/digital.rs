use super::{Calc, Trace, Value};
use crate::{analysis, io::LogicSamples};
use std::borrow::Cow;
#[derive(Clone)]
pub(crate) enum Words<'a> {
    Packed(&'a LogicSamples),
    Text(Cow<'a, [String]>),
}
impl Words<'_> {
    fn word(&self, i: usize) -> &str {
        match self {
            Self::Packed(v) => &v[i],
            Self::Text(v) => &v[i],
        }
    }
    fn len(&self) -> usize {
        match self {
            Self::Packed(v) => v.len(),
            Self::Text(v) => v.len(),
        }
    }
    pub(crate) fn into_words(self) -> Vec<String> {
        match self {
            Self::Packed(v) => v.iter().map(str::to_owned).collect(),
            Self::Text(v) => v.into_owned(),
        }
    }
}
#[derive(Clone)]
pub(crate) struct Logic<'a> {
    pub x: Cow<'a, [f64]>,
    pub words: Words<'a>,
    pub unit: &'a str,
    pub width: usize,
    pub compress: bool,
    pub label: Option<String>,
}
impl<'a> Logic<'a> {
    pub(crate) fn from_samples(
        x: &'a [f64],
        words: Words<'a>,
        unit: &'a str,
    ) -> Result<Self, String> {
        if x.is_empty() || x.len() != words.len() {
            return Err("invalid digital input".into());
        }
        let scale = analysis::scale(unit);
        let width = words.word(0).len();
        let x = if scale == 1.0 {
            Cow::Borrowed(x)
        } else {
            Cow::Owned(x.iter().map(|v| v * scale).collect())
        };
        Ok(Self {
            x,
            words,
            unit: if matches!(unit, "s" | "ms" | "us" | "µs" | "ns" | "ps" | "fs" | "as") {
                "s"
            } else {
                unit
            },
            width,
            compress: false,
            label: None,
        })
    }
    pub(crate) fn finish(self) -> (Vec<f64>, Vec<String>, usize) {
        let xs = self.x.into_owned();
        let ys = self.words.into_words();
        if !self.compress {
            return (xs, ys, self.width);
        }
        let mut x = Vec::new();
        let mut y = Vec::new();
        let n = xs.len();
        for (i, (t, v)) in xs.into_iter().zip(ys).enumerate() {
            if i == 0 || i + 1 == n || y.last() != Some(&v) {
                x.push(t);
                y.push(v);
            }
        }
        (x, y, self.width)
    }
    fn at(&self, x: f64) -> &str {
        self.words
            .word(self.x.partition_point(|&t| t <= x).saturating_sub(1))
    }
}
fn bounds(a: f64, b: f64, step: f64) -> Result<(), String> {
    if !(step > 0.0 && step.is_finite()) || (b - a) / step > 2_000_000.0 {
        Err("invalid conversion step or too many samples".into())
    } else {
        Ok(())
    }
}
pub(crate) fn quantize<'a>(
    w: &Trace<'a>,
    lo: f64,
    hi: f64,
    bits: usize,
    step: Option<f64>,
    start: f64,
    stop: f64,
    single: Option<f64>,
    numeric_one: bool,
) -> Result<Logic<'a>, String> {
    if bits == 0
        || bits > 24
        || single.is_some() && bits != 1
        || single.is_none() && hi <= lo
        || start < w.x[0]
        || start >= stop
        || stop > *w.x.last().unwrap()
    {
        return Err("invalid A/D range or code width".into());
    }
    let max = (1usize << bits) - 1;
    let mut x = Vec::new();
    let mut y = Vec::<String>::new();
    let code = |v: f64| {
        if !v.is_finite() {
            "x".repeat(bits)
        } else if let Some(level) = single {
            u8::from(v > level).to_string()
        } else if bits == 1 && !numeric_one {
            (if v <= lo {
                "0"
            } else if v >= hi {
                "1"
            } else {
                "x"
            })
            .into()
        } else {
            let k = (((v - lo) / (hi - lo)).clamp(0.0, 1.0) * max as f64 + 0.5).floor() as usize;
            format!("{k:0bits$b}")
        }
    };
    let mut emit = |t: f64, v: String, force: bool| -> Result<(), String> {
        if x.last() == Some(&t) {
            *y.last_mut().unwrap() = v;
        } else if force || y.last() != Some(&v) {
            if y.len() >= 2_000_000 {
                return Err(
                    "more than two million converter events; select a sampling step".into(),
                );
            }
            x.push(t);
            y.push(v);
        }
        Ok(())
    };
    if let Some(step) = step {
        bounds(start, stop, step)?;
        let mut t = start;
        while t <= stop {
            emit(t, code(w.at(t)), bits > 1)?;
            let next = t + step;
            if next <= t {
                return Err("sampling step below time resolution".into());
            }
            t = next;
        }
    } else {
        let first = w.x.partition_point(|t| *t <= start);
        let end = w.x.partition_point(|t| *t < stop);
        let mut t0 = start;
        let mut a = w.at(start);
        emit(start, code(a), false)?;
        for (t1, b) in w.x[first..end]
            .iter()
            .copied()
            .zip(w.y[first..end].iter().copied())
            .chain(std::iter::once((stop, w.at(stop))))
        {
            if a != b && a.is_finite() && b.is_finite() {
                let rising = b > a;
                let at = |v: f64| t0 + (t1 - t0) * (v - a) / (b - a);
                if bits == 1 && !numeric_one {
                    let mut transition = |level: f64, word: &str| {
                        if a <= level && level < b || b <= level && level < a {
                            emit(at(level), word.into(), false)
                        } else {
                            Ok(())
                        }
                    };
                    if let Some(level) = single {
                        transition(level, if rising { "1" } else { "0" })?;
                    } else if rising {
                        transition(lo, "x")?;
                        transition(hi, "1")?;
                    } else {
                        transition(hi, "x")?;
                        transition(lo, "0")?;
                    }
                } else {
                    let from = (((a.min(b) - lo) / (hi - lo) * max as f64) - 0.5)
                        .ceil()
                        .max(0.0) as i64;
                    let last = (((a.max(b) - lo) / (hi - lo) * max as f64) - 0.5)
                        .floor()
                        .min(max as f64 - 1.0) as i64;
                    if last - from > 2_000_000 {
                        return Err("too many converter transitions".into());
                    }
                    for j in from..=last {
                        let k = if rising { j } else { last - (j - from) };
                        let level = lo + (k as f64 + 0.5) * (hi - lo) / max as f64;
                        emit(at(level), format!("{:0bits$b}", k + 1), true)?;
                    }
                }
            }
            emit(t1, code(b), t1 == stop)?;
            t0 = t1;
            a = b;
        }
    }
    Ok(Logic {
        x: x.into(),
        words: Words::Text(y.into()),
        unit: w.unit,
        width: bits,
        compress: numeric_one,
        label: None,
    })
}
pub(crate) fn reconstruct<'a>(
    w: &Logic<'a>,
    lo: f64,
    hi: f64,
    step: Option<f64>,
    start: f64,
    stop: f64,
    include_stop: bool,
) -> Result<Trace<'a>, String> {
    if start < w.x[0] || start > stop || hi <= lo || w.width == 0 {
        return Err("invalid D/A levels or interval".into());
    }
    let code = |v: &str| {
        let mut scaled = 0.0;
        let mut weight = 0.5;
        for b in v.bytes() {
            if b == b'1' {
                scaled += weight;
            }
            weight *= 0.5;
        }
        lo + (hi - lo) * scaled / (1.0 - 2.0_f64.powi(-(w.width.min(1075) as i32)))
    };
    let mut x = Vec::new();
    let mut y = Vec::new();
    if let Some(step) = step {
        bounds(start, stop, step)?;
        let n = ((stop - start) / step).ceil() as usize;
        x.extend((0..n).map(|i| start + i as f64 * step));
        if include_stop && (start + n as f64 * step - stop).abs() <= 4.0 * stop.abs() * f64::EPSILON
        {
            x.push(stop);
        }
        if x.is_empty() {
            return Err("no D/A samples".into());
        }
        y.extend(x.iter().map(|&t| code(w.at(t))));
    } else {
        let begin = w.x.partition_point(|&t| t <= start);
        let end = w.x.partition_point(|&t| t <= stop);
        x.push(start);
        y.push(code(w.at(start)));
        for i in begin..end {
            let val = code(w.words.word(i));
            if w.width != 1 || y.last() != Some(&val) || i + 1 == end {
                x.push(w.x[i]);
                y.push(val);
            }
        }
        if w.width == 1 {
            let mut times = vec![x[0]];
            let mut levels = vec![y[0]];
            for i in 1..x.len() {
                if y[i] != y[i - 1] {
                    let edge = x.get(i + 1).map_or(1e-11, |n| (*n - x[i]).min(1e-11));
                    times.extend([x[i], x[i] + edge]);
                    levels.extend([y[i - 1], y[i]]);
                } else {
                    times.push(x[i]);
                    levels.push(y[i]);
                }
            }
            x = times;
            y = levels;
        }
    }
    Ok(Trace {
        x: x.into(),
        y: y.into(),
        unit: w.unit,
    })
}
pub(super) fn apply<'a>(op: &str, w: Value<'a>, args: Vec<Value<'a>>) -> Calc<'a> {
    if op == "create_bus" {
        let Value::Symbol(label) = w else {
            return Err("bus name required".into());
        };
        if !(2..=31).contains(&args.len()) {
            return Err("bus requires 2 to 31 signals".into());
        }
        let parts = args
            .into_iter()
            .map(|v| {
                if let Value::Logic(b) = v {
                    Ok(b)
                } else {
                    Err("digital bus inputs required")
                }
            })
            .collect::<Result<Vec<_>, _>>()?;
        let unit = parts[0].unit;
        let width = parts.iter().map(|p| p.width).sum();
        if parts.iter().any(|p| p.unit != unit) {
            return Err("digital signals use different axis units".into());
        }
        let mut x: Vec<_> = parts.iter().flat_map(|p| p.x.iter().copied()).collect();
        x.sort_by(f64::total_cmp);
        x.dedup();
        let y = x
            .iter()
            .map(|&t| {
                parts
                    .iter()
                    .map(|p| {
                        if t < p.x[0] {
                            "x".repeat(p.width)
                        } else {
                            p.at(t).to_owned()
                        }
                    })
                    .collect::<String>()
            })
            .collect::<Vec<_>>();
        return Ok(Value::Logic(Logic {
            x: x.into(),
            words: Words::Text(y.into()),
            width,
            unit,
            compress: false,
            label: Some(label),
        }));
    }
    let p = args
        .into_iter()
        .map(Value::scalar)
        .collect::<Result<Vec<_>, _>>()?;
    if !(2..=6).contains(&p.len()) {
        return Err("converter expects low/high levels, width or glitch, step, start, stop".into());
    }
    match (op, w) {
        ("a2d", Value::Wave(w)) => {
            let bits = p.get(2).copied().unwrap_or(1.0);
            if bits.fract() != 0.0 {
                return Err("invalid A/D bit count".into());
            }
            Ok(Value::Logic(quantize(
                &w,
                p[0],
                p[1],
                bits as usize,
                p.get(3).copied(),
                p.get(4).copied().unwrap_or(w.x[0]),
                p.get(5).copied().unwrap_or(*w.x.last().unwrap()),
                None,
                true,
            )?))
        }
        ("d2a", Value::Logic(w)) => {
            if p.get(2).is_some_and(|v| *v != 0.0) {
                return Err("only zero glitch duration supported".into());
            }
            Ok(Value::Wave(reconstruct(
                &w,
                p[0],
                p[1],
                p.get(3).copied(),
                p.get(4).copied().unwrap_or(w.x[0]),
                p.get(5).copied().unwrap_or(*w.x.last().unwrap()),
                p.len() < 6,
            )?))
        }
        _ => Err("A/D needs an analog waveform and D/A needs a logic waveform".into()),
    }
}
