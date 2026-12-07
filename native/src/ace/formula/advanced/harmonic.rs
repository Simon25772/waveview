//! Projections, compression, and intercept extrapolation on a harmonic-balance sweep.
use super::*;
use rustfft::num_complex::Complex64 as C;
type Row<'a> = (Vec<(String, f64)>, Value<'a>);
fn curves<'a>(v: &'a Value) -> Result<(&'a Trace<'a>, Option<&'a Trace<'a>>), String> {
    match v {
        Value::ComplexWave(r, i) => Ok((r, Some(i))),
        Value::Wave(r) => Ok((r, None)),
        _ => Err("HB input must be a real or complex frequency sweep".into()),
    }
}
fn sample(re: &Trace, im: Option<&Trace>, i: usize) -> C {
    C::new(re.y[i], im.map_or(0., |w| w.y[i]))
}
fn watts(db: f64) -> f64 {
    10f64.powf((db - 30.) / 10.)
}
fn dbm(p: f64) -> Result<f64, String> {
    if p.is_finite() && p > 0. {
        Ok(10. * p.log10() + 30.)
    } else {
        Err("logarithmic power requires positive watts".into())
    }
}
fn trace<'a>(x: Vec<f64>, y: Vec<f64>, unit: &'static str) -> Trace<'a> {
    Trace {
        x: x.into(),
        y: y.into(),
        unit,
    }
}
fn order(v: Option<&Value>) -> Result<Vec<i32>, String> {
    let v = match v {
        Some(Value::Real(v)) => vec![*v],
        Some(Value::Symbol(s)) => s
            .split_whitespace()
            .map(|v| v.parse::<f64>().map_err(|_| "invalid harmonic order"))
            .collect::<Result<_, _>>()?,
        _ => return Err("missing harmonic order".into()),
    };
    if v.is_empty()
        || v.iter()
            .any(|v| v.fract() != 0. || *v < i32::MIN as f64 || *v > i32::MAX as f64)
    {
        return Err("harmonic indices must be integers".into());
    }
    Ok(v.into_iter().map(|v| v as i32).collect())
}
pub(in crate::ace::formula) fn vri_op(op: &str) -> bool {
    matches!(
        op,
        "ipnhvri" | "ipnhvricurves" | "dbcphvri" | "dbcpvricurves"
    )
}
pub(in crate::ace::formula) fn project<'a>(
    op: &str,
    rows: Vec<Row<'a>>,
    args: Vec<Value<'a>>,
) -> Calc<'a> {
    count(
        &args,
        usize::from(op != "signalatfreq"),
        if op == "improd" { 2 } else { 1 },
    )?;
    let n = num(&args, 0, Some(-1.))?;
    if op == "signalatfreq" && n < 0. {
        return Ok(Value::Family(rows));
    }
    let mut p = vec![];
    let mut complex = false;
    for (j, (params, v)) in rows.iter().enumerate() {
        let [param] = &params[..] else {
            return Err("projection requires a single independent sweep parameter".into());
        };
        if op == "improd" && text(&args, 1, &param.0)? != param.0 {
            return Err("unknown sweep coordinate".into());
        }
        let (w, im) = curves(v)?;
        if w.unit != "Hz" {
            return Err("harmonic projection requires frequency data".into());
        }
        let (axis, y) = match op {
            "get_harmonic_freq" => {
                if n < 0. || n.fract() != 0. {
                    return Err("invalid harmonic index".into());
                }
                (
                    (j + 1) as f64,
                    C::new(
                        *w.x.get(n as usize).ok_or("harmonic index out of bounds")?,
                        0.,
                    ),
                )
            }
            "improd" => {
                let i = w.x.partition_point(|&x| x < n).min(w.x.len() - 1);
                let last = i.saturating_sub(1);
                let a = sample(w, im, last).norm();
                let b = sample(w, im, i).norm();
                let mid = if i == last || w.x[i] == w.x[last] {
                    b
                } else {
                    a + (b - a) * ((n - w.x[last]) / (w.x[i] - w.x[last])).clamp(0., 1.)
                };
                (
                    if param.0.to_ascii_lowercase().contains("dbm") {
                        watts(param.1)
                    } else {
                        param.1
                    },
                    C::new(mid, 0.),
                )
            }
            _ => {
                let k = w.x.partition_point(|&x| x < n);
                let i = if k == 0 {
                    0
                } else if k == w.x.len() || n - w.x[k - 1] <= w.x[k] - n {
                    k - 1
                } else {
                    k
                };
                complex |= im.is_some();
                (param.1, sample(w, im, i))
            }
        };
        p.push((axis, y));
    }
    p.sort_by(|a, b| a.0.total_cmp(&b.0));
    let x: Vec<_> = p.iter().map(|v| v.0).collect();
    let unit = if op == "get_harmonic_freq" {
        "index"
    } else {
        "parameter"
    };
    let re = trace(x.clone(), p.iter().map(|v| v.1.re).collect(), unit);
    Ok(if complex {
        Value::ComplexWave(re, trace(x, p.iter().map(|v| v.1.im).collect(), unit))
    } else {
        Value::Wave(re)
    })
}
pub(in crate::ace::formula) fn vri<'a>(
    op: &str,
    mut args: Vec<Value<'a>>,
    lookup: &impl Fn(&str, bool) -> Calc<'a>,
) -> Calc<'a> {
    if args.is_empty() {
        return Err("missing harmonic-balance source".into());
    }
    let Value::Family(rows) = args.remove(0) else {
        return Err("VRI requires a harmonic-balance parameter sweep".into());
    };
    let ip = op.starts_with("ipn");
    let family = op.ends_with("curves");
    let shift = usize::from(ip);
    count(
        &args,
        1 + shift,
        if ip { 9 } else { 7 } + usize::from(!family),
    )?;
    let a = order(args.first())?;
    let b = if ip { Some(order(args.get(1))?) } else { None };
    let current = match args.get(1 + shift) {
        None | Some(Value::Missing) => None,
        Some(Value::Family(f)) => Some(f),
        _ => return Err("current must have matching sweep conditions".into()),
    };
    let r = num(&args, 2 + shift, Some(50.))?;
    if r <= 0. {
        return Err("resistance must be positive".into());
    }
    let slope = num(&args, 3 + shift, Some(1.))?;
    let slope2 = if ip { num(&args, 5, Some(3.))? } else { 0. };
    if ip && slope == slope2 {
        return Err("two distinct intercept slopes are required".into());
    }
    let pos = 4 + shift * 2;
    let units = choice(&args, pos + 1 + shift, "dbm", &["dbm", "w", "none"])?;
    let gain = !ip && choice(&args, 6, "power", &["power", "gain"])? == "gain";
    let output = !family
        && choice(&args, if ip { 9 } else { 7 }, "input", &["input", "output"])? == "output";
    let dims = a.len().max(b.as_ref().map_or(0, Vec::len));
    let labels = (0..dims)
        .map(|i| {
            let Value::Family(f) = lookup(&format!("n{i}"), true)? else {
                return Err("missing harmonic-order sweep".into());
            };
            Ok(f)
        })
        .collect::<Result<Vec<_>, String>>()?;
    let mut points = vec![];
    for (par, v) in &rows {
        let [param] = &par[..] else {
            return Err("VRI requires exactly one sweep parameter".into());
        };
        let (re, im) = curves(v)?;
        let mut ns = vec![];
        for f in &labels {
            let column = f
                .iter()
                .find(|(k, _)| k == par)
                .ok_or("mismatched harmonic index sweeps")?;
            let (orders, _) = curves(&column.1)?;
            if orders.x != re.x {
                return Err("harmonic indices have another frequency axis".into());
            }
            ns.push(&*orders.y);
        }
        let ix = |orders: &[i32]| -> Result<usize, String> {
            let mut matches =
                (0..re.x.len()).filter(|&i| ns.iter().zip(orders).all(|(n, o)| n[i] == *o as f64));
            matches
                .next()
                .filter(|_| matches.next().is_none())
                .ok_or("ambiguous or missing harmonic order".into())
        };
        let i = ix(&a)?;
        let phasor = sample(re, im, i);
        let power = if !ip && current.is_some() {
            let row = current
                .unwrap()
                .iter()
                .find(|(k, _)| k == par)
                .ok_or("mismatched current sweep")?;
            let (cr, ci) = curves(&row.1)?;
            if cr.x != re.x {
                return Err("current frequency grid differs".into());
            }
            0.5 * (phasor * sample(cr, ci, i).conj()).re
        } else {
            0.5 * phasor.norm_sqr() / r
        };
        let y2 = if let Some(order) = &b {
            dbm(0.5 * sample(re, im, ix(order)?).norm_sqr() / r)?
        } else {
            0.
        };
        let p = if param.0.to_ascii_lowercase().contains("dbm") {
            watts(param.1)
        } else {
            param.1
        };
        points.push((if units == "dbm" { p } else { dbm(p)? }, dbm(power)?, y2));
    }
    points.sort_by(|a, b| a.0.total_cmp(&b.0));
    let x: Vec<_> = points.iter().map(|p| p.0).collect();
    if x.len() < 2 || x.windows(2).any(|p| p[0] >= p[1]) {
        return Err("VRI needs distinct ordered input powers".into());
    }
    let y: Vec<_> = points.iter().map(|p| p.1).collect();
    let y2: Vec<_> = points.iter().map(|p| p.2).collect();
    let reference = |i, curve: &[f64]| -> Result<(f64, f64), String> {
        let v = if let Some(Value::Real(value)) = args.get(i) {
            if units == "dbm" {
                *value
            } else {
                dbm(*value)?
            }
        } else {
            x[0]
        };
        Ok((
            v,
            crate::analysis::interpolate(&x, curve, v.clamp(x[0], *x.last().unwrap()))
                .ok_or("insufficient reference data")?,
        ))
    };
    let (left, first) = reference(pos, &y)?;
    let unit = if units == "dbm" { "parameter" } else { "dBm" };
    let mut out = vec![];
    if ip {
        let (right, second) = reference(pos + 1, &y2)?;
        let c = first - slope * left;
        let c2 = second - slope2 * right;
        let cross = (c - c2) / (slope2 - slope);
        if !family {
            return Ok(Value::Real(watts(if output {
                slope * cross + c
            } else {
                cross
            })));
        }
        let mut xx = vec![x[0], cross];
        xx.sort_by(f64::total_cmp);
        out.push(trace(x.clone(), y, unit));
        out.push(trace(x, y2, unit));
        for (m, intercept) in [(slope, c), (slope2, c2)] {
            out.push(trace(
                xx.clone(),
                xx.iter().map(|v| v * m + intercept).collect(),
                unit,
            ));
        }
    } else {
        let c = first - left - slope;
        let ideal = |v: f64| if gain { c } else { c + v };
        let measured: Vec<_> = x
            .iter()
            .zip(y)
            .map(|(x, y)| if gain { y - x } else { y })
            .collect();
        if !family {
            for i in 1..x.len() {
                let (a, b) = (measured[i - 1] - ideal(x[i - 1]), measured[i] - ideal(x[i]));
                if a != b && a * b <= 0. {
                    let point = x[i - 1] - a / (b - a) * (x[i] - x[i - 1]);
                    if gain && output {
                        return Err("output-referred compression requires power mode".into());
                    }
                    return Ok(Value::Real(if output { ideal(point) } else { point }));
                }
            }
            return Err("no compression crossing within sweep".into());
        }
        let end = *x.last().unwrap();
        let start = left.clamp(x[0], end);
        out.push(trace(x, measured, unit));
        out.push(trace(
            vec![start, end],
            vec![ideal(start), ideal(end)],
            unit,
        ));
    }
    Ok(Value::Family(
        out.into_iter()
            .enumerate()
            .map(|(i, w)| (vec![("curve".into(), (i + 1) as f64)], Value::Wave(w)))
            .collect(),
    ))
}
