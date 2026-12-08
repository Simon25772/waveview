//! A real-valued trace and scalar calculator. Expressions borrow source samples until an operation writes them.
mod advanced;
pub(super) mod catalog_eye;
mod converter;
mod curves;
pub(super) mod digital;
mod power;
mod radio;
mod spectral;
pub(super) use spectral::time_domain;
mod sweep;
mod timing;
use super::{number, Wave};
use crate::analysis;
use std::borrow::Cow;

#[derive(Clone)]
pub(super) struct Trace<'a> {
    pub x: Cow<'a, [f64]>,
    pub y: Cow<'a, [f64]>,
    pub unit: &'a str,
}
#[derive(Default, Clone)]
pub(super) struct Attributes {
    pub point_ids: Option<Vec<f64>>,
    pub carrier: Option<f64>,
}
#[derive(Clone)]
pub(super) enum Value<'a> {
    Eye(std::rc::Rc<catalog_eye::CatalogEye>),
    Real(f64),
    Complex(f64, f64),
    ComplexWave(Trace<'a>, Trace<'a>),
    Symbol(String),
    Missing,
    Family(Vec<(Vec<(String, f64)>, Self)>),
    Logic(digital::Logic<'a>),
    Wave(Trace<'a>),
    Annotated(Trace<'a>, Attributes),
}
type Calc<'a> = Result<Value<'a>, String>;

impl<'a> Trace<'a> {
    pub fn from_wave(w: &'a Wave) -> Result<Self, String> {
        let y = w.analog().ok_or("equations require analog input")?;
        Self::from_samples(w.x(), y, &w.unit)
    }
    pub fn from_samples(xs: &'a [f64], y: &'a [f64], axis: &'a str) -> Result<Self, String> {
        if y.is_empty() || y.len() != xs.len() {
            return Err("waveform needs matching nonempty x and y arrays".into());
        }
        let factor = analysis::scale(axis);
        let x = if factor == 1.0 {
            Cow::Borrowed(xs)
        } else {
            Cow::Owned(xs.iter().map(|t| t * factor).collect())
        };
        let unit = match axis {
            "s" | "ms" | "us" | "µs" | "μs" | "ns" | "ps" | "fs" | "as" => "s",
            "Hz" | "kHz" | "MHz" | "GHz" | "THz" => "Hz",
            unit => unit,
        };
        Ok(Self {
            x,
            y: Cow::Borrowed(y),
            unit,
        })
    }

    fn at(&self, x: f64) -> f64 {
        analysis::interpolate(&self.x, &self.y, x).unwrap_or(f64::NAN)
    }

    fn crop(self, a: f64, b: f64) -> Result<Self, String> {
        let a = a.max(self.x[0]);
        let b = b.min(*self.x.last().unwrap());
        if a > b {
            return Err("range has no waveform samples".into());
        }
        let first = self.x.partition_point(|&x| x <= a);
        let end = self.x.partition_point(|&x| x <= b);
        let mut x = vec![a];
        let mut y = vec![self.at(a)];
        x.extend_from_slice(&self.x[first..end]);
        y.extend_from_slice(&self.y[first..end]);
        if x.last() != Some(&b) {
            x.push(b);
            y.push(self.at(b));
        }
        Ok(Self {
            x: x.into(),
            y: y.into(),
            unit: self.unit,
        })
    }
    fn map(mut self, f: impl Fn(f64) -> f64) -> Self {
        self.y.to_mut().iter_mut().for_each(|y| *y = f(*y));
        self
    }
}

impl<'a> Value<'a> {
    fn plain(self) -> Self {
        match self {
            Self::Annotated(w, _) => Self::Wave(w),
            other => other,
        }
    }
    fn scalar(self) -> Result<f64, String> {
        match self {
            Self::Real(x) => Ok(x),
            _ => Err("expected a real scalar".into()),
        }
    }
    fn map(self, f: impl Fn(f64) -> f64) -> Calc<'a> {
        match self.plain() {
            Self::Real(x) => Ok(Self::Real(f(x))),
            Self::Wave(w) => Ok(Self::Wave(w.map(f))),
            _ => Err("function expects a real argument".into()),
        }
    }
    fn zip(self, rhs: Self, f: impl Fn(f64, f64) -> f64) -> Calc<'a> {
        match (self.plain(), rhs.plain()) {
            (Self::Real(a), b) => b.map(|y| f(a, y)),
            (a, Self::Real(b)) => a.map(|x| f(x, b)),
            (Self::Wave(mut a), Self::Wave(b)) => {
                if a.unit != b.unit {
                    return Err("waveforms use different x-axis units".into());
                }
                if a.x.as_ptr() == b.x.as_ptr() && a.x.len() == b.x.len() || a.x == b.x {
                    for (v, &other) in a.y.to_mut().iter_mut().zip(b.y.iter()) {
                        *v = f(*v, other);
                    }
                    return Ok(Self::Wave(a));
                }
                // Merge both grids in order. Preserve the left and right values at vertical transitions.
                let (mut i, mut j) = (0, 0);
                let mut x = Vec::new();
                let mut y = Vec::new();
                while i < a.x.len() || j < b.x.len() {
                    let t =
                        a.x.get(i)
                            .unwrap_or(&f64::INFINITY)
                            .min(*b.x.get(j).unwrap_or(&f64::INFINITY));
                    if !t.is_finite() {
                        return Err("nonfinite waveform coordinate".into());
                    }
                    let (begin_a, begin_b) = (i, j);
                    while i < a.x.len() && a.x[i] == t {
                        i += 1;
                    }
                    while j < b.x.len() && b.x[j] == t {
                        j += 1;
                    }
                    let sides = |w: &Trace, begin: usize, end: usize| {
                        if begin < end {
                            (w.y[begin], w.y[end - 1])
                        } else if begin == 0 {
                            (w.y[0], w.y[0])
                        } else if begin == w.x.len() {
                            let v = w.y[begin - 1];
                            (v, v)
                        } else {
                            let p = begin - 1;
                            let v = w.y[p]
                                + (t - w.x[p]) / (w.x[begin] - w.x[p]) * (w.y[begin] - w.y[p]);
                            (v, v)
                        }
                    };
                    let va = sides(&a, begin_a, i);
                    let vb = sides(&b, begin_b, j);
                    if i - begin_a > 1 || j - begin_b > 1 {
                        x.push(t);
                        y.push(f(va.0, vb.0));
                    }
                    x.push(t);
                    y.push(f(va.1, vb.1));
                }
                Ok(Self::Wave(Trace {
                    x: x.into(),
                    y: y.into(),
                    unit: a.unit,
                }))
            }
            _ => Err("binary operation expects real inputs".into()),
        }
    }
}

