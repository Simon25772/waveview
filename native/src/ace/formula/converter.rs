use super::{number, spectral, Calc, Trace, Value};
use crate::analysis;
pub(super) fn apply<'a>(op: &str, w: Value<'a>, args: Vec<Value<'a>>) -> Calc<'a> {
    if !matches!(op, "dnl" | "inl") {
        return metrics(op, w, args);
    }
    let Value::Wave(w) = w else {
        return Err("linearity requires real-valued samples".into());
    };
    let Some(sampler) = args.first() else {
        return Err("linearity requires a sampling interval, list or clock".into());
    };
    let choice = |i: usize, default: &'static str| match args.get(i) {
        Some(Value::Symbol(s)) => Ok(s.as_str()),
        None | Some(Value::Missing) => Ok(default),
        _ => Err("invalid linearity option"),
    };
    let num = |i: usize| match args.get(i) {
        Some(Value::Real(v)) => Ok(Some(*v)),
        None | Some(Value::Missing) => Ok(None),
        _ => Err("expected a numeric linearity option"),
    };
    let rising = match choice(1, "rising")? {
        "rising" => true,
        "falling" => false,
        _ => return Err("expected rising or falling".into()),
    };
    let mode = choice(2, "auto")?;
    let threshold = num(3)?;
    let delay = num(4)?.unwrap_or(0.0);
    let fit = match choice(5, "end")? {
        "end" => false,
        "fit" => true,
        _ => return Err("expected end or fit".into()),
    };
    let lsb = match choice(6, "abs")? {
        "abs" => false,
        "lsb" => true,
        _ => return Err("expected abs or lsb".into()),
    };
    let n = num(7)?.unwrap_or(2_000_000.0);
    if !(2.0..=2_000_000.0).contains(&n) || !matches!(mode, "auto" | "user") || args.len() > 8 {
        return Err("invalid converter settings".into());
    }
    let lo = w.x[0];
    let hi = *w.x.last().unwrap();
    let mut levels = vec![];
    match sampler {
        Value::Real(step) if *step > 0.0 => {
            let mut intervals = (hi - lo) / step;
            let near = intervals.round();
            if (intervals - near).abs() <= 4.0 * intervals.abs() * f64::EPSILON {
                intervals = near;
            }
            let count = intervals.floor() + 2.0;
            if count > 2_000_000.0 && num(7)?.is_none() {
                return Err("more than two million samples".into());
            }
            levels.extend((0..(count.min(n) as usize)).map(|i| w.at(lo + i as f64 * step)));
        }
        Value::Symbol(list) => {
            for s in list.split_whitespace().take(n as usize) {
                levels.push(w.at(number(s)?));
            }
        }
        Value::Wave(c) => {
            if c.unit != w.unit || c.x.len() < 2 || mode == "user" && threshold.is_none() {
                return Err("invalid sampling clock or missing threshold".into());
            }
            let level = match threshold {
                Some(t) => t,
                None => analysis::statistics(&c.x, &c.y, c.x[0], *c.x.last().unwrap())?.average,
            };
            let mut last = None;
            for (t, y) in c.x.windows(2).zip(c.y.windows(2)) {
                let (a, b) = (y[0], y[1]);
                if a == b || level < a.min(b) || level > a.max(b) {
                    continue;
                }
                let x = if a == level {
                    t[0]
                } else if b == level {
                    t[1]
                } else {
                    t[0] + (t[1] - t[0]) * (level - a) / (b - a)
                };
                if last != Some(x) && (b > a) == rising && x >= lo.max(delay) && x <= hi {
                    levels.push(w.at(x));
                    if levels.len() == n as usize {
                        break;
                    }
                }
                last = Some(x);
            }
        }
        _ => return Err("invalid sampler".into()),
    }
    let m = levels.len();
    if m < 2 {
        return Err("converter needs at least two sampled output levels".into());
    }
    let slope = if fit {
        let n = m as f64;
        let center = (n - 1.0) / 2.0;
        let mean = levels.iter().sum::<f64>() / n;
        levels
            .iter()
            .enumerate()
            .map(|(i, y)| (i as f64 - center) * (y - mean))
            .sum::<f64>()
            / (n * (n * n - 1.0) / 12.0)
    } else {
        (levels[m - 1] - levels[0]) / (m - 1) as f64
    };
    if lsb && slope == 0.0 {
        return Err("zero ideal LSB".into());
    }
    let mut pairs = levels
        .windows(2)
        .enumerate()
        .map(|(i, y)| {
            let error = if op == "dnl" {
                y[1] - y[0] - slope
            } else {
                y[1] - levels[1] - i as f64 * slope
            };
            (y[1], if lsb { error / slope } else { error })
        })
        .collect::<Vec<_>>();
    pairs.sort_by(|a, b| a.0.total_cmp(&b.0));
    let (x, y): (Vec<_>, Vec<_>) = pairs.into_iter().unzip();
    Ok(Value::Wave(Trace {
        x: x.into(),
        y: y.into(),
        unit: "amplitude",
    }))
}
fn metrics<'a>(op: &str, w: Value<'a>, args: Vec<Value<'a>>) -> Calc<'a> {
    if !(4..=6).contains(&args.len()) {
        return Err(
            "expected start, stop, FFT length, coherent frequency, optional bandwidth and window"
                .into(),
        );
    }
    let num = |i: usize| match args.get(i) {
        Some(Value::Real(v)) => Ok(*v),
        _ => Err("expected numeric ADC parameter"),
    };
    let (start, end, n, freq) = (num(0)?, num(1)?, num(2)?, num(3)?);
    let window = match args.get(5) {
        None => "rectangle",
        Some(Value::Symbol(w)) if matches!(w.as_str(), "rectangle" | "rectangular") => w,
        _ => return Err("coherent ADC measurements require a rectangular window".into()),
    };
    let v = spectral::apply(
        "fft",
        w,
        vec![
            Value::Real(start),
            Value::Real(end),
            Value::Real(n),
            Value::Symbol(window.into()),
            Value::Real(3.0),
            Value::Symbol("none".into()),
            Value::Real(1.0),
            Value::Symbol("true".into()),
        ],
    )?;
    let Value::ComplexWave(re, im) = v else {
        return Err("expected complex spectrum".into());
    };
    if re.x.len() < 3 {
        return Err("ADC spectrum requires at least eight points".into());
    }
    let resolution = re.x[1];
    let target = freq / resolution;
    let k = target.round();
    if k < 1.0 || k >= re.x.len() as f64 || (target - k).abs() > 1e-8 * k {
        return Err("input is not coherent with FFT".into());
    }
    let stop = if args.len() > 4 {
        ((num(4)? / resolution + 1e-12).floor() as usize).min(re.x.len() - 1)
    } else {
        re.x.len() - 1
    };
    let k = k as usize;
    if stop <= k {
        return Err("bandwidth must contain the fundamental and further bins".into());
    }
    let peak = (1..=stop)
        .map(|i| re.y[i].hypot(im.y[i]))
        .fold(0.0, f64::max);
    if peak == 0.0 {
        return Err("spectrum contains no signal".into());
    }
    let power = |i: usize| (re.y[i].hypot(im.y[i]) / peak).powi(2);
    let fundamental = power(k);
    if fundamental == 0.0 {
        return Err("zero fundamental".into());
    }
    let (mut noise, mut harmonics, mut spur) = (0.0, 0.0, 0.0_f64);
    for i in 1..=stop {
        if i != k {
            let p = power(i);
            spur = spur.max(p);
            if i % k == 0 {
                harmonics += p;
            } else {
                noise += p;
            }
        }
    }
    let db = |a: f64, b: f64| 10.0 * (a.log10() - b.log10());
    Ok(Value::Real(match op {
        "snr" => db(fundamental, noise),
        "sfdr" => db(fundamental, spur),
        "thd" => db(harmonics, fundamental),
        "sndr" => db(fundamental, noise + harmonics),
        "enb" => (db(fundamental, noise + harmonics) - 1.76) / 6.02,
        _ => return Err("unknown ADC metric".into()),
    }))
}
