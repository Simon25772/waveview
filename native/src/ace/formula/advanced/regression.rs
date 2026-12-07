use super::*;
use crate::io;
use std::{io::Write, path::Path};

pub(super) fn apply<'a>(op: &str, w: Trace<'a>, args: Vec<Value<'a>>) -> Calc<'a> {
    if op.starts_with("pareto_") {
        return pareto(op, &w, &args);
    }
    if op == "signalcompare" {
        count(&args, 1, 3)?;
        peer(&w, &args, 0)?;
        if num(&args, 1, Some(0.))? < 0. || num(&args, 2, Some(0.))? < 0. {
            return Err("comparison tolerances must be nonnegative".into());
        }
        return Value::Wave(w).zip(args.into_iter().next().unwrap(), |a, b| a - b);
    }
    count(&args, 1, if op == "dcgamos" { 2 } else { 1 })?;
    if w.x.len() < 3 || w.x.windows(2).any(|p| p[1] <= p[0]) {
        return Err("DC transfer requires a strictly increasing sweep".into());
    }
    let slopes: Vec<_> =
        w.x.windows(2)
            .zip(w.y.windows(2))
            .map(|(x, y)| (y[1] - y[0]) / (x[1] - x[0]))
            .collect();
    let mut level = num(&args, 0, None)?;
    if op == "dcgamos" {
        let (min, max) = span(&w);
        let delta = max - min;
        if bool_flag(&args, 1, false)? {
            level *= delta / 100.;
        }
        if !(0.0..=delta).contains(&level) {
            return Err("output swing exceeds measured span".into());
        }
        if level == delta {
            return Ok(Value::Real(0.));
        }
        let gain = |v: f64| {
            let tol = 2. * (v.abs().next_up() - v.abs());
            w.y.windows(2)
                .position(|p| {
                    p[0] != p[1] && p[0].min(p[1]) - tol <= v && v <= p[0].max(p[1]) + tol
                })
                .map(|i| slopes[i].abs())
                .ok_or("swing endpoint is outside of the curve")
        };
        let mid = (max + min) / 2.;
        return Ok(Value::Real(
            gain(mid - level / 2.)?.min(gain(mid + level / 2.)?),
        ));
    }
    if level <= 0. {
        return Err("minimum gain must be positive".into());
    }
    let mut cuts = vec![];
    for (i, p) in slopes.windows(2).enumerate() {
        if (p[0] < level && level <= p[1]) || (p[1] < level && level <= p[0]) {
            let x = w.x[i + 1] + (level - p[0]) * (w.x[i + 2] - w.x[i + 1]) / (p[1] - p[0]);
            if cuts.last() != Some(&x) {
                cuts.push(x);
            }
        }
    }
    let [a, b] = cuts[..] else {
        return Err("gain threshold must intersect exactly one pass region".into());
    };
    let delta = (w.at(b) - w.at(a)).abs();
    Ok(Value::Real(if op == "dcswing" {
        delta
    } else {
        delta / (b - a)
    }))
}

fn regression(xs: &[f64], ys: &[f64], normalization: &str) -> Option<[f64; 3]> {
    let pairs: Vec<_> = xs
        .iter()
        .copied()
        .zip(ys.iter().copied())
        .filter(|(x, y)| x.is_finite() && y.is_finite())
        .collect();
    let n = pairs.len() as f64;
    if n < 3. {
        return None;
    }
    let mx = pairs.iter().map(|p| p.0).sum::<f64>() / n;
    let my = pairs.iter().map(|p| p.1).sum::<f64>() / n;
    let (sx, sy) = pairs.iter().fold((0f64, 0f64), |(a, b), (x, y)| {
        (a.max((x - mx).abs()), b.max((y - my).abs()))
    });
    if sx == 0. || sy == 0. {
        return None;
    }
    let (xx, yy, xy) = pairs.iter().fold((0., 0., 0.), |(xx, yy, xy), (x, y)| {
        let (a, b) = ((x - mx) / sx, (y - my) / sy);
        (xx + a * a, yy + b * b, xy + a * b)
    });
    let beta = xy / xx * (sy / sx);
    let r = (xy / (xx * yy).sqrt()).clamp(-1., 1.);
    let r2 = 1. - (1. - r * r) * (n - 1.) / (n - 2.);
    let s = match normalization {
        "un-normalized" | "unnormalized" => beta,
        "param" => beta * mx,
        _ if my == 0. => return None,
        "1/meas" => beta / my,
        "abs(param/meas)" => beta * (mx / my).abs(),
        _ => beta * mx / my,
    };
    Some([r, r2, s])
}

