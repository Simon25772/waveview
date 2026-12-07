use super::{Calc, Trace, Value};
use rustfft::num_complex::Complex64;
fn real<'a>(w: Value<'a>) -> Result<Trace<'a>, String> {
    match w {
        Value::Wave(w) => Ok(w),
        Value::ComplexWave(mut r, i) => {
            for (y, q) in r.y.to_mut().iter_mut().zip(i.y.iter()) {
                *y = y.hypot(*q);
            }
            Ok(r)
        }
        _ => Err("power calculation needs a waveform".into()),
    }
}
pub(super) fn apply<'a>(op: &str, first: Value<'a>, mut args: Vec<Value<'a>>) -> Calc<'a> {
    let n = |a: &[Value], i: usize| match a.get(i) {
        Some(Value::Real(v)) if v.is_finite() => Ok(*v),
        _ => Err("expected finite numeric parameter"),
    };
    let input = |a: &[Value], i| match a.get(i) {
        None => Ok(false),
        Some(Value::Symbol(v)) if matches!(v.as_str(), "input" | "output") => Ok(v == "input"),
        _ => Err("expected input/output"),
    };
    if op == "signalatfreq" {
        let freq = if args.is_empty() { -1.0 } else { n(&args, 0)? };
        if args.len() > 1 {
            return Err("signalAtFreq expects one optional frequency".into());
        }
        if freq < 0.0 {
            return Ok(first);
        }
        fn closest(mut w: Trace, f: f64) -> Trace {
            let i = w.x.partition_point(|&x| x < f);
            let i = if i == 0 {
                0
            } else if i == w.x.len() || f - w.x[i - 1] <= w.x[i] - f {
                i - 1
            } else {
                i
            };
            w.x = vec![w.x[i]].into();
            w.y = vec![w.y[i]].into();
            w
        }
        return Ok(match first {
            Value::Wave(w) => Value::Wave(closest(w, freq)),
            Value::ComplexWave(r, i) => Value::ComplexWave(closest(r, freq), closest(i, freq)),
            _ => return Err("signalAtFreq needs a waveform".into()),
        });
    }
    if matches!(op, "gain_m" | "phase_m") {
        let mut base = if args.is_empty() {
            -180.0
        } else {
            n(&args, 0)?
        };
        if args.len() > 1 {
            return Err("expected one optional phase reference".into());
        }
        if op == "gain_m" {
            base = if base == 0.0 { 0.0 } else { -180.0 };
        }
        let (re, im) = match first {
            Value::Wave(w) => (w, None),
            Value::ComplexWave(r, i) => (r, Some(i)),
            _ => return Err("loop margin needs a waveform".into()),
        };
        let mut previous: Option<(f64, f64)> = None;
        for (i, &r) in re.y.iter().enumerate() {
            let z = Complex64::new(r, im.as_ref().map_or(0.0, |w| w.y[i]));
            let m = z.norm();
            if !m.is_finite() || m == 0.0 {
                previous = None;
                continue;
            }
            let mut phase = z.arg().to_degrees();
            if let Some((old, old_phase)) = previous {
                let d = phase - old_phase;
                phase = old_phase + d - (d / 360.0).round_ties_even() * 360.0;
                let (a, b, level) = if op == "phase_m" {
                    (old, m, 1.0)
                } else {
                    (old_phase, phase, base)
                };
                if a < level && level <= b || a > level && level >= b {
                    let f = (level - a) / (b - a);
                    return Ok(Value::Real(if op == "phase_m" {
                        old_phase + f * (phase - old_phase) - base
                    } else {
                        -20.0 * (old + f * (m - old)).log10()
                    }));
                }
            }
            previous = Some((m, phase));
        }
        return Err("no phase or gain crossing".into());
    }
    let w = real(first)?;
    let v = match op {
        "get_harmonic_freq" if args.len() == 1 => {
            let i = n(&args, 0)?;
            if i < 0.0 || i >= w.x.len() as f64 {
                return Err("harmonic index out of range".into());
            }
            w.x[i as usize]
        }
        "dbcp" if (2..=3).contains(&args.len()) => {
            let loss = n(&args, 0)?;
            let anchor = n(&args, 1)?;
            let is_input = input(&args, 2)?;
            let output = w.at(anchor);
            if output <= 0.0 || anchor <= 0.0 {
                return Err("compression anchor must have positive input/output".into());
            }
            let gain = output.log10() - anchor.log10();
            let mut prev: Option<(f64, f64, f64)> = None;
            let mut found = None;
            for (&x, &y) in w.x.iter().zip(w.y.iter()) {
                if x <= 0.0 || y <= 0.0 {
                    prev = None;
                    continue;
                }
                let (lx, ly) = (x.log10(), y.log10());
                let delta = 10.0 * (gain + lx - ly) - loss;
                if delta == 0.0 {
                    found = Some(if is_input { x } else { y });
                    break;
                }
                if let Some((px, py, d)) = prev {
                    if d * delta < 0.0 {
                        let f = -d / (delta - d);
                        found = Some(10_f64.powf(if is_input {
                            px + f * (lx - px)
                        } else {
                            py + f * (ly - py)
                        }));
                        break;
                    }
                }
                prev = Some((lx, ly, delta));
            }
            found.ok_or("no matching compression point")?
        }
        "ipn" if (3..=4).contains(&args.len()) => {
            let other = real(args.remove(0))?;
            let order = n(&args, 0)?;
            let anchor = n(&args, 1)?;
            if w.unit != other.unit
                || order.fract() != 0.0
                || order < 0.0
                || order == 1.0
                || anchor <= 0.0
            {
                return Err("invalid intercept parameters".into());
            }
            let y = w.at(anchor);
            let z = other.at(anchor);
            if y <= 0.0 || z <= 0.0 {
                return Err("intercept requires positive levels".into());
            }
            let scale = ((y.ln() - z.ln()) / (order - 1.0)).exp();
            scale * if input(&args, 2)? { anchor } else { y }
        }
        "snr_f" if args.len() == 4 => {
            let (a, b, c, d) = (n(&args, 0)?, n(&args, 1)?, n(&args, 2)?, n(&args, 3)?);
            if a > b || c > d {
                return Err("band endpoints must be ordered".into());
            }
            let mut signal: Vec<f64> = vec![];
            let mut noise = vec![];
            for (&x, &y) in w.x.iter().zip(w.y.iter()) {
                if a <= x && x <= b {
                    signal.push(y.abs());
                } else if c <= x && x <= d {
                    noise.push(y.abs());
                }
            }
            let energy = |v: &[f64]| {
                let peak = v.iter().copied().fold(0.0, f64::max);
                if peak == 0.0 {
                    return Err("band has no nonzero power");
                }
                Ok(20.0 * peak.log10()
                    + 10.0 * v.iter().map(|y| (y / peak).powi(2)).sum::<f64>().log10())
            };
            energy(&signal)? - energy(&noise)?
        }
        _ => return Err(format!("invalid arguments to {op}")),
    };
    Ok(Value::Real(v))
}
