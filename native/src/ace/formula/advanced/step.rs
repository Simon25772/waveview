use super::*;
fn starts(w: &Trace, lo: f64, hi: f64) -> Vec<f64> {
    let d = if hi > lo { 1 } else { -1 };
    let mut times: Vec<_> = selected(&hits(w, lo, lo, false), d).map(|e| e.t).collect();
    if w.y[0] == lo && times.first() != w.x.first() {
        times.insert(0, w.x[0]);
    }
    times
}
fn clipped_points<'a>(
    w: &'a Trace,
    left: f64,
    right: f64,
) -> impl Iterator<Item = (f64, f64)> + 'a {
    let a = w.x.partition_point(|v| *v <= left);
    let b = w.x.partition_point(|v| *v < right);
    std::iter::once((left, w.at(left)))
        .chain((a..b).map(|i| (w.x[i], w.y[i])))
        .chain(std::iter::once((right, w.at(right))))
}
fn last_entry(w: &Trace, left: f64, right: f64, lo: f64, hi: f64) -> Option<f64> {
    let mut points = clipped_points(w, left, right);
    let (mut t, mut a) = points.next()?;
    let mut hit = (a >= lo && a <= hi).then_some(t);
    for (u, b) in points {
        let tol = 4.
            * [lo, hi, b]
                .iter()
                .map(|x| x.abs().next_up() - x.abs())
                .fold(0., f64::max);
        if (b - lo).abs() <= tol || (b - hi).abs() <= tol {
            hit = Some(u);
        } else if a < lo && lo < b {
            hit = Some(t + (u - t) * (lo - a) / (b - a));
        } else if a > hi && hi > b {
            hit = Some(t + (u - t) * (hi - a) / (b - a));
        }
        t = u;
        a = b;
    }
    hit
}
pub(super) fn apply<'a>(op: &str, w: &Trace<'a>, args: &[Value]) -> Calc<'a> {
    if op == "delay" {
        return delay(w, args);
    }
    if op == "overshoot" {
        count(args, 2, 8)?;
        let pct = bool_flag(args, 2, false)?;
        let lo = threshold(w, num(args, 0, None)?, pct);
        let hi = threshold(w, num(args, 1, None)?, pct);
        choice(args, 3, "user", &["y", "user"])?;
        choice(args, 4, "user", &["y", "user"])?;
        let multiple = choice(args, 5, "single", &["single", "multiple"])? == "multiple";
        let idx = choice(args, 6, "time", &["idx", "time"])? == "idx";
        let factor = if choice(args, 7, "absolute", &["absolute", "percentage"])? == "percentage" {
            100.
        } else {
            1.
        };
        let (min, max) = span(w);
        if lo == hi || lo.min(hi) < min || lo.max(hi) > max {
            return Err("overshoot levels outside waveform".into());
        }
        let ratio = |ext: f64| (ext - hi) / (hi - lo) * factor;
        if !multiple {
            return Ok(Value::Real(ratio(if hi > lo { max } else { min }).max(0.)));
        }
        let st = starts(w, lo, hi);
        let mut points = vec![];
        for (i, &a) in st.iter().enumerate() {
            let b = st.get(i + 1).copied().unwrap_or(*w.x.last().unwrap());
            let ys = clipped_points(w, a, b).map(|(_, y)| y);
            let ext = if hi > lo {
                ys.fold(f64::NEG_INFINITY, f64::max)
            } else {
                ys.fold(f64::INFINITY, f64::min)
            };
            let r = ratio(ext);
            if r >= 0. {
                points.push((a, r));
            }
        }
        return series(points, w.unit, idx.then_some(1));
    }
    count(args, 3, 9)?;
    let (a, b, band) = (
        num(args, 0, None)?,
        num(args, 1, None)?,
        num(args, 2, None)?,
    );
    let end = num(args, 3, w.x.last().copied())?.min(*w.x.last().unwrap());
    let sx = choice(args, 4, "x", &["x", "y"])? == "x";
    let ex = choice(args, 5, "x", &["x", "y"])? == "x";
    let half = bool_flag(args, 6, false)?;
    let multiple = choice(args, 7, "single", &["single", "multiple"])? == "multiple";
    let cycle = choice(args, 8, "time", &["time", "idx", "cycle"])? == "cycle";
    if band <= 0.
        || sx && !(w.x[0]..=end).contains(&a)
        || ex && !(w.x[0]..=*w.x.last().unwrap()).contains(&b)
    {
        return Err("invalid settling interval".into());
    }
    let y1 = if sx { w.at(a) } else { a };
    let y2 = if ex { w.at(b) } else { b };
    if y1 == y2 {
        return Err("settling levels must differ".into());
    }
    let width = (y2 - y1).abs() * band * if half { 0.01 } else { 0.005 };
    let mut st = if sx {
        vec![a]
    } else {
        starts(w, y1, y2)
            .into_iter()
            .filter(|t| *t <= end)
            .collect()
    };
    if !multiple {
        st.truncate(1);
    }
    let right = if ex { end.min(b) } else { end };
    let mut out = vec![];
    for (i, &left) in st.iter().enumerate() {
        let last = st.get(i + 1).copied().unwrap_or(right);
        if left < last {
            if let Some(hit) = last_entry(w, left, last, y2 - width, y2 + width) {
                out.push((left, hit));
            }
        }
    }
    if !multiple {
        return out
            .first()
            .map(|p| Value::Real(p.1))
            .ok_or_else(|| "no settling event".into());
    }
    series(out, w.unit, cycle.then_some(0))
}
fn delay<'a>(w: &Trace<'a>, args: &[Value]) -> Calc<'a> {
    count(args, 5, 18)?;
    let r = peer(w, args, 0)?;
    let pct = bool_flag(args, 6, false)?;
    let t0 = num(args, 5, Some(w.x[0]))?;
    let t1 = num(args, 7, Some(t0))?;
    let end = num(args, 9, Some(w.x.last().unwrap().max(*r.x.last().unwrap())))?;
    choice(args, 8, "time", &["time", "trigger", "absolute"])?;
    if num(args, 14, Some(0.))? != 0. || num(args, 15, Some(0.))? != 0. {
        return Err("nonzero delay tolerances are unsupported".into());
    }
    let multiple = choice(args, 16, "single", &["multiple", "single"])? == "multiple";
    let cycle = choice(args, 17, "time", &["cycle", "time", "idx"])? == "cycle";
    let sequence = |w: &Trace, k: usize, start: f64| -> Result<Vec<f64>, String> {
        let v = threshold(w, num(args, 1 + k, None)?, pct);
        let d = direction(text(args, 10 + k, "either")?)?;
        let idx = num(args, 3 + k, None)?;
        let stride = num(args, 12 + k, Some(1.))?;
        if idx.fract() != 0. || stride.fract() != 0. || stride < 1. {
            return Err("delay indices/strides must be integral".into());
        }
        Ok(selected(&hits(w, v, v, k == 1), d)
            .filter(|e| e.t >= start && e.t <= end)
            .skip((idx - 1.).max(0.) as usize)
            .step_by(stride as usize)
            .map(|e| e.t)
            .collect())
    };
    let x = sequence(w, 0, t0)?;
    let y = sequence(r, 1, t1)?;
    let points: Vec<_> = x.into_iter().zip(y).map(|(x, y)| (x, y - x)).collect();
    if multiple {
        series(points, w.unit, cycle.then_some(0))
    } else {
        points
            .first()
            .map(|p| Value::Real(p.1))
            .ok_or_else(|| "no matching delay event".into())
    }
}