fn pareto<'a>(op: &str, w: &Trace, args: &[Value]) -> Calc<'a> {
    count(args, 1, 10)?;
    let path = text(args, 0, "")?;
    let norm = text(args, 1, "param/meas")?.to_ascii_lowercase();
    if ![
        "un-normalized",
        "unnormalized",
        "param/meas",
        "abs(param/meas)",
        "param",
        "1/meas",
    ]
    .contains(&norm.as_str())
    {
        return Err("unknown sensitivity normalization".into());
    }
    let order = &op["pareto_".len()..];
    if !text(args, 2, order)?.eq_ignore_ascii_case(order) {
        return Err("sort metric must match the Pareto function".into());
    }
    let cut = [
        num(args, 5, Some(0.))?,
        num(args, 4, Some(0.))?,
        num(args, 3, Some(0.))?,
    ];
    if bool_flag(args, 7, false)? || bool_flag(args, 8, false)? {
        return Err("scatter and tabulation modes require a statistics view".into());
    }
    let clean = path
        .split_once(':')
        .filter(|(prefix, _)| {
            prefix.len() > 1
                && prefix.as_bytes()[0].eq_ignore_ascii_case(&b'D')
                && prefix[1..].bytes().all(|c| c.is_ascii_digit())
        })
        .map_or(path, |(_, p)| p);
    let data = io::load(Path::new(clean))?;
    let [data] = &data[..] else {
        return Err("Pareto needs one parameter table".into());
    };
    let mut rows = vec![];
    for (i, signal) in data.signals.iter().enumerate() {
        let io::Values::Analog(y) = &signal.y else {
            continue;
        };
        if y.len() != w.y.len() {
            continue;
        }
        let Some(metric) = regression(y, &w.y, &norm) else {
            continue;
        };
        if metric[0].abs() >= cut[0] && metric[1] >= cut[1] && metric[2].abs() >= cut[2] {
            rows.push((i + 1, &signal.name, metric));
        }
    }
    if rows.is_empty() {
        return Err("no usable parameter table entries".into());
    }
    let col = match order {
        "r" => 0,
        "r2" => 1,
        _ => 2,
    };
    rows.sort_by(|a, b| b.2[col].abs().total_cmp(&a.2[col].abs()));
    let output = text(args, 9, "")?;
    if !output.is_empty() {
        crate::session::atomic_write(Path::new(output), |f| {
            writeln!(f, "parameter_id,parameter,R,adjusted R2,sensitivity")?;
            for (i, label, m) in &rows {
                writeln!(
                    f,
                    "{},\"{}\",{},{},{}",
                    i,
                    label.replace('"', "\"\""),
                    m[0],
                    m[1],
                    m[2]
                )?;
            }
            Ok(())
        })?;
    }
    Ok(Value::Annotated(
        Trace {
            x: (1..=rows.len())
                .map(|i| i as f64)
                .collect::<Vec<_>>()
                .into(),
            y: rows.iter().map(|r| r.2[col]).collect::<Vec<_>>().into(),
            unit: "rank",
        },
        super::super::Attributes {
            point_ids: Some(rows.iter().map(|r| r.0 as f64).collect()),
            carrier: None,
        },
    ))
}