fn complex<'a>(real: Value<'a>, imag: Value<'a>) -> Calc<'a> {
    if let (Value::Real(r), Value::Real(i)) = (&real, &imag) {
        return Ok(Value::Complex(*r, *i));
    }
    let r = real.clone().zip(imag.clone(), |r, _| r)?;
    let i = real.zip(imag, |_, i| i)?;
    if let (Value::Wave(r), Value::Wave(i)) = (r, i) {
        Ok(Value::ComplexWave(r, i))
    } else {
        Err("complex requires real-valued components".into())
    }
}
fn quadratures<'a>(v: Value<'a>) -> (Value<'a>, Value<'a>) {
    match v {
        Value::Complex(r, i) => (Value::Real(r), Value::Real(i)),
        Value::ComplexWave(r, i) => (Value::Wave(r), Value::Wave(i)),
        real => (real, Value::Real(0.0)),
    }
}
fn dot<'a>(a: Value<'a>, b: Value<'a>) -> Calc<'a> {
    let (ar, ai) = quadratures(a);
    let (br, bi) = quadratures(b);
    binary("+", binary("*", ar, br)?, binary("*", ai, bi)?)
}
fn binary<'a>(op: &str, l: Value<'a>, r: Value<'a>) -> Calc<'a> {
    if let Value::Family(rows) = l {
        let mut out = Vec::new();
        for (p, x) in rows {
            let y = if let Value::Family(f) = &r {
                f.iter()
                    .find(|(k, _)| *k == p)
                    .ok_or("sweep conditions differ")?
                    .1
                    .clone()
            } else {
                r.clone()
            };
            out.push((p, binary(op, x, y)?));
        }
        return Ok(Value::Family(out));
    }
    if let Value::Family(rows) = r {
        return Ok(Value::Family(
            rows.into_iter()
                .map(|(p, y)| Ok((p, binary(op, l.clone(), y)?)))
                .collect::<Result<Vec<_>, String>>()?,
        ));
    }

    if matches!(l, Value::Complex(..) | Value::ComplexWave(..))
        || matches!(r, Value::Complex(..) | Value::ComplexWave(..))
    {
        let (a, b) = quadratures(l);
        let (c, d) = quadratures(r);
        return match op {
            "+" | "-" => complex(binary(op, a, c)?, binary(op, b, d)?),
            "*" | "/" => {
                let ac = binary("*", a.clone(), c.clone())?;
                let bd = binary("*", b.clone(), d.clone())?;
                let ad = binary("*", a, d.clone())?;
                let bc = binary("*", b, c.clone())?;
                if op == "*" {
                    complex(binary("-", ac, bd)?, binary("+", ad, bc)?)
                } else {
                    let denom =
                        binary("+", binary("*", c.clone(), c)?, binary("*", d.clone(), d)?)?;
                    complex(
                        binary("/", binary("+", ac, bd)?, denom.clone())?,
                        binary("/", binary("-", bc, ad)?, denom)?,
                    )
                }
            }
            _ => Err(format!("{op} is undefined for complex inputs")),
        };
    }
    let f: fn(f64, f64) -> f64 = match op {
        "+" => |a, b| a + b,
        "-" => |a, b| a - b,
        "*" => |a, b| a * b,
        "/" => |a, b| a / b,
        "%" => |a, b| a % b,
        "^" | "**" | "pwr" => f64::powf,
        "<" => |a, b| (a < b) as u8 as f64,
        ">" => |a, b| (a > b) as u8 as f64,
        "<=" => |a, b| (a <= b) as u8 as f64,
        ">=" => |a, b| (a >= b) as u8 as f64,
        "==" => |a, b| (a == b) as u8 as f64,
        "!=" => |a, b| (a != b) as u8 as f64,
        "min" => f64::min,
        "max" => f64::max,
        "atan2" => f64::atan2,
        _ => return Err(format!("unknown operator {op}")),
    };
    l.zip(r, f)
}

