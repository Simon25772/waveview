//! Waveform Fourier transforms and Welch spectral density on a uniform interpolation grid.
use super::{complex, Calc, Trace, Value};
use rustfft::{num_complex::Complex64, FftPlanner};
use std::f64::consts::{PI, TAU};

fn real_arg(args: &[Value], index: usize, default: Option<f64>) -> Result<f64, String> {
    match args.get(index) {
        Some(Value::Real(v)) if v.is_finite() => Ok(*v),
        None => default.ok_or_else(|| format!("missing spectral argument {}", index + 1)),
        _ => Err("expected finite numeric spectral parameter".into()),
    }
}
fn text_arg<'a>(args: &'a [Value], index: usize, default: &'a str) -> Result<&'a str, String> {
    match args.get(index) {
        Some(Value::Symbol(n)) => Ok(n),
        None => Ok(default),
        _ => Err("expected spectral option name".into()),
    }
}
fn count(v: f64, min: usize, max: usize) -> Result<usize, String> {
    if v.fract() == 0.0 && v >= min as f64 && v <= max as f64 {
        Ok(v as usize)
    } else {
        Err("invalid spectral sample count".into())
    }
}
fn i0(x: f64) -> f64 {
    let (mut sum, mut term, mut k) = (1.0, 1.0, 1.0);
    while term > sum * 1e-16 {
        term *= (x / (2.0 * k)).powi(2);
        sum += term;
        k += 1.0;
    }
    sum
}
fn weights(n: usize, window: &str, periodic: bool, alpha: f64) -> Result<Vec<f64>, String> {
    if matches!(window, "rectangle" | "rectangular") {
        return Ok(vec![1.0; n]);
    }
    if !(0.0..=20.0).contains(&alpha) {
        return Err("window alpha must be 0 through 20".into());
    }
    let even = n & !1;
    let length = even as f64 + f64::from(periodic);
    let mut result = Vec::with_capacity(n);
    let bessel = i0(PI * alpha);
    for i in 0..even {
        let p = i as f64 / (length - 1.0);
        let theta = TAU * p;
        result.push(match window {
            "hann" | "hanning" => 0.5 - 0.5 * theta.cos(),
            "hamming" => 0.54 - 0.46 * theta.cos(),
            "blackman" => 0.42323 - 0.49755 * theta.cos() + 0.07922 * (2.0 * theta).cos(),
            "blkharris" | "blackharris" => {
                0.35875 - 0.48829 * theta.cos() + 0.14128 * (2.0 * theta).cos()
                    - 0.01168 * (3.0 * theta).cos()
            }
            "parzen" => {
                let x = (2.0 * i as f64 / even as f64 - 1.0).abs();
                if x > 0.5 {
                    2.0 * (1.0 - x).powi(3)
                } else {
                    1.0 - 6.0 * x * x + 6.0 * x.powi(3)
                }
            }
            "gaussian" | "kaiser" | "kaiserbessel" => {
                let d = if window == "kaiser" {
                    (i as f64 - (even / 2) as f64).abs()
                } else {
                    (i as f64 - (even - 1) as f64 / 2.0).abs() - 0.5
                };
                let x = 2.0 * d / even as f64;
                if window == "gaussian" {
                    (-0.5 * (alpha * x / 2.0).powi(2)).exp()
                } else {
                    i0(PI * alpha * (1.0 - x * x).max(0.0).sqrt()) / bessel
                }
            }
            "bartlett" => 1.0 - (2.0 * p - 1.0).abs(),
            "welch" => 1.0 - ((2.0 * i as f64 - length + 1.0) / (length + 1.0)).powi(2),
            _ => return Err(format!("unknown spectral window {window}")),
        })
    }
    if n > even {
        result.push(1.0);
    }
    Ok(result)
}
struct Input<'a> {
    re: Trace<'a>,
    im: Option<Trace<'a>>,
}
impl<'a> Input<'a> {
    fn new(w: Value<'a>) -> Result<Self, String> {
        match w {
            Value::Wave(re) => Ok(Self { re, im: None }),
            Value::ComplexWave(re, im) => Ok(Self { re, im: Some(im) }),
            _ => Err("spectrum requires a waveform".into()),
        }
    }
    fn value(&self, i: usize) -> Complex64 {
        Complex64::new(self.re.y[i], self.im.as_ref().map_or(0.0, |w| w.y[i]))
    }
    fn at(&self, x: f64, polar: bool) -> Complex64 {
        if !polar {
            return Complex64::new(self.re.at(x), self.im.as_ref().map_or(0.0, |w| w.at(x)));
        }
        let times = &self.re.x;
        let i = times.partition_point(|&t| t <= x).saturating_sub(1);
        let a = self.value(i);
        if times[i] == x || i + 1 == times.len() {
            return a;
        }
        let b = self.value(i + 1);
        let p = (x - times[i]) / (times[i + 1] - times[i]);
        let d = (b.arg() - a.arg() + PI).rem_euclid(TAU) - PI;
        Complex64::from_polar(a.norm() + (b.norm() - a.norm()) * p, a.arg() + p * d)
    }
    fn sample(
        &self,
        from: f64,
        to: f64,
        n: usize,
        polar: bool,
    ) -> Result<(Vec<Complex64>, f64), String> {
        let lo = self.re.x[0];
        let hi = *self.re.x.last().unwrap();
        let a = if (from - lo).abs() <= lo.abs() * 4e-15 {
            lo
        } else {
            from
        };
        let b = if (to - hi).abs() <= hi.abs() * 4e-15 {
            hi
        } else {
            to
        };
        if self.re.unit != "s" || a < lo || b > hi || a >= b {
            return Err("invalid time range for spectrum".into());
        }
        let mut data = Vec::with_capacity(n);
        for i in 0..n {
            let z = self.at(a + (b - a) * i as f64 / n as f64, polar);
            if !z.is_finite() {
                return Err("unknown sample in spectrum".into());
            }
            data.push(z);
        }
        Ok((data, b - a))
    }
}
fn from_real<'a>(x: Vec<f64>, y: Vec<f64>, unit: &'static str) -> Value<'a> {
    Value::Wave(Trace {
        x: x.into(),
        y: y.into(),
        unit,
    })
}
fn from_complex<'a>(x: Vec<f64>, y: Vec<Complex64>, unit: &'static str) -> Value<'a> {
    let re = Trace {
        x: x.clone().into(),
        y: y.iter().map(|z| z.re).collect::<Vec<_>>().into(),
        unit,
    };
    let im = Trace {
        x: x.into(),
        y: y.iter().map(|z| z.im).collect::<Vec<_>>().into(),
        unit,
    };
    Value::ComplexWave(re, im)
}
pub(super) fn apply<'a>(op: &str, mut first: Value<'a>, mut args: Vec<Value<'a>>) -> Calc<'a> {
    let bb = matches!(op, "dftbb" | "psdbb");
    if bb {
        if args.is_empty() {
            return Err("baseband requires I and Q inputs".into());
        }
        first = complex(first, args.remove(0))?;
    }
    let w = Input::new(first)?;
    if matches!(op, "ift" | "foureval") {
        return inverse(op, w, &args);
    }
    let from = real_arg(&args, 0, None)?;
    let to = real_arg(&args, 1, None)?;
    let mut n = count(real_arg(&args, 2, None)?, 2, 262144)?;
    let window = text_arg(&args, 3, "rectangle")?;
    let density = matches!(op, "psd" | "psdbb");
    let alpha = real_arg(&args, 4, Some(if density { 1.0 } else { 3.0 }))?;
    if density {
        if args.len() > 9 {
            return Err("too many PSD arguments".into());
        }
        let len = count(real_arg(&args, 5, Some(256.0))?, 2, 262144)?.next_power_of_two();
        n = n.max(len);
        let trend = text_arg(&args, 6, "none")?;
        let win = weights(len, window, true, alpha)?;
        let gain = gain(
            text_arg(&args, 7, "none")?,
            &win,
            real_arg(&args, 8, Some(0.0))?,
        )?;
        let (data, duration) = w.sample(from, to, n, false)?;
        if !bb && data.iter().any(|z| z.im != 0.0) {
            return Err("use psdbb for complex inputs".into());
        }
        let bins = if bb {
            1 - (len as i32) / 2..len as i32 / 2
        } else {
            0..len as i32 / 2
        };
        let mut power = vec![0.0; bins.len()];
        let mut segments = 0usize;
        let center = (len - 1) as f64 * 0.5;
        let fft = FftPlanner::<f64>::new().plan_fft_forward(len);
        for start in (0..=n - len).step_by(len / 2) {
            let mut buf = data[start..start + len].to_vec();
            let mean = if trend == "none" {
                Complex64::default()
            } else {
                buf.iter().sum::<Complex64>() / len as f64
            };
            let slope = if trend == "linear" {
                buf.iter()
                    .enumerate()
                    .map(|(j, v)| *v * (j as f64 - center))
                    .sum::<Complex64>()
                    / (len as f64 * ((len as f64).powi(2) - 1.0) / 12.0)
            } else {
                Complex64::default()
            };
            for (j, v) in buf.iter_mut().enumerate() {
                *v = (*v - mean - slope * (j as f64 - center)) * win[j];
            }
            fft.process(&mut buf);
            for (p, k) in power.iter_mut().zip(bins.clone()) {
                *p += buf[k.rem_euclid(len as i32) as usize].norm_sqr()
                    * if bb || k == 0 { 1.0 } else { 2.0 };
            }
            segments += 1;
        }
        if !matches!(trend, "none" | "mean" | "linear") {
            return Err("unknown detrending option".into());
        }
        let scale = duration
            / n as f64
            / (segments as f64 * win.iter().map(|a| a * a).sum::<f64>() * gain * gain);
        for v in &mut power {
            *v *= scale;
        }
        return Ok(from_real(
            bins.map(|k| k as f64 * n as f64 / (len as f64 * duration))
                .collect(),
            power,
            "Hz",
        ));
    }
    if args.len() > 13 || op == "fft" && !n.is_power_of_two() {
        return Err("FFT needs a power-of-two length; use dft for arbitrary lengths".into());
    }
    let norm = text_arg(&args, 5, "none")?;
    let reference = real_arg(&args, 6, Some(1.0))?;
    let suppress = boolean(&args, 7)?;
    let dual = boolean(&args, 8)?;
    let sampling = text_arg(&args, 12, "symmetric")?;
    if !matches!(sampling, "symmetric" | "periodic") {
        return Err("unknown window sampling option".into());
    }
    let win = weights(n, window, sampling == "periodic", alpha)?;
    let gain = gain(
        text_arg(&args, 9, "none")?,
        &win,
        real_arg(&args, 10, Some(0.0))?,
    )?;
    let span = real_arg(&args, 11, Some(1.0))?;
    if span <= 0.0 {
        return Err("full scale must be positive".into());
    }
    let (mut data, duration) = w.sample(from, to, n, w.im.is_some() && !bb)?;
    if op == "dft" && !n.is_power_of_two() && w.im.is_some() {
        for z in &mut data {
            z.im = 0.0;
        }
    }
    let mean = if suppress {
        data.iter().sum::<Complex64>() / n as f64
    } else {
        Complex64::default()
    };
    for (z, a) in data.iter_mut().zip(&win) {
        *z = (*z - mean) / span * *a;
    }
    FftPlanner::new().plan_fft_forward(n).process(&mut data);
    let bins = if dual {
        1 - (n as i32 + 1) / 2..n as i32 / 2
    } else {
        0..if bb { n as i32 } else { n as i32 / 2 }
    };
    let mut values: Vec<_> = bins
        .clone()
        .map(|k| {
            data[k.rem_euclid(n as i32) as usize]
                * (if dual || bb || k == 0 { 1.0 } else { 2.0 } / (n as f64 * gain))
        })
        .collect();
    let divisor = match norm {
        "none" => 1.0,
        "normalized" => values.iter().map(|z| z.norm()).fold(0.0, f64::max),
        "user-defined" => reference,
        _ => return Err("unknown normalization".into()),
    };
    if divisor <= 0.0 {
        return Err("normalization reference must be positive".into());
    }
    for z in &mut values {
        *z /= divisor;
    }
    Ok(from_complex(
        bins.map(|k| k as f64 / duration).collect(),
        values,
        "Hz",
    ))
}
fn gain(mode: &str, win: &[f64], factor: f64) -> Result<f64, String> {
    let v = match mode {
        "none" => 1.0,
        "default" => win.iter().sum::<f64>() / win.len() as f64,
        "magnitude" => factor,
        _ => return Err("unknown gain correction".into()),
    };
    if v > 0.0 {
        Ok(v)
    } else {
        Err("coherent gain must be positive".into())
    }
}
fn boolean(args: &[Value], i: usize) -> Result<bool, String> {
    match args.get(i) {
        None | Some(Value::Real(0.0)) => Ok(false),
        Some(Value::Real(1.0)) => Ok(true),
        Some(Value::Symbol(v)) if v == "true" || v == "false" => Ok(v == "true"),
        _ => Err("expected boolean".into()),
    }
}
fn inverse<'a>(op: &str, w: Input, args: &[Value]) -> Calc<'a> {
    if w.re.unit != "Hz" {
        return Err("inverse transforms require frequency input".into());
    }
    let start = real_arg(args, 0, None)?;
    let end = real_arg(args, 1, None)?;
    if op == "ift" {
        let harm = count(end, 0, 131072)?;
        if start <= 0.0 || args.len() != 2 {
            return Err("expected positive fundamental and harmonic count".into());
        }
        let n = (2 * harm).max(4).next_power_of_two();
        let mut buf = vec![Complex64::default(); n];
        let hi = *w.re.x.last().unwrap();
        for k in 0..(harm + 1).min(n / 2) {
            let f = k as f64 * start;
            if f > hi * (1.0 + 1e-14) {
                break;
            }
            let z = w.at(f.min(hi), true);
            if k == 0 {
                buf[0].re = z.re;
            } else {
                buf[k] = z.conj() / 2.0;
                buf[n - k] = z / 2.0;
            }
        }
        FftPlanner::new().plan_fft_forward(n).process(&mut buf);
        return Ok(from_real(
            (0..n).map(|i| i as f64 / (n as f64 * start)).collect(),
            buf.iter().map(|z| z.re).collect(),
            "s",
        ));
    }
    let step = real_arg(args, 2, None)?;
    let bb = boolean(args, 3)?;
    if args.len() > 4 {
        return Err("too many inverse series arguments".into());
    }
    let (x, y) = series(w, start, end, step, bb)?;
    Ok(from_real(x, y, "s"))
}

