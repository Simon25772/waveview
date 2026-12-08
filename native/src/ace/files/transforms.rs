use super::*;
impl State {
    pub(super) fn time_domain(&mut self, key: &str, range: &str, step: &str) -> Answer {
        let (from, to) = range.split_once(',').ok_or("expected -range start,end")?;
        let wave = self.wave(key)?;
        let file = self.file(&wave.file)?;
        let index = self
            .order
            .iter()
            .position(|id| id == &wave.file)
            .ok_or("unknown file")?;
        // RAW and Touchstone readers expose display projections of each complex channel.
        // Resolve the real/imaginary pair in this file, even if another file is active.
        let mut name = wave.name.as_str();
        let operand = match name.rsplit_once(" · ") {
            Some((base, "Re" | "Im" | "dB" | "幅值" | "相位 °"))
                if self.find(file, &format!("{base} · Re")) != NULL
                    && self.find(file, &format!("{base} · Im")) != NULL =>
            {
                name = base;
                self.single_operand(&format!("{index}|{base}"), false)?
            }
            _ => self.single_operand(key, false)?,
        };
        let (x, y) =
            super::super::formula::time_domain(operand, number(from)?, number(to)?, number(step)?)?;
        let ext = file
            .path
            .extension()
            .and_then(|s| s.to_str())
            .unwrap_or("")
            .to_ascii_lowercase();
        let prefix = if ext == "ts" || ext.starts_with('s') && ext.ends_with('p') {
            "S-Par."
        } else {
            ""
        };
        let label = format!("IFT.{index}|{prefix}{name}");
        let target = self
            .results
            .derived
            .clone()
            .filter(|id| self.files.contains_key(id))
            .unwrap_or_else(|| {
                let id = self.handle("file");
                self.files.insert(
                    id.clone(),
                    super::super::File {
                        path: "derived waveforms".into(),
                        title: "derived waveforms".into(),
                        unit: "s".into(),
                        waves: vec![],
                    },
                );
                self.order.push(id.clone());
                self.results.derived = Some(id.clone());
                id
            });
        Ok(self.publish_in(target, &label, "s".into(), Samples::Analog(x, y), 0, None))
    }

