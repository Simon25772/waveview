use super::*;
fn section<'a>(w: &Trace<'a>, args: &[Value], start: usize) -> Result<Trace<'a>, String> {
    let lo = w.x[0];
    let hi = *w.x.last().unwrap();
    let a = num(args, start, Some(lo))?;
    let b = num(args, start + 1, Some(hi))?;
    if a < lo - lo.abs() * 4e-15 || b > hi + hi.abs() * 4e-15 || a >= b {
        return Err("invalid timing interval".into());
    }
    if (a - lo).abs() <= lo.abs() * 4e-15 && (b - hi).abs() <= hi.abs() * 4e-15 {
        Ok(w.clone())
    } else {
        w.clone().crop(a, b)
    }
}
pub(super) fn apply<'a>(op: &str, w: &Trace<'a>, args: &[Value]) -> Calc<'a> {
    if op.starts_with("jvst_") {
        return jitter(op, w, args);
    }
    if op == "slewratevst" {
        count(args, 2, 6)?;
        let sw = section(w, args, 3)?;
        let pct = bool_flag(args, 2, false)?;
        let a = threshold(&sw, num(args, 0, None)?, pct);
        let b = threshold(&sw, num(args, 1, None)?, pct);
        let lo = a.min(b);
        let hi = a.max(b);
        if lo == hi {
            return Err("slew levels must differ".into());
        }
        let d = direction(text(args, 5, "either")?)?;
        let mut out = vec![];
        for dir in [1, -1] {
            if d != 0 && d != dir {
                continue;
            }
            let (from, to) = if dir == 1 { (lo, hi) } else { (hi, lo) };
            let st: Vec<_> = selected(&hits(&sw, from, from, false), dir)
                .map(|e| e.t)
                .collect();
            let en: Vec<_> = selected(&hits(&sw, to, to, false), dir)
                .map(|e| e.t)
                .collect();
            let (mut i, mut j) = (0, 0);
            while i < st.len() && j < en.len() {
                let (s, e) = (st[i], en[j]);
                if e >= s {
                    if e > s {
                        out.push((s, (to - from) / (e - s)));
                    }
                    i = st.partition_point(|t| *t <= e);
                }
                j += 1;
            }
        }
        out.sort_by(|a, b| a.0.total_cmp(&b.0));
        return series(out, w.unit, None);
    }
    let r = peer(w, args, 0)?;
    if op == "delayvst" {
        count(args, 3, 11)?;
        let sw = section(w, args, 6)?;
        let cw = section(r, args, 8)?;
        let pct = bool_flag(args, 3, false)?;
        let val = threshold(&sw, num(args, 1, None)?, pct);
        let vref = threshold(&cw, num(args, 2, None)?, pct);
        let dd = direction(text(args, 4, "either")?)?;
        let cd = match text(args, 5, "either")? {
            "same" | "opposite" if dd == 0 => {
                return Err("relative reference direction requires a single data polarity".into())
            }
            "same" => dd,
            "opposite" => -dd,
            s => direction(s)?,
        };
        let data: Vec<_> = selected(&hits(&sw, val, val, true), dd)
            .map(|e| e.t)
            .collect();
        let reference: Vec<_> = selected(&hits(&cw, vref, vref, false), cd)
            .map(|e| e.t)
            .collect();
        let mut out = vec![];
        match choice(args, 10, "either", &["either", "positive", "negative"])? {
            "positive" => {
                let mut i = 0;
                for t in reference {
                    i += data[i..].partition_point(|x| *x < t);
                    if i == data.len() {
                        break;
                    }
                    out.push((data[i], data[i] - t));
                    i += 1;
                }
            }
            "negative" => {
                for x in data {
                    if let Some(t) = reference.get(reference.partition_point(|t| *t < x)) {
                        out.push((x, x - t));
                    }
                }
            }
            _ => {
                out.extend(data.into_iter().zip(reference).map(|(x, t)| (x, x - t)));
            }
        }
        return series(out, w.unit, None);
    }
    let separate = usize::from(op.ends_with('2'));
    count(args, 3 + separate, 8 + separate)?;
    let pct = bool_flag(args, 7 + separate, false)?;
    let sd = threshold(w, num(args, 2, None)?, pct);
    let sc = threshold(r, num(args, 2 + separate, None)?, pct);
    let dd = direction(text(args, 3 + separate, "rise")?)?;
    let cd = direction(text(args, 4 + separate, "rise")?)?;
    let lo = num(args, 5 + separate, Some(w.x[0].max(r.x[0])))?;
    let hi = num(
        args,
        6 + separate,
        Some(w.x.last().unwrap().min(*r.x.last().unwrap())),
    )?;
    if lo >= hi {
        return Err("invalid clock range".into());
    }
    let data = hits(w, sd, sd, false);
    let clk = hits(r, sc, sc, false);
    let mut period = num(args, 1, None)?;
    if period <= 0. {
        let rises: Vec<_> = selected(&clk, 1).collect();
        period = median(rises.windows(2).map(|p| p[1].t - p[0].t).collect())?;
    }
    let clock: Vec<_> = selected(&clk, cd).collect();
    let mut out = vec![];
    for (j, e) in clock.iter().enumerate() {
        let t = e.t;
        if t < lo || t > hi {
            continue;
        }
        let i = if op.starts_with("setup") {
            let n = data.partition_point(|v| v.t <= t);
            if n == 0 {
                continue;
            }
            n - 1
        } else {
            data.partition_point(|v| v.t < t)
        };
        if let Some(v) = data.get(i) {
            let d = (v.t - t).abs();
            if (dd == 0 || dd == v.dir) && v.t >= lo && v.t <= hi && d <= period {
                out.push((v.t, d));
                if j + 1 == clock.len() {
                    out.push((v.t, d));
                }
            }
        }
    }
    series(out, w.unit, None)
}
fn grid(lo: f64, hi: f64, p: f64, origin: f64) -> Result<Vec<f64>, String> {
    if p <= 0. || !p.is_finite() {
        return Err("clock period must be finite and positive".into());
    }
    let a = ((lo - origin) / p - 1e-12).ceil().max(0.);
    let b = ((hi - origin) / p + 1e-12).floor();
    if b < a {
        return Ok(vec![]);
    }
    if b - a > 2e6 {
        return Err("clock grid exceeds two million edges".into());
    }
    Ok((0..=(b - a) as usize)
        .map(|i| origin + (a + i as f64) * p)
        .collect())
}
fn jitter<'a>(op: &str, w: &Trace<'a>, args: &[Value]) -> Calc<'a> {
    let (refsig, ideal, freq) = (op == "jvst_refsig", op == "jvst_ideal", op == "jvst_freq");
    let rpos = if refsig || freq {
        2
    } else if ideal {
        4
    } else {
        1
    };
    let ep = rpos + 2;
    let npos = ep + 2 + if refsig { 2 } else { 0 };
    count(args, rpos + 2, npos + 5)?;
    let mode = choice(
        args,
        0,
        "trigger",
        &["trigger", "width", "period", "cycle", "nperiod", "ncycle"],
    )?;
    let ce = direction(text(args, ep, "rise")?)?;
    let de = choice(args, ep + 1, "same", &["same", "rise", "fall"])?;
    let n = num(args, npos, Some(1.))?;
    if n.fract() != 0. || n < 1. || n > 2e6 || mode.starts_with('n') && n < 2. {
        return Err("invalid period count".into());
    }
    let n = if mode.starts_with('n') { n as usize } else { 1 };
    let forward = bool_flag(args, npos + 1, false)?;
    let flip = bool_flag(args, npos + 3, false)?;
    let pct = bool_flag(args, npos + 4, false)?;
    let rise = num(args, rpos, None)?;
    let fall = num(args, rpos + 1, None)?;
    let raw = hits(w, threshold(w, rise, pct), threshold(w, fall, pct), true);
    let ref_events = if refsig {
        let r = peer(w, args, 1)?;
        Some(hits(
            r,
            threshold(r, num(args, ep + 2, Some(rise))?, pct),
            threshold(r, num(args, ep + 3, Some(fall))?, pct),
            false,
        ))
    } else {
        None
    };
    let mut out = vec![];
    for cd in [1, -1] {
        if ce != 0 && ce != cd {
            continue;
        }
        let dd = if de == "same" { cd } else { direction(de)? };
        let mut target: Vec<_> = selected(&raw, dd).collect();
        target.dedup_by(|a, b| a.t == b.t);
        if target.is_empty() {
            continue;
        }
        let opposite: Vec<_> = selected(&raw, -dd).map(|e| e.t).collect();
        let (refs, ref_opp, period, width) = if let Some(ev) = &ref_events {
            let refs: Vec<_> = selected(ev, cd).map(|e| e.t).collect();
            if refs.len() < 2 {
                continue;
            }
            let period = median(refs.windows(2).map(|p| p[1] - p[0]).collect())?;
            (
                refs,
                selected(ev, -cd).map(|e| e.t).collect::<Vec<_>>(),
                period,
                period / 2.,
            )
        } else {
            let (origin, period, width) = if ideal {
                (
                    num(args, 1, None)?,
                    num(args, 2, None)?,
                    num(args, 3, None)?,
                )
            } else if freq {
                let f = num(args, 1, None)?;
                if f <= 0. {
                    return Err("frequency must be positive".into());
                }
                (0., 1. / f, 0.5 / f)
            } else {
                let items: Vec<_> = selected(&raw, cd).map(|e| e.t).collect();
                let n = items.len() as f64;
                if n < 2. {
                    continue;
                }
                let c = (n - 1.) / 2.;
                let y = items.iter().sum::<f64>() / n;
                let p = items
                    .iter()
                    .enumerate()
                    .map(|(i, t)| (i as f64 - c) * (t - y))
                    .sum::<f64>()
                    / (n * (n * n - 1.) / 12.);
                (0., p, p / 2.)
            };
            if !(0. < width && width < period) {
                return Err("invalid clock width or period".into());
            }
            (
                grid(
                    w.x[0],
                    *w.x.last().unwrap(),
                    period,
                    origin + if cd < 0 { width } else { 0. },
                )?,
                vec![],
                period,
                width,
            )
        };
        let bound = num(args, npos + 2, Some(period / 2.))?;
        if bound < 0. {
            return Err("negative search window".into());
        }
        let mut last = None;
        for (j, &t) in refs.iter().enumerate() {
            let k = target.partition_point(|e| e.t < t);
            let start = if forward { k } else { k.saturating_sub(1) };
            let stop = (k + 1).min(target.len());
            let Some((offset, hit)) = target[start..stop]
                .iter()
                .enumerate()
                .min_by(|(_, a), (_, b)| (a.t - t).abs().total_cmp(&(b.t - t).abs()))
            else {
                continue;
            };
            let i = start + offset;
            let eps = |x: f64| 4. * (x.abs().next_up() - x.abs());
            if hit.lo > t + bound + eps(t + bound)
                || hit.hi < t - bound - eps(t - bound)
                || last.is_some_and(|seen| i <= seen)
            {
                continue;
            }
            last = Some(i);
            if mode.starts_with('n') && i % n != 0 {
                continue;
            }
            let y = match mode {
                "trigger" => hit.t - t,
                "width" => {
                    let Some(&end) = opposite.get(opposite.partition_point(|x| *x <= hit.t)) else {
                        continue;
                    };
                    let len = if refsig {
                        let Some(&end) = ref_opp.get(ref_opp.partition_point(|x| *x <= t)) else {
                            continue;
                        };
                        end - t
                    } else if cd == 1 {
                        width
                    } else {
                        period - width
                    };
                    end - hit.t - len
                }
                "period" | "nperiod" => {
                    let Some(then) = target.get(i + n) else {
                        continue;
                    };
                    let len = if refsig {
                        let Some(&r) = refs.get(j + n) else { continue };
                        r - t
                    } else {
                        n as f64 * period
                    };
                    then.t - hit.t - len
                }
                _ => {
                    let Some(end) = target.get(i + 2 * n) else {
                        continue;
                    };
                    2. * target[i + n].t - hit.t - end.t
                }
            };
            out.push((t, if flip { -y } else { y }));
        }
    }
    out.sort_by(|a, b| a.0.total_cmp(&b.0));
    series(out, w.unit, None)
}