fn function<'a>(op: &str, mut args: Vec<Value<'a>>) -> Calc<'a> {
    if args.is_empty() {
        return Err(format!("{op} needs arguments"));
    }
    let first = args.remove(0);
    if catalog_eye::supports(op) {
        return catalog_eye::apply(op, first.plain(), args);
    }
    if matches!(op, "dbc2v2" | "v2todbc") {
        if !args.is_empty() {
            return Err("carrier normalization takes a single waveform".into());
        }
        let Value::Annotated(w, attr) = first else {
            return Err("source lacks a positive carrier magnitude".into());
        };
        let carrier = attr
            .carrier
            .ok_or("source lacks a positive carrier magnitude")?;
        let db = 20. * carrier.log10();
        if op == "v2todbc" && w.y.iter().any(|&y| y < 0.) {
            return Err("squared voltage spectrum contains negative values".into());
        }
        return Ok(Value::Wave(w.map(|v| {
            if op == "dbc2v2" {
                10f64.powf((v + db) / 10.)
            } else {
                10. * v.log10() - db
            }
        })));
    }
    let a = first.plain();
    for v in &mut args {
        if matches!(v, Value::Annotated(..)) {
            *v = std::mem::replace(v, Value::Missing).plain();
        }
    }
    if let Value::Family(rows) = a {
        if matches!(op, "improd" | "get_harmonic_freq" | "signalatfreq") {
            return advanced::harmonic::project(op, rows, args);
        }
        return sweep::apply(op, rows, args);
    }
    if analysis::rf::circles::is_direct(op) {
        return radio::direct(op, a, args);
    }
    if advanced::supports(op) {
        return advanced::call(op, a, args);
    }
    if timing::supports(op) {
        return timing::apply(op, a, args);
    }
    if matches!(op, "a2d" | "d2a" | "create_bus") {
        return digital::apply(op, a, args);
    }
    if matches!(
        op,
        "dbcp" | "ipn" | "snr_f" | "get_harmonic_freq" | "signalatfreq" | "gain_m" | "phase_m"
    ) {
        return power::apply(op, a, args);
    }
    if matches!(op, "snr" | "sfdr" | "thd" | "sndr" | "enb" | "dnl" | "inl") {
        return converter::apply(op, a, args);
    }
    if curves::supports(op) {
        return curves::apply(op, a, args);
    }
    if matches!(
        op,
        "fft" | "dft" | "dftbb" | "psd" | "psdbb" | "ift" | "foureval"
    ) {
        return spectral::apply(op, a, args);
    }
    match (op, args.len()) {
        ("spectralpower", 1) => return dot(a, args.remove(0))?.map(|v| v * 0.5),
        ("spowerdiffvi", 3) => {
            let b = args.remove(0);
            let c = args.remove(0);
            let d = args.remove(0);
            return dot(binary("-", a, b)?, binary("-", c, d)?)?.map(|v| v * 0.5);
        }
        ("spowerdiffvr", 2) => {
            let v = binary("-", a, args.remove(0))?;
            let r = args.remove(0).scalar()?;
            if r <= 0.0 {
                return Err("expected positive resistance".into());
            }
            return dot(v.clone(), v)?.map(|x| x * 0.5 / r);
        }
        _ => {}
    }
    if op == "min" || op == "max" {
        if args.is_empty() {
            return Err(format!("{op} needs at least two arguments"));
        }
        return args.into_iter().try_fold(a, |v, next| binary(op, v, next));
    }
    if matches!(op, "pwr" | "atan2") && args.len() == 1 {
        return binary(op, a, args.remove(0));
    }
    if op == "complex" && args.len() == 1 {
        return complex(a, args.remove(0));
    }
    if let Value::ComplexWave(r, i) = a {
        let r = Value::Wave(r);
        let i = Value::Wave(i);
        return match op {
            "real" if args.is_empty() => Ok(r),
            "imag" if args.is_empty() => Ok(i),
            "phase" if args.is_empty() => i.zip(r, |i, r| i.atan2(r).to_degrees()),
            "conjugate" if args.is_empty() => complex(r, i.map(|v| -v)?),
            "abs" | "mag" if args.is_empty() => r.zip(i, f64::hypot),
            "mean" | "ymax" | "ymin" | "integ" | "rms" | "rmsval" | "peak2peak" => {
                args.insert(0, r.zip(i, f64::hypot)?);
                function(op, args)
            }
            _ => Err(format!("{op} on a complex waveform is unavailable")),
        };
    }
    if args.is_empty() {
        if let Value::Complex(r, i) = a {
            return Ok(match op {
                "abs" | "mag" => Value::Real(r.hypot(i)),
                "real" => Value::Real(r),
                "imag" => Value::Real(i),
                "phase" => Value::Real(i.atan2(r).to_degrees()),
                "conjugate" => Value::Complex(r, -i),
                _ => return Err(format!("{op} expects a real input")),
            });
        }
        let f: fn(f64) -> f64 = match op {
            "abs" | "mag" => f64::abs,
            "sin" => f64::sin,
            "cos" => f64::cos,
            "tan" => f64::tan,
            "asin" => f64::asin,
            "acos" => f64::acos,
            "atan" => f64::atan,
            "sinh" => f64::sinh,
            "cosh" => f64::cosh,
            "tanh" => f64::tanh,
            "asinh" => f64::asinh,
            "acosh" => f64::acosh,
            "atanh" => f64::atanh,
            "exp" => f64::exp,
            "log" | "ln" => f64::ln,
            "log10" => f64::log10,
            "sqrt" => f64::sqrt,
            "floor" => f64::floor,
            "ceil" => f64::ceil,
            "round" => f64::round_ties_even,
            "int" => f64::trunc,
            "sgn" => |x| if x == 0.0 { 0.0 } else { x.signum() },
            "db" => |x| 20.0 * x.abs().log10(),
            "db10" => |x| 10.0 * x.log10(),
            "db20" => |x| 20.0 * x.log10(),
            "dbm" => |x| 30.0 + 10.0 * x.log10(),
            "real" | "conjugate" => return Ok(a),
            "imag" => |_| 0.0,
            "phase" => |x| 0.0_f64.atan2(x).to_degrees(),
            _ => return wave_function(op, a, &[]),
        };
        return a.map(f);
    }
    let params = args
        .into_iter()
        .map(Value::scalar)
        .collect::<Result<Vec<_>, _>>()?;
    wave_function(op, a, &params)
}

