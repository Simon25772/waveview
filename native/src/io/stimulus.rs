use super::{table::engineering, Dataset, Signal, Values};

fn entries(s: &str) -> Result<Vec<f64>, String> {
    let values = s
        .split(|c: char| c.is_ascii_whitespace() || c == ',')
        .filter(|w| !w.is_empty())
        .map(engineering)
        .collect::<Result<Vec<_>, _>>()?;
    if values.iter().any(|v| !v.is_finite()) {
        return Err("Nonfinite source value".into());
    }
    Ok(values)
}
fn pwl(v: &[f64]) -> Result<Vec<(f64, f64)>, String> {
    if v.len() < 2 || v.len() % 2 != 0 {
        return Err("PWL requires time/value pairs".into());
    }
    let knots: Vec<_> = v.chunks_exact(2).map(|r| (r[0], r[1])).collect();
    if knots.windows(2).any(|r| r[0].0 > r[1].0) {
        return Err("PWL timestamps decrease".into());
    }
    Ok(knots)
}
pub(super) fn read(s: &str) -> Result<Vec<Dataset>, String> {
    let mut lines = s.lines().map(str::trim).filter(|l| !l.is_empty());
    let first = lines.clone().next().ok_or("Empty stimulus file")?;
    let end = if first.to_ascii_lowercase().starts_with("#format stimulus") {
        let mut fields = lines.next().unwrap().split_ascii_whitespace().skip(2);
        let t = engineering(fields.next().ok_or("Missing stimulus duration")?)?;
        if fields.next().is_some() || !t.is_finite() || t <= 0. {
            return Err("Invalid stimulus duration".into());
        }
        Some(t)
    } else {
        None
    };
    let mut cards = Vec::<String>::new();
    for l in lines.filter(|l| !l.starts_with(['*', '#', '.'])) {
        let l = l.split('$').next().unwrap_or("").trim();
        if l.is_empty() {
            continue;
        }
        if let Some(rest) = l.strip_prefix('+') {
            let card = cards.last_mut().ok_or("Orphaned SPICE continuation")?;
            card.push(' ');
            card.push_str(rest.trim());
        } else {
            cards.push(l.to_string())
        }
    }
    let mut signals = Vec::new();
    for line in cards {
        let mut words = line.split_ascii_whitespace();
        let name = words.next().unwrap();
        let knots = if let Some(end) = end {
            if !matches!(
                words.next().map(str::to_ascii_uppercase).as_deref(),
                Some("V") | Some("I")
            ) {
                return Err("Expected V or I stimulus".into());
            }
            let shape = words
                .next()
                .ok_or("Missing stimulus shape")?
                .to_ascii_uppercase();
            let (before, body) = line
                .split_once('=')
                .ok_or("Missing stimulus DC assignment")?;
            if !before.trim_end().to_ascii_uppercase().ends_with("DC") {
                return Err("Invalid stimulus DC assignment".into());
            }
            let body = body.trim();
            let (dc, data) = body.split_once(char::is_whitespace).unwrap_or((body, ""));
            let v = entries(data)?;
            let mut knots = match (shape.as_str(), v.as_slice()) {
                ("PWL", _) => pwl(&v)?,
                ("PULSE", [low, high, delay, rise, fall, hold, period]) => {
                    if *delay < 0.
                        || *rise < 0.
                        || *fall < 0.
                        || *hold < 0.
                        || *period <= 0.
                        || rise + fall + hold > period * (1. + 1e-12)
                    {
                        return Err("Invalid pulse timing".into());
                    }
                    let n = ((end - delay) / period).ceil().max(0.);
                    if n > 400_000. {
                        return Err("More than 400000 pulse cycles".into());
                    }
                    let mut k = vec![(0., *low)];
                    for i in 0..n as usize {
                        let t = delay + i as f64 * period;
                        k.extend([
                            (t, *low),
                            (t + rise, *high),
                            (t + rise + hold, *high),
                            (t + rise + hold + fall, *low),
                        ]);
                    }
                    k
                }
                ("SIN", v) if (3..=6).contains(&v.len()) => {
                    let delay = v.get(3).copied().unwrap_or(0.);
                    let damp = v.get(4).copied().unwrap_or(0.);
                    let phi = v.get(5).copied().unwrap_or(0.).to_radians();
                    let f = v[2];
                    if f <= 0. || delay < 0. || damp < 0. {
                        return Err("Invalid sine timing".into());
                    }
                    let n = (end * f * 64.).ceil().max(256.);
                    if n > 1e6 {
                        return Err("More than one million sine samples".into());
                    }
                    (0..=n as usize)
                        .map(|i| {
                            let t = end * i as f64 / n;
                            let u = (t - delay).max(0.);
                            (
                                t,
                                v[0] + v[1]
                                    * (-u * damp).exp()
                                    * (std::f64::consts::TAU * f * u + phi).sin(),
                            )
                        })
                        .collect()
                }
                _ => return Err("Unsupported stimulus shape or parameters".into()),
            };
            if knots[0].0 > 0. {
                knots.insert(
                    0,
                    (
                        0.,
                        if dc.eq_ignore_ascii_case("NA") {
                            knots[0].1
                        } else {
                            engineering(dc)?
                        },
                    ),
                )
            }
            let n = knots.partition_point(|v| v.0 <= end);
            if n == 0 {
                return Err("No stimulus samples in requested range".into());
            }
            let (x, mut y) = knots[n - 1];
            if let Some(&(t, z)) = knots.get(n) {
                if x < end {
                    y += (z - y) * (end - x) / (t - x)
                }
            }
            knots.truncate(n);
            if x < end {
                knots.push((end, y))
            }
            knots
        } else {
            if !matches!(name.as_bytes()[0].to_ascii_lowercase(), b'v' | b'i') {
                continue;
            }
            let upper = line.to_ascii_uppercase();
            let Some(pos) = upper.find("PWL") else {
                continue;
            };
            let body = line[pos + 3..]
                .trim()
                .strip_prefix('(')
                .and_then(|s| s.strip_suffix(')'))
                .ok_or("Expected literal SPICE PWL arguments")?;
            pwl(&entries(body)?)?
        };
        let (x, y): (Vec<_>, Vec<_>) = knots.into_iter().unzip();
        signals.push(Signal {
            name: name.into(),
            x: x.into(),
            y: Values::Analog(y),
        });
    }
    if signals.is_empty() {
        return Err("No literal PWL or stimulus sources".into());
    }
    Ok(vec![Dataset {
        name: if end.is_some() { "Stimulus" } else { "PWL" }.into(),
        unit: "s".into(),
        signals,
    }])
}