pub(in crate::ace) fn time_domain(
    source: Value<'_>,
    start: f64,
    end: f64,
    step: f64,
) -> Result<(Vec<f64>, Vec<f64>), String> {
    let w = Input::new(source)?;
    if w.im.is_none() {
        return Err("time-domain conversion requires a complex spectrum".into());
    }
    series(w, start, end, step, false)
}

fn series(
    w: Input,
    start: f64,
    end: f64,
    step: f64,
    bb: bool,
) -> Result<(Vec<f64>, Vec<f64>), String> {
    if end < start || step <= 0.0 {
        return Err("invalid inverse series range".into());
    }
    let n = count(((end - start) / step).floor() + 1.0, 1, 1_000_001)?;
    if n * w.re.x.len() > 30_000_000 {
        return Err("Fourier series exceeds 30 million evaluations; increase the step".into());
    }
    let mut x: Vec<_> = (0..n).map(|i| start + i as f64 * step).collect();
    let last = x.last_mut().unwrap();
    if (*last - end).abs() <= end.abs() * 1e-14 {
        *last = end;
    } else if *last < end {
        x.push(end);
    }
    let y = x
        .iter()
        .map(|&t| {
            let z =
                w.re.x
                    .iter()
                    .enumerate()
                    .map(|(i, f)| w.value(i) * Complex64::from_polar(1.0, TAU * f * t))
                    .sum::<Complex64>();
            if bb {
                z.norm()
            } else {
                z.re
            }
        })
        .collect();
    Ok((x, y))
}
