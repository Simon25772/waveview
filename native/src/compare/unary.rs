use super::*;
use std::collections::VecDeque;
fn nine(v: f64) -> String {
    if v == 0. {
        return "0".into();
    }
    let exp = format!("{v:.8e}");
    let (m, e) = exp.split_once('e').unwrap();
    let power = e.parse::<i32>().unwrap();
    if !(-4..9).contains(&power) {
        return format!(
            "{}e{power:+03}",
            m.trim_end_matches('0').trim_end_matches('.')
        );
    }
    let s = format!("{v:.*}", (8 - power) as usize);
    if s.contains('.') {
        s.trim_end_matches('0').trim_end_matches('.').into()
    } else {
        s
    }
}
pub(super) fn check(
    d: &Dataset,
    reference: Option<&Dataset>,
    o: &Options,
    select: &Selection,
) -> Res<Vec<Row>> {
    let bounds_check = o.has("upper_bound") || o.has("lower_bound");
    let env = o.has("bound_sig1") || o.has("bound_sig2");
    let pattern = o.get("pattern_check");
    let mono = o.has("monotonicity_check");
    if [bounds_check, env, pattern.is_some(), mono]
        .into_iter()
        .filter(|yes| *yes)
        .count()
        != 1
    {
        return Err("select exactly one assertion type".into());
    }
    let envelope = if env {
        let r = reference.ok_or("envelope assertion requires a reference file")?;
        if r.unit != d.unit && !(time_unit(&r.unit) && time_unit(&d.unit)) {
            return Err("incompatible envelope axis units".into());
        }
        let bound = |k: &str| -> Res<&Signal> {
            let name = o.get(k).ok_or("envelope requires both boundary signals")?;
            let mut found = r
                .signals
                .iter()
                .filter(|s| s.name == name && matches!(s.y, Values::Analog(_)));
            let a = found
                .next()
                .ok_or_else(|| format!("missing envelope signal {name}"))?;
            if found.next().is_some() {
                return Err(format!("ambiguous envelope signal {name}"));
            }
            Ok(a)
        };
        Some((bound("bound_sig1")?, bound("bound_sig2")?, factor(r)))
    } else {
        None
    };
    let pattern = pattern.map(str::to_ascii_lowercase);
    if pattern
        .as_ref()
        .is_some_and(|p| p.is_empty() || p.bytes().any(|c| !b"01xz".contains(&c)))
    {
        return Err("pattern_check expects logic states 0,1,x,z".into());
    }
    let lim = [
        optional(o, "lower_bound", f64::NEG_INFINITY)?,
        optional(o, "upper_bound", f64::INFINITY)?,
    ];
    if lim[0] > lim[1] {
        return Err("lower bound exceeds upper bound".into());
    }
    let window = bounds(o, interval(d), false)?;
    let scale = factor(d);
    let mut rows = vec![];
    for s in d.signals.iter().filter(|s| select.has(s)) {
        let mut r = Row::new(&s.name, unit(d));
        if (pattern.is_some() && (!matches!(s.y, Values::Logic(_)) || bus(s)))
            || (pattern.is_none() && !matches!(s.y, Values::Analog(_)))
        {
            r.status = "ERROR";
            r.detail = "信号类型与规则不符".into();
            rows.push(r);
            continue;
        }
        let (mut previous, mut direction, mut candidate) = (None, 0i8, None);
        let mut unknown = 0;
        let mut hits = vec![];
        let mut ring = VecDeque::new();
        let i = s.x.partition_point(|t| *t < window[0] / scale);
        let j = s.x.partition_point(|t| *t <= window[1] / scale);
        for k in i..j {
            let x = s.x[k] * scale;
            match &s.y {
                Values::Logic(words) => {
                    let p = pattern.as_deref().unwrap();
                    ring.push_back((x, words[k].as_bytes()[0].to_ascii_lowercase()));
                    if ring.len() > p.len() {
                        ring.pop_front();
                    }
                    if ring.len() == p.len() && ring.iter().map(|v| v.1).eq(p.bytes()) {
                        hits.push(ring[0].0);
                        ring.clear();
                    }
                    r.points += 1;
                }
                Values::Analog(v) => {
                    let y = v[k];
                    if !y.is_finite() {
                        unknown += 1;
                        previous = None;
                        candidate = None;
                        direction = 0;
                        continue;
                    }
                    let [lo, hi] = if let Some((a, b, fs)) = envelope {
                        let Some((l, h)) = analog(a, x / fs).zip(analog(b, x / fs)) else {
                            unknown += 1;
                            continue;
                        };
                        [l.min(h), l.max(h)]
                    } else {
                        lim
                    };
                    r.points += 1;
                    if mono {
                        if let Some(last) = previous {
                            let drift = if y > last {
                                1
                            } else if y < last {
                                -1
                            } else {
                                0
                            };
                            if drift != 0 {
                                if direction == 0 {
                                    direction = drift
                                } else if direction != drift {
                                    candidate.get_or_insert(x);
                                } else if let Some(first) = candidate.take() {
                                    r.violations += 1;
                                    r.first.get_or_insert(first);
                                }
                            }
                        }
                        previous = Some(y);
                    } else if y < lo || y > hi {
                        r.violations += 1;
                        r.first.get_or_insert(x);
                        r.worst = Some(r.worst.unwrap_or(0.).max(lo - y).max(y - hi));
                    }
                }
            }
        }
        if pattern.is_some() {
            r.first = hits.first().copied();
            r.detail = if hits.is_empty() {
                "未找到模式".into()
            } else {
                format!(
                    "匹配位置 {}",
                    hits.iter().map(|x| nine(*x)).collect::<Vec<_>>().join(", ")
                )
            }
        } else if r.violations != 0 {
            r.status = "FAIL";
        }
        if (unknown > 0 || r.points == 0) && r.status == "PASS" {
            r.status = "INCOMPLETE";
            r.detail = format!("有效点 {}，未知点 {unknown}", r.points)
        }
        rows.push(r);
    }
    if rows.is_empty() {
        rows.push(Row::error(&select.label(), "未匹配到信号"))
    }
    Ok(rows)
}