fn wave_function<'a>(op: &str, value: Value<'a>, params: &[f64]) -> Calc<'a> {
    let Value::Wave(mut w) = value else {
        return Err(format!("{op} needs a waveform"));
    };
    match (op, params) {
        ("yvalue", [t]) => return Ok(Value::Real(w.at(*t))),
        ("xval", []) => {
            w.y = w.x.clone();
            return Ok(Value::Wave(w));
        }
        ("flip", []) => {
            w.x.to_mut().reverse();
            for x in w.x.to_mut() {
                if *x != 0.0 {
                    *x = -*x;
                }
            }
            w.y.to_mut().reverse();
            return Ok(Value::Wave(w));
        }
        ("xscale", [scale]) if *scale > 0.0 => {
            w.x.to_mut().iter_mut().for_each(|x| *x *= scale);
            return Ok(Value::Wave(w));
        }
        ("xshift", [shift]) => {
            w.x.to_mut().iter_mut().for_each(|x| *x += shift);
            return Ok(Value::Wave(w));
        }
        ("sample", [start, step] | [start, step, _]) if *step > 0.0 => {
            let n = params
                .get(2)
                .copied()
                .unwrap_or_else(|| ((w.x.last().unwrap() - start) / step).floor() + 1.0);
            if !(1.0..=10_000_000.0).contains(&n) || n.fract() != 0.0 {
                return Err("invalid resample count".into());
            }
            let x: Vec<_> = (0..n as usize).map(|i| start + i as f64 * step).collect();
            let y = x.iter().map(|&t| w.at(t)).collect::<Vec<_>>();
            w.x = x.into();
            w.y = y.into();
            return Ok(Value::Wave(w));
        }
        ("root" | "cross", [level, index] | [level, index, _]) => {
            if index.fract() != 0.0 || *index == 0.0 {
                return Err("crossing index must be a nonzero integer".into());
            }
            let mut crossings = Vec::new();
            for (t, v) in w.x.windows(2).zip(w.y.windows(2)) {
                if v[0] < *level && *level <= v[1] || v[0] > *level && *level >= v[1] {
                    let x = t[0] + (t[1] - t[0]) * (level - v[0]) / (v[1] - v[0]);
                    if params
                        .get(2)
                        .is_none_or(|&limit| if *index > 0.0 { x >= limit } else { x <= limit })
                    {
                        crossings.push(x);
                    }
                }
            }
            let n = if *index > 0.0 {
                *index as usize - 1
            } else {
                crossings
                    .len()
                    .checked_sub((-index) as usize)
                    .ok_or("crossing not found")?
            };
            return Ok(Value::Real(*crossings.get(n).ok_or("crossing not found")?));
        }
        ("clip", [a, b]) => return Ok(Value::Wave(w.crop(*a, *b)?)),
        ("integral" | "average", []) => {
            let mut area = 0.0;
            let mut y = vec![if op == "average" { w.y[0] } else { 0.0 }];
            for i in 1..w.x.len() {
                area += (w.y[i] + w.y[i - 1]) * 0.5 * (w.x[i] - w.x[i - 1]);
                let span = w.x[i] - w.x[0];
                y.push(if op == "integral" {
                    area
                } else if span == 0.0 {
                    w.y[i]
                } else {
                    area / span
                });
            }
            w.y = y.into();
            return Ok(Value::Wave(w));
        }
        ("derivative", []) => {
            if w.x.len() < 2 {
                return Err("derivative needs two samples".into());
            }
            let slopes: Vec<_> =
                w.x.windows(2)
                    .zip(w.y.windows(2))
                    .map(|(t, v)| (v[1] - v[0]) / (t[1] - t[0]))
                    .collect();
            let mut y = vec![slopes[0]];
            y.extend(slopes.windows(2).map(|a| (a[0] + a[1]) * 0.5));
            y.push(*slopes.last().unwrap());
            w.y = y.into();
            return Ok(Value::Wave(w));
        }
        (_, []) => {}
        (_, [a, b]) => {
            w = w.crop(*a, *b)?;
            if op == "average" {
                return wave_function(op, Value::Wave(w), &[]);
            }
        }
        _ => return Err(format!("unsupported arguments to {op}")),
    }
    let lo = w.x[0];
    let hi = *w.x.last().unwrap();
    let n = w.y.len() as f64;
    let measured = match op {
        "xmin" => lo,
        "xmax" => hi,
        "mean" | "globalmean" | "rmsval" | "rms" | "integ" | "ymin" | "globalmin" | "minimum"
        | "ymax" | "globalmax" | "maximum" | "p2p" | "pk2pk" | "peak2peak" | "x_at_ymin"
        | "x_at_ymax" => {
            let m = analysis::statistics(&w.x, &w.y, lo, hi)?;
            match op {
                "mean" | "globalmean" => m.average,
                "rmsval" | "rms" => m.rms,
                "integ" => m.integral,
                "ymin" | "globalmin" | "minimum" => m.min,
                "ymax" | "globalmax" | "maximum" => m.max,
                "x_at_ymin" | "x_at_ymax" => {
                    let v = if op == "x_at_ymin" { m.min } else { m.max };
                    w.x[w
                        .y
                        .iter()
                        .position(|&y| y == v)
                        .ok_or("extreme not found")?]
                }
                _ => m.max - m.min,
            }
        }
        "variance" | "stddev" | "avgdev" => {
            let mean = w.y.iter().sum::<f64>() / n;
            let sum =
                w.y.iter()
                    .map(|v| {
                        if op == "avgdev" {
                            (v - mean).abs()
                        } else {
                            (v - mean).powi(2)
                        }
                    })
                    .sum::<f64>();
            let v = if n > 1.0 { sum / (n - 1.0) } else { 0.0 };
            if op == "stddev" {
                v.sqrt()
            } else {
                v
            }
        }
        "median_val" => {
            let ys = w.y.to_mut();
            ys.sort_by(f64::total_cmp);
            let mid = ys.len() / 2;
            if ys.len() % 2 == 1 {
                ys[mid]
            } else {
                (ys[mid - 1] + ys[mid]) * 0.5
            }
        }
        _ => return Err(format!("unsupported equation function {op}")),
    };
    Ok(Value::Real(measured))
}