    pub(super) fn difference_wave(&mut self, a: &str, b: &str, options: &[&str]) -> Answer {
        let mut tol = 0.;
        let mut all = false;
        for opt in options {
            if *opt == "-dumpall" {
                all = true
            } else if let Some(n) = opt.strip_prefix("tol=") {
                tol = number(n)?
            } else {
                return Err("expected -dumpall or tol=number".into());
            }
        }
        if tol < 0. {
            return Err("tolerance must be nonnegative".into());
        }
        let ids = [
            self.resolve_waves(a)?.remove(0),
            self.resolve_waves(b)?.remove(0),
        ];
        let waves = [self.wave(&ids[0])?, self.wave(&ids[1])?];
        if waves
            .iter()
            .any(|w| w.analog().is_none() || w.x().is_empty())
        {
            return Err("two sampled analog waveforms are required".into());
        }
        let time = |u: &str| {
            matches!(
                u,
                "as" | "fs" | "ps" | "ns" | "us" | "µs" | "ms" | "s" | "ks"
            )
        };
        if waves[0].unit != waves[1].unit && !waves.iter().all(|w| time(&w.unit)) {
            return Err("incompatible horizontal units".into());
        }
        let lo = waves
            .iter()
            .map(|w| w.x()[0] * w.factor())
            .fold(f64::NEG_INFINITY, f64::max);
        let hi = waves
            .iter()
            .map(|w| w.x().last().unwrap() * w.factor())
            .fold(f64::INFINITY, f64::min);
        if lo > hi {
            return Err("waveforms do not overlap".into());
        }
        let mut grid = vec![lo, hi];
        for w in waves {
            grid.extend(
                w.x()
                    .iter()
                    .map(|v| v * w.factor())
                    .filter(|x| *x >= lo && *x <= hi),
            )
        }
        grid.sort_by(f64::total_cmp);
        grid.dedup();
        let mut quiet = Vec::new();
        let mut runs: Vec<(f64, f64)> = Vec::new();
        let mut last: Option<(f64, f64)> = None;
        for t in grid {
            let spans = waves.map(|w| {
                (
                    w.x().partition_point(|x| *x * w.factor() < t),
                    w.x().partition_point(|x| *x * w.factor() <= t),
                )
            });
            let has_jump = spans.iter().any(|(i, j)| j - i > 1);
            for left in [true, false] {
                if left && !has_jump {
                    continue;
                }
                let mut val = [0.; 2];
                for (i, w) in waves.iter().enumerate() {
                    let (start, end) = spans[i];
                    val[i] = if end > start {
                        w.analog().unwrap()[if left { start } else { end - 1 }]
                    } else {
                        w.at(t / w.factor())?
                            .parse()
                            .map_err(|_| "not a real sample")?
                    };
                }
                let d = val[0] - val[1];
                if !d.is_finite() {
                    return Err("nonfinite comparison sample".into());
                }
                if let Some((x, y)) = last.filter(|(x, _)| *x < t) {
                    let mut cuts = vec![x, t];
                    if d != y {
                        for b in [-tol, tol] {
                            let u = (b - y) / (d - y);
                            if (0.0..1.0).contains(&u) {
                                cuts.push(x + (t - x) * u)
                            }
                        }
                    }
                    cuts.sort_by(f64::total_cmp);
                    cuts.dedup();
                    for r in cuts.windows(2) {
                        if (y + (d - y) * ((r[0] - x + r[1] - x) / (2. * (t - x)))).abs() > tol {
                            if let Some(prev) = runs.last_mut().filter(|p| p.1 == r[0]) {
                                prev.1 = r[1]
                            } else {
                                runs.push((r[0], r[1]))
                            }
                        }
                    }
                }
                if all && !left && d.abs() <= tol {
                    quiet.push((t, 0.))
                }
                last = Some((t, d));
            }
        }
        quiet.extend(runs.into_iter().map(|(x, y)| (x, y - x)));
        quiet.sort_by(|a, b| a.0.total_cmp(&b.0));
        let key = self.create(&format!("diff_{}_{}", ids[0], ids[1]), "analog", "1")?;
        let (x, y) = quiet.into_iter().unzip();
        self.waves.get_mut(&key).unwrap().samples = Samples::Analog(x, y);
        Ok(key)
    }
}

impl State {
    pub(super) fn compose_bus(&mut self, name: &str, sources: &str) -> Answer {
        let ids = sources
            .split_whitespace()
            .map(|s| self.resolve_waves(s).map(|mut v| v.remove(0)))
            .collect::<Result<Vec<_>, _>>()?;
        if ids.len() < 2 {
            return Err("a bus requires two or more digital signals".into());
        }
        let inputs = ids
            .iter()
            .map(|k| self.wave(k))
            .collect::<Result<Vec<_>, _>>()?;
        if inputs
            .iter()
            .any(|w| w.width == 0 || w.file != inputs[0].file)
        {
            return Err("select digital signals from one dataset".into());
        }
        let width = inputs.iter().map(|w| w.width).sum::<usize>();
        if width > 4096 {
            return Err("bus width exceeds 4096 bits".into());
        }
        let unit = inputs[0].unit.clone();
        let mut times = Vec::new();
        for w in &inputs {
            times.extend_from_slice(w.x())
        }
        times.sort_by(f64::total_cmp);
        times.dedup();
        let mut x = Vec::new();
        let mut words = Vec::new();
        for t in times {
            let mut bus = String::with_capacity(width);
            for w in &inputs {
                let k = w.x().partition_point(|v| *v <= t);
                if k == 0 {
                    bus.push_str(&"x".repeat(w.width));
                    continue;
                }
                let y = w.val(k - 1);
                let fill = if y.starts_with('x') {
                    'x'
                } else if y.starts_with('z') {
                    'z'
                } else {
                    '0'
                };
                bus.extend(std::iter::repeat_n(fill, w.width.saturating_sub(y.len())));
                bus.push_str(&y);
            }
            if words.last() != Some(&bus) {
                words.push(bus);
                x.push(t)
            }
        }
        let id = self.create(name, "logic", &width.to_string())?;
        let result = self.waves.get_mut(&id).unwrap();
        result.name = name.into();
        result.unit = unit;
        result.samples = Samples::Logic(x, words);
        Ok(id)
    }
}