type RfLookup<'a, 'b> = &'b dyn Fn(&str, &[f64]) -> Calc<'a>;
struct Parser<'s, 'a> {
    rest: &'s str,
    lookup: &'s dyn Fn(&str, bool) -> Calc<'a>,
    rf: RfLookup<'a, 's>,
    depth: usize,
}
impl<'s, 'a> Parser<'s, 'a> {
    fn take(&mut self, token: &str) -> bool {
        self.rest = self.rest.trim_start();
        if let Some(rest) = self.rest.strip_prefix(token) {
            self.rest = rest;
            true
        } else {
            false
        }
    }
    fn expr(&mut self, min: u8) -> Calc<'a> {
        if self.depth >= 96 {
            return Err("expression is nested too deeply".into());
        }
        self.depth += 1;
        let mut result = self.primary()?;
        loop {
            self.rest = self.rest.trim_start();
            let Some((op, prec)) = [
                ("**", 5),
                ("<=", 1),
                (">=", 1),
                ("==", 1),
                ("!=", 1),
                ("<", 1),
                (">", 1),
                ("+", 2),
                ("-", 2),
                ("*", 3),
                ("/", 3),
                ("%", 3),
                ("^", 5),
            ]
            .into_iter()
            .find(|(op, _)| self.rest.starts_with(op)) else {
                break;
            };
            if prec < min {
                break;
            }
            self.rest = &self.rest[op.len()..];
            let rhs = self.expr(if prec == 5 { prec } else { prec + 1 })?;
            result = binary(op, result, rhs)?;
        }
        self.depth -= 1;
        Ok(result)
    }
    fn primary(&mut self) -> Calc<'a> {
        if self.take("-") {
            return self.expr(4)?.map(|x| -x);
        }
        if self.take("+") {
            return self.expr(4);
        }
        if self.take("(") {
            let a = self.expr(0)?;
            if !self.take(")") {
                return Err("expected ')'".into());
            }
            return Ok(a);
        }
        if self.take("\"") {
            let (name, rest) = self
                .rest
                .split_once('"')
                .ok_or("unterminated quoted value")?;
            self.rest = rest;
            return Ok(Value::Symbol(name.into()));
        }
        if self.take("'") {
            let (name, rest) = self
                .rest
                .split_once('\'')
                .ok_or("unterminated quoted signal name")?;
            self.rest = rest;
            return (self.lookup)(name, false).or_else(|_| Ok(Value::Symbol(name.to_owned())));
        }
        let bytes = self.rest.as_bytes();
        if bytes
            .first()
            .is_some_and(|b| b.is_ascii_digit() || *b == b'.')
        {
            let mut i = 0;
            while i < bytes.len() && (bytes[i].is_ascii_digit() || bytes[i] == b'.') {
                i += 1;
            }
            if i < bytes.len() && matches!(bytes[i], b'e' | b'E') {
                i += 1;
                if i < bytes.len() && matches!(bytes[i], b'+' | b'-') {
                    i += 1;
                }
                while i < bytes.len() && bytes[i].is_ascii_digit() {
                    i += 1;
                }
            }
            while i < bytes.len() && bytes[i].is_ascii_alphabetic() {
                i += 1;
            }
            let (num, rest) = self.rest.split_at(i);
            self.rest = rest;
            return Ok(Value::Real(number(num)?));
        }
        let start = self.rest;
        let id = self
            .rest
            .char_indices()
            .find(|(_, c)| !(c.is_alphanumeric() || *c == '_' || *c == '.' || *c == '$'))
            .map_or(self.rest.len(), |(i, _)| i);
        if id == 0 {
            return Err(format!(
                "expected a value near {:?}",
                self.rest.chars().take(24).collect::<String>()
            ));
        }
        let name = &self.rest[..id];
        self.rest = &self.rest[id..];
        if self.take("(") {
            // Simulation identifiers can contain punctuation and parentheses, such as v(top.node) or i(X1:src).
            if let Some(i) = self.rest.find(')') {
                let consumed = start.len() - self.rest.len() + i + 1;
                if let Ok(w) = (self.lookup)(&start[..consumed], true) {
                    self.rest = &self.rest[i + 1..];
                    return Ok(w);
                }
            }
            let mut args = Vec::new();
            let mut named = Vec::new();
            if !self.take(")") {
                loop {
                    let kw = self.rest.trim_start().split_once('=').filter(|(k, v)| {
                        !v.starts_with('=')
                            && !k.is_empty()
                            && k.trim_end()
                                .chars()
                                .all(|c| c.is_ascii_alphanumeric() || c == '_')
                    });
                    if let Some((key, rest)) = kw {
                        self.rest = rest;
                        named.push((key.trim(), self.expr(0)?));
                    } else {
                        args.push(self.expr(0)?);
                    }

                    if self.take(")") {
                        break;
                    }
                    if !self.take(",") {
                        return Err(format!("expected ',' or ')' in {name}"));
                    }
                }
            }
            if !named.is_empty() {
                let keys: &[&str] = match name.to_ascii_lowercase().as_str() {
                    "create_eye" => &[
                        "signal",
                        "trigger_signal",
                        "eye_width",
                        "user_width",
                        "trigger_period",
                        "start_i",
                        "stop_i",
                        "start_t",
                        "stop_t",
                        "phase",
                        "data_rate",
                    ],
                    "eye_mask" => &[
                        "eye",
                        "width",
                        "height",
                        "x1",
                        "absolute",
                        "lower_bound",
                        "upper_bound",
                        "center",
                    ],
                    "measure_eyesize" | "measure_aperture" => {
                        &["eye", "vref", "dc", "ac", "return_type"]
                    }
                    "measure_eyeopen" => {
                        &["eye", "opening_type", "accuracy", "vref", "return_type"]
                    }
                    "bw3db" => &["wave", "type", "topline", "percent"],
                    "bw" => &["wave", "bound", "type", "topline", "percent"],
                    "histo" => &["wave", "bins", "min", "max", "type"],
                    "dnl" | "inl" => &[
                        "wave", "sampling", "cross", "mode", "thresh", "delay", "method", "unit",
                        "npts",
                    ],
                    _ => return Err(format!("{name} does not accept named parameters")),
                };
                for (key, val) in named {
                    let slot = keys
                        .iter()
                        .position(|k| *k == key)
                        .ok_or_else(|| format!("unknown {name} option {key}"))?;
                    if args.len() <= slot {
                        args.resize(slot + 1, Value::Missing);
                    }
                    if !matches!(args[slot], Value::Missing) {
                        return Err(format!("duplicate {name} argument {key}"));
                    }
                    args[slot] = val;
                }
            }
            if name.eq_ignore_ascii_case("rf") {
                if args.is_empty() {
                    return Err("rf requires an operation name".into());
                }
                let Value::Symbol(op) = args.remove(0) else {
                    return Err("rf requires an operation name".into());
                };
                let params = args
                    .into_iter()
                    .map(Value::scalar)
                    .collect::<Result<Vec<_>, _>>()?;
                return (self.rf)(&op.to_ascii_lowercase(), &params);
            }
            let op = name.to_ascii_lowercase();
            if advanced::harmonic::vri_op(&op) {
                return advanced::harmonic::vri(&op, args, &self.lookup);
            }
            return function(&op, args);
        }
        match name {
            "pi" | "PI" => Ok(Value::Real(std::f64::consts::PI)),
            _ => (self.lookup)(name, false).or_else(|_| Ok(Value::Symbol(name.to_owned()))),
        }
    }
}
pub(super) fn evaluate<'a>(
    expression: &str,
    lookup: impl Fn(&str, bool) -> Calc<'a>,
    rf: impl Fn(&str, &[f64]) -> Calc<'a>,
) -> Calc<'a> {
    let mut p = Parser {
        rest: expression,
        lookup: &lookup,
        rf: &rf,
        depth: 0,
    };
    let result = p.expr(0)?;
    if !p.rest.trim().is_empty() {
        return Err(format!(
            "unexpected equation input near {:?}",
            p.rest.chars().take(24).collect::<String>()
        ));
    }
    Ok(result)
}

pub(super) use radio::rf_value;
/// Format to significant decimal digits and preserve very small or large values.
pub(super) fn general(value: f64, digits: usize) -> String {
    if value == 0.0 {
        return "0".into();
    }
    if !value.is_finite() {
        return value.to_string();
    }
    let digits = digits.max(1);
    let exp = format!("{:.*e}", digits - 1, value);
    let (mantissa, power) = exp.split_once('e').unwrap();
    let power: i32 = power.parse().unwrap();
    let trim = |s: String| {
        if s.contains('.') {
            s.trim_end_matches('0').trim_end_matches('.').to_owned()
        } else {
            s
        }
    };
    if power < -4 || power >= digits as i32 {
        format!("{}e{power:+03}", trim(mantissa.to_string()))
    } else {
        trim(format!(
            "{:.*}",
            (digits as i32 - power - 1) as usize,
            value
        ))
    }
}
