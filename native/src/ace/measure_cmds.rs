//! ACE measurement commands, including derived waveform output and sweep-indexed statistics.
use super::{analysis, list, Answer, Samples, State, Wave, NULL};
use rustfft::num_complex::Complex64;
use std::collections::BTreeMap;

type Res<T> = Result<T, String>;
type Point = (f64, f64);
fn scalar(text: &str) -> Res<f64> {
    let v = text.trim();
    for suffix in ["Hz", "s", "S", "V", "A"] {
        if let Some(b) = v.strip_suffix(suffix) {
            return super::number(b);
        }
    }
    super::number(v)
}
fn limits(s: &str) -> Res<[f64; 2]> {
    let v = s
        .split(|c: char| c == ',' || c.is_whitespace())
        .filter(|v| !v.is_empty())
        .map(scalar)
        .collect::<Res<Vec<_>>>()?;
    match v.as_slice() {
        [a, b] if a <= b => Ok([*a, *b]),
        _ => Err("expected ascending pair of finite bounds".into()),
    }
}
#[derive(Default)]
struct Opts(BTreeMap<String, String>);
impl Opts {
    fn read(words: &[&str], keys: &[&str], flags: &[&str]) -> Res<Self> {
        let mut o = Self::default();
        let mut i = 0;
        while i < words.len() {
            let k = words[i];
            i += 1;
            if o.0.contains_key(k) {
                return Err(format!("duplicate measurement option {k}"));
            }
            if flags.contains(&k) {
                o.0.insert(k.into(), String::new());
                continue;
            }
            if !keys.contains(&k) || i == words.len() {
                return Err(format!("invalid measurement option {k}"));
            }
            let mut v = words[i].to_owned();
            i += 1;
            if matches!(k, "-xrange" | "-refxrange" | "-yrange")
                && !v.contains(|c: char| c == ',' || c.is_whitespace())
                && i < words.len()
                && !keys.contains(&words[i])
                && !flags.contains(&words[i])
            {
                v.push(',');
                v.push_str(words[i]);
                i += 1
            }
            if k == "-outstyle" {
                if v == "list" {
                    v = "y".into();
                    if i < words.len() && matches!(words[i], "x" | "y" | "xy") {
                        v = words[i].into();
                        i += 1
                    }
                } else if v != "waveform" {
                    return Err("expected list x|y|xy or waveform".into());
                }
            }
            o.0.insert(k.into(), v);
        }
        Ok(o)
    }
    fn get<'a>(&'a self, k: &str, default: &'a str) -> &'a str {
        self.0.get(k).map(String::as_str).unwrap_or(default)
    }
    fn validate(&self, k: &str, values: &[&str]) -> Res<()> {
        if self.0.get(k).is_some_and(|v| !values.contains(&v.as_str())) {
            return Err(format!("invalid {k}"));
        }
        Ok(())
    }
    fn bounds(&self, w: &Wave, key: &str) -> Res<[f64; 2]> {
        if let Some(v) = self.0.get(key) {
            limits(v)
        } else {
            Ok(w.x()
                .first()
                .zip(w.x().last())
                .map_or([0., 0.], |(a, b)| [a * w.factor(), b * w.factor()]))
        }
    }
}
struct Data<'a> {
    wave: &'a Wave,
    bounds: [f64; 2],
}
impl<'a> Data<'a> {
    fn new(w: &'a Wave, bounds: [f64; 2]) -> Res<Self> {
        if w.width > 1 {
            return Err("an analog or one-bit digital waveform is required".into());
        }
        Ok(Self { wave: w, bounds })
    }
    fn y(&self, i: usize) -> f64 {
        self.wave.analog().map_or_else(
            || match self.wave.val(i).as_str() {
                "0" => 0.,
                "1" => 1.,
                _ => f64::NAN,
            },
            |v| v[i],
        )
    }
    fn x(&self, i: usize) -> f64 {
        self.wave.x()[i] * self.wave.factor()
    }
    fn sample(&self, t: f64) -> f64 {
        if self.wave.x().is_empty() {
            return f64::NAN;
        }
        let t = t / self.wave.factor();
        if let Some(y) = self.wave.analog() {
            return analysis::interpolate(self.wave.x(), y, t).unwrap_or(f64::NAN);
        }
        self.wave
            .x()
            .partition_point(|v| *v <= t)
            .checked_sub(1)
            .map_or(f64::NAN, |i| self.y(i))
    }
    fn slice(&self) -> std::ops::Range<usize> {
        let xs = self.wave.x();
        let f = self.wave.factor();
        xs.partition_point(|x| *x * f < self.bounds[0])
            ..xs.partition_point(|x| *x * f <= self.bounds[1])
    }
    // Clip once at the boundaries. Duplicate coordinates inside the window preserve vertical edges.
    fn visit(&self, mut apply: impl FnMut(f64, f64)) -> Res<()> {
        if self.wave.x().is_empty() {
            return Err("empty measurement waveform".into());
        }
        let first = self.bounds[0].max(self.x(0));
        let last = if self.wave.width == 0 {
            self.bounds[1].min(self.x(self.wave.x().len() - 1))
        } else {
            self.bounds[1]
        };
        if first > last {
            return Err("measurement range has no samples".into());
        }
        apply(first, self.sample(first));
        let mut at = first;
        for i in self.slice() {
            let x = self.x(i);
            if x > first && x <= last {
                apply(x, self.y(i));
                at = x
            }
        }
        if last > at {
            apply(last, self.sample(last))
        }
        Ok(())
    }
    fn extrema(&self) -> Res<[f64; 2]> {
        let mut e = [f64::INFINITY, f64::NEG_INFINITY];
        self.visit(|_, y| {
            if y.is_finite() {
                e = [e[0].min(y), e[1].max(y)]
            }
        })?;
        if e[0] > e[1] {
            return Err("no finite measurement samples".into());
        }
        Ok(e)
    }
    fn measured(&self, op: &str) -> Res<Option<f64>> {
        let mut e = [f64::INFINITY, f64::NEG_INFINITY];
        let mut duration = 0.;
        let mut area = 0.;
        let mut prev: Option<Point> = None;
        let step = self.wave.width > 0;
        self.visit(|x, y| {
            if y.is_finite() {
                e = [e[0].min(y), e[1].max(y)]
            }
            if let Some((t, v)) = prev {
                if v.is_finite() && (step || y.is_finite()) {
                    let dt = x - t;
                    duration += dt;
                    area += dt * if step { v } else { v / 2. + y / 2. }
                }
            }
            prev = Some((x, y))
        })?;
        if e[0] > e[1] {
            return Err("no finite measurement samples".into());
        }
        Ok(match op {
            "max" => Some(e[1]),
            "min" => Some(e[0]),
            "peak2peak" => Some(e[1] - e[0]),
            _ => (duration > 0.).then_some(area / duration),
        })
    }
    fn level(&self, o: &Opts, key: &str, default: f64) -> Res<f64> {
        o.validate("-ytype", &["level", "percent", "percentage"])?;
        let requested = o.0.get(key).map(|v| scalar(v)).transpose()?;
        if let Some(v) = requested {
            if o.get("-ytype", "level") == "level" {
                return Ok(v);
            }
        }
        let [lo, hi] = if let Some(v) = o.0.get("-yrange") {
            limits(v)?
        } else {
            self.extrema()?
        };
        Ok(lo + (hi - lo) * requested.unwrap_or(default) / 100.)
    }
    fn runs(&self, level: f64) -> Vec<[Vec<f64>; 2]> {
        let mut runs = vec![];
        let mut run = [vec![], vec![]];
        let mut prev: Option<Point> = None;
        let ix = self.slice();
        let xs = self.wave.x();
        let start = ix.start.saturating_sub(1);
        let end = (ix.end + 1).min(xs.len());
        for i in start..end {
            if self.wave.width > 0 && xs.get(i + 1) == Some(&xs[i]) {
                continue;
            }
            let (x, y) = (self.x(i), self.y(i));
            if !y.is_finite() {
                if prev.take().is_some() {
                    runs.push(std::mem::take(&mut run));
                }
                continue;
            }
            if let Some((a, v)) = prev {
                let side = if v < level && level <= y {
                    Some(0)
                } else if y < level && level <= v {
                    Some(1)
                } else {
                    None
                };
                if let Some(k) = side {
                    let edge = if self.wave.width > 0 || a == x {
                        x
                    } else {
                        let dy: f64 = y - v;
                        let ratio = if dy.is_finite() {
                            (level - v) / dy
                        } else {
                            (level / 2. - v / 2.) / (y / 2. - v / 2.)
                        };
                        a + (x - a) * ratio
                    };
                    if edge >= self.bounds[0]
                        && edge <= self.bounds[1]
                        && run[k].last() != Some(&edge)
                    {
                        run[k].push(edge)
                    }
                }
            }
            prev = Some((x, y));
        }
        if prev.is_some() {
            runs.push(run)
        }
        runs
    }
}
fn sides<'a>(a: &[f64], b: &'a [f64], reset: &[f64], mut keep: impl FnMut(f64, f64)) {
    for &start in a {
        let Some(&stop) = b.get(b.partition_point(|x| *x < start)) else {
            break;
        };
        if reset
            .get(reset.partition_point(|t| *t <= start))
            .is_none_or(|t| *t >= stop)
        {
            keep(start, stop)
        }
    }
}
fn side(s: &str, k: usize) -> bool {
    s == "either" || k == 0 && matches!(s, "rise" | "up") || k == 1 && matches!(s, "fall" | "down")
}
fn events(source: &Data, op: &str, o: &Opts) -> Res<Vec<Point>> {
    let mut rows = vec![];
    let trigger = o.get(
        "-trigger",
        if matches!(op, "freq" | "period") {
            "rise"
        } else {
            "either"
        },
    );
    o.validate("-trigger", &["rise", "fall", "either"])?;
    if matches!(op, "slewrate" | "risefall") {
        let lo = source.level(o, "-y1", 10.)?;
        let hi = source.level(o, "-y2", 90.)?;
        if lo >= hi {
            return Err("rise/fall levels must increase".into());
        }
        o.validate("-edgetype", &["up", "down", "either"])?;
        for (low, high) in source.runs(lo).into_iter().zip(source.runs(hi)) {
            for k in 0..2 {
                if !side(trigger, k) || !side(o.get("-edgetype", "either"), k) {
                    continue;
                }
                let (a, b, r, dy) = if k == 0 {
                    (&low[0], &high[0], &low[1], hi - lo)
                } else {
                    (&high[1], &low[1], &high[0], lo - hi)
                };
                sides(a, b, r, |x, y| {
                    if y != x || op == "risefall" {
                        rows.push((
                            x,
                            if op == "slewrate" {
                                dy / (y - x)
                            } else {
                                y - x
                            },
                        ))
                    }
                });
            }
        }
        return Ok(rows);
    }
    if op == "threshold" && !o.0.contains_key("-y") {
        return Err("threshold requires -y".into());
    }
    let level = source.level(o, "-y", 50.)?;
    o.validate("-pulsetype", &["up", "down", "either"])?;
    for run in source.runs(level) {
        let [up, down] = &run;
        match op {
            "threshold" => {
                for (k, e) in run.iter().enumerate() {
                    if side(trigger, k) {
                        rows.extend(e.iter().map(|&t| (t, level)))
                    }
                }
            }
            "period" | "freq" => {
                let e = if trigger == "fall" || trigger == "either" && up.len() < 2 {
                    down
                } else {
                    up
                };
                for w in e.windows(2) {
                    let p = w[1] - w[0];
                    if p > 0. {
                        rows.push((w[1], if op == "freq" { 1. / p } else { p }))
                    }
                }
            }
            "width" => {
                for k in 0..2 {
                    if side(o.get("-pulsetype", "either"), k) {
                        sides(&run[k], &run[1 - k], &run[k], |a, b| rows.push((a, b - a)))
                    }
                }
            }
            "duty" => {
                for x in up.windows(2) {
                    if let Some(&f) = down.get(down.partition_point(|t| *t < x[0])) {
                        if f > x[0] && f <= x[1] {
                            let d = 100. * (f - x[0]) / (x[1] - x[0]);
                            rows.push((
                                x[1],
                                if o.0.contains_key("-negative") {
                                    100. - d
                                } else {
                                    d
                                },
                            ))
                        }
                    }
                }
            }
            _ => return Err("unsupported event measurement".into()),
        }
    }
    if op == "threshold" && source.wave.width == 0 && side(trigger, 1) {
        let n = source.wave.x().len();
        for i in source.slice().filter(|i| *i > 0 && *i + 1 < n) {
            if source.y(i) == level
                && source.y(i - 1) > level
                && source.y(i + 1) < level
                && source.x(i) > source.bounds[0]
                && source.x(i) < source.bounds[1]
            {
                rows.push((source.x(i), level))
            }
        }
    }
    Ok(rows)
}
fn delay_two(a: &Data, b: &Data, o: &Opts) -> Res<Vec<Point>> {
    o.validate("-trigger", &["rise", "fall", "either"])?;
    o.validate(
        "-reftrigger",
        &["rise", "fall", "either", "same", "opposite"],
    )?;
    o.validate("-premise", &["positive", "negative", "either"])?;
    let mut premise = o.get("-premise", "either");
    if premise == "either" && o.0.contains_key("-closestedge") {
        premise = "positive"
    }
    let r = b.runs(b.level(o, "-y2", 50.)?);
    let mut rows = vec![];
    for k in 0..2 {
        if !side(o.get("-trigger", "either"), k) {
            continue;
        }
        let mut refs = vec![];
        for p in 0..2 {
            let trigger = o.get("-reftrigger", "either");
            if (trigger == "same" && p == k)
                || (trigger == "opposite" && p != k)
                || side(trigger, p)
            {
                refs.extend(r.iter().flat_map(|run| run[p].iter().copied()));
            }
        }
        refs.sort_by(f64::total_cmp);
        for run in a.runs(a.level(o, "-y1", 50.)?) {
            for &x in &run[k] {
                let j = refs.partition_point(|t| *t < x);
                let before = j.checked_sub(1).map(|i| refs[i]);
                let after = refs.get(j).copied();
                let p = match premise {
                    "positive" if after == Some(x) => after,
                    "positive" => before,
                    "negative" => after,
                    _ => before
                        .into_iter()
                        .chain(after)
                        .min_by(|u, v| (x - u).abs().total_cmp(&(x - v).abs())),
                };
                if let Some(t) = p {
                    rows.push((x, x - t))
                }
            }
        }
    }
    Ok(rows)
}
fn crossing(a: &Data, b: &Data) -> Vec<Point> {
    let (Some((&a0, &a1)), Some((&b0, &b1))) = (
        a.wave.x().first().zip(a.wave.x().last()),
        b.wave.x().first().zip(b.wave.x().last()),
    ) else {
        return vec![];
    };
    let lo = a.bounds[0]
        .max(a0 * a.wave.factor())
        .max(b0 * b.wave.factor());
    let hi = a.bounds[1]
        .min(a1 * a.wave.factor())
        .min(b1 * b.wave.factor());
    if hi < lo {
        return vec![];
    }
    let mut axes = vec![lo, hi];
    for w in [a, b] {
        axes.extend(
            w.wave
                .x()
                .iter()
                .map(|x| x * w.wave.factor())
                .filter(|x| *x >= lo && *x <= hi),
        )
    }
    axes.sort_by(f64::total_cmp);
    axes.dedup();
    let mut rows = vec![];
    let mut prev: Option<Point> = None;
    for x in axes {
        let y = a.sample(x);
        let d = y - b.sample(x);
        if !d.is_finite() {
            prev = None;
            continue;
        }
        if d == 0. {
            rows.push((x, y))
        } else if let Some((t, v)) = prev {
            if d * v < 0. {
                let at = if a.wave.width > 0 || b.wave.width > 0 {
                    x
                } else {
                    t + (x - t) * (-v / (d - v))
                };
                rows.push((at, a.sample(at)))
            }
        }
        prev = Some((x, d))
    }
    rows
}

impl State {
    fn meas_handle(&self, key: &str) -> Answer {
        self.resolve_waves(key)?
            .into_iter()
            .next()
            .ok_or_else(|| format!("unknown wave {key}"))
    }
    fn meas_traces(&self, key: &str) -> Res<Vec<String>> {
        if self.families.contains_key(key) {
            return self.resolve_waves(key);
        }
        let id = self.meas_handle(key)?;
        let w = self.wave(&id)?;
        let members = self.sweep_members(&w.file);
        if members.len() < 2 {
            return Ok(vec![id]);
        }
        Ok(members
            .into_iter()
            .map(|f| self.find(&self.files[f], &w.name))
            .filter(|w| w != NULL)
            .collect())
    }
    fn meas_trace(&self, key: &str, opts: &Opts) -> Answer {
        if let Some(i) = opts.0.get("-trace") {
            return self
                .meas_traces(key)?
                .get(i.parse::<usize>().map_err(|_| "invalid trace index")?)
                .cloned()
                .ok_or_else(|| "trace index out of range".into());
        }
        self.meas_handle(key)
    }
    fn missing_measure(&self, op: &str) -> Answer {
        if self.measure_fail_null {
            Ok(NULL.into())
        } else {
            Err(format!("sx_meas_{op} found no matching result"))
        }
    }
    fn meas_points(&mut self, name: &str, points: Vec<Point>) -> Answer {
        let handle = self.create(name, "real", "1")?;
        let (x, y) = points.into_iter().unzip();
        self.waves.get_mut(&handle).unwrap().samples = Samples::Analog(x, y);
        Ok(handle)
    }
    fn meas_output(&mut self, op: &str, id: &str, mut points: Vec<Point>, opts: &Opts) -> Answer {
        points.sort_by(|a, b| a.0.total_cmp(&b.0));
        let mode = opts.get("-outstyle", "waveform");
        if mode == "waveform" {
            if points.is_empty() {
                return self.missing_measure(op);
            }
            let label = match op {
                "freq" => "FVST".into(),
                "delay2" => "DELAY".into(),
                _ => op.to_uppercase(),
            };
            return self.meas_points(&format!("{label}_{}", self.wave(id)?.name), points);
        }
        let render = |(x, y): Point| match mode {
            "x" => x.to_string(),
            "xy" => list([x.to_string(), y.to_string()]),
            _ => y.to_string(),
        };
        let count = opts.get("-count", "all");
        if points.is_empty() || matches!(count, "all" | "0") {
            return Ok(list(points.into_iter().map(render)));
        }
        let n = if count == "last" {
            points.len() as i64
        } else {
            count.parse().map_err(|_| "invalid measurement count")?
        };
        Ok((n > 0)
            .then(|| points.get(n as usize - 1))
            .flatten()
            .copied()
            .map(render)
            .unwrap_or_default())
    }
    fn meas_freq_domain(&self, op: &str, key: &str, args: &[&str]) -> Answer {
        let mut flags = vec!["-trace", "-basedeg"];
        if op == "phase_m" {
            flags.push("-phase")
        }
        let cutoff = matches!(op, "lowpass" | "highpass");
        if cutoff {
            flags = vec!["-y", "-offset", "-yview"]
        }
        let o = Opts::read(args, &flags, &[])?;
        let id = self.meas_trace(key, &o)?;
        let w = self.wave(&id)?;
        let base = w.name.rsplit_once(" · ").map_or(&*w.name, |(b, _)| b);
        let companion = |suffix: &str| -> Option<&Wave> {
            self.files[&w.file]
                .waves
                .iter()
                .map(|id| &self.waves[id])
                .find(|s| s.name == format!("{base} · {suffix}"))
        };
        let (real, imag) = if w.imag.is_none() {
            (companion("Re").unwrap_or(w), companion("Im"))
        } else {
            (w, None)
        };
        let re = real
            .analog()
            .ok_or("frequency measurements require numeric samples")?;
        let direct = real.imag.as_deref();
        let mut grid = std::borrow::Cow::Borrowed(real.x());
        if let Some(other) = imag {
            if other.x() != real.x() {
                let (Some((&a, &b)), Some((&c, &d))) = (
                    real.x().first().zip(real.x().last()),
                    other.x().first().zip(other.x().last()),
                ) else {
                    return self.missing_measure(op);
                };
                let mut xs: Vec<_> = real
                    .x()
                    .iter()
                    .chain(other.x())
                    .copied()
                    .filter(|x| *x >= a.max(c) && *x <= b.min(d))
                    .collect();
                xs.sort_by(f64::total_cmp);
                xs.dedup();
                grid = std::borrow::Cow::Owned(xs)
            }
        }
        let aligned = matches!(grid, std::borrow::Cow::Borrowed(_));
        let complex = grid.iter().enumerate().map(|(i, &x)| {
            let r = if aligned {
                re[i]
            } else {
                analysis::interpolate(real.x(), re, x).unwrap_or(f64::NAN)
            };
            let im = if let Some(im) = direct {
                im[i]
            } else if let Some(other) = imag {
                let vals = other.analog().unwrap_or(&[]);
                if aligned {
                    vals.get(i).copied().unwrap_or(f64::NAN)
                } else {
                    analysis::interpolate(other.x(), vals, x).unwrap_or(f64::NAN)
                }
            } else {
                0.
            };
            Complex64::new(r, im)
        });
        let value = if cutoff {
            o.validate(
                "-yview",
                &["magnitude", "dbm", "db10", "db", "phase", "real", "imag"],
            )?;
            let y = scalar(o.0.get("-y").ok_or("cutoff requires -y")?)?
                + scalar(o.get("-offset", "0"))?;
            let mode = o.get("-yview", "magnitude");
            let vals = complex.map(|z| match mode {
                "dbm" => 10. * z.norm().log10() + 30.,
                "db10" => 10. * z.norm().log10(),
                "db" => 20. * z.norm().log10(),
                "phase" => z.arg().to_degrees(),
                "real" => z.re,
                "imag" => z.im,
                _ => z.norm(),
            });
            let mut prev: Option<Point> = None;
            let mut result = None;
            for (&x, v) in grid.iter().zip(vals) {
                if let Some((t, a)) = prev {
                    let cross = if op == "highpass" {
                        a < y && y <= v
                    } else {
                        a > y && y >= v
                    };
                    if cross && f64::is_finite(a) && v.is_finite() {
                        result = Some((t + (x - t) * ((y - a) / (v - a))) * real.factor());
                        break;
                    }
                }
                prev = Some((x, v))
            }
            result
        } else {
            o.validate("-phase", &["degree", "radians"])?;
            let base = if scalar(o.get("-basedeg", "1"))? == 0. {
                0.
            } else {
                -180.
            };
            analysis::rf::first_margin(complex, op, base).map(|v| {
                if o.get("-phase", "degree") == "radians" {
                    v.to_radians()
                } else {
                    v
                }
            })
        };
        match value {
            Some(v) => Ok(v.to_string()),
            None => self.missing_measure(op),
        }
    }
    pub(super) fn measure_command(&mut self, args: &[&str]) -> Answer {
        if args == ["sx_meas_fail_return_NULL"] {
            self.measure_fail_null = true;
            return Ok(String::new());
        }
        if let ["sx_reduce", key, tol] = args {
            return self.meas_reduce(key, scalar(tol)?);
        }
        if let ["sx_wf_derivative", key] = args {
            let id = self.meas_handle(key)?;
            return self.equation(&format!("derivative({id})"));
        }
        if let ["sx_meas_delay", a, b, ta, tb, ba, bb] = args {
            let mut cuts = [0.; 2];
            for (index, (id, t, range)) in [(a, ta, ba), (b, tb, bb)].into_iter().enumerate() {
                let handle = self.meas_handle(id)?;
                let wave = Data::new(self.wave(&handle)?, limits(range)?)?;
                let Some(x) = wave
                    .runs(scalar(t)?)
                    .into_iter()
                    .flatten()
                    .flatten()
                    .min_by(f64::total_cmp)
                else {
                    return self.missing_measure("delay");
                };
                cuts[index] = x
            }
            return Ok((cuts[1] - cuts[0]).to_string());
        }
        let [command, key, words @ ..] = args else {
            return Err("missing measurement arguments".into());
        };
        let op = command
            .strip_prefix("sx_meas_")
            .ok_or("invalid measurement arguments")?;
        if matches!(op, "lowpass" | "highpass" | "gain_m" | "phase_m") {
            return self.meas_freq_domain(op, key, words);
        }
        if op == "yield" {
            return self.meas_yield(key, words);
        }
        let mut keys = vec!["-trace", "-xrange"];
        let mut flags = vec![];
        match op {
            "min" | "max" | "average" | "peak2peak" | "baseline" | "topline" => {}
            "threshold" => keys.extend(["-y", "-trigger"]),
            "period" | "freq" => keys.extend(["-y", "-ytype", "-yrange", "-trigger"]),
            "width" => keys.extend(["-y", "-ytype", "-yrange", "-pulsetype"]),
            "duty" => {
                keys.extend(["-y", "-ytype", "-yrange"]);
                flags.push("-negative")
            }
            "risefall" | "slewrate" => {
                keys.extend(["-y1", "-y2", "-ytype", "-yrange", "-edgetype", "-trigger"])
            }
            "delay2" => {
                keys.extend([
                    "-y1",
                    "-y2",
                    "-ytype",
                    "-yrange",
                    "-refwave",
                    "-trigger",
                    "-reftrigger",
                    "-refxrange",
                    "-premise",
                ]);
                flags.push("-closestedge")
            }
            "crossing" => keys.push("-refwave"),
            _ => return Err(format!("invalid arguments for {command}")),
        }
        let basic = matches!(
            op,
            "min" | "max" | "average" | "peak2peak" | "baseline" | "topline"
        );
        if !basic {
            keys.extend(["-outstyle", "-count"])
        }
        let o = Opts::read(words, &keys, &flags)?;
        let id = self.meas_trace(key, &o)?;
        let w = self.wave(&id)?;
        let bounds = o.bounds(w, "-xrange")?;
        let data = Data::new(w, bounds)?;
        if basic {
            if matches!(op, "baseline" | "topline") {
                return Ok(data.extrema()?[usize::from(op == "topline")].to_string());
            }
            if w.analog().is_some() {
                let range =
                    o.0.contains_key("-xrange")
                        .then_some((bounds[0], bounds[1]));
                if let Ok(m) = w.metrics(range) {
                    let v = match op {
                        "max" => m.max,
                        "min" => m.min,
                        "average" => m.average,
                        _ => m.max - m.min,
                    };
                    if v.is_finite() && (op != "average" || bounds[1] > bounds[0]) {
                        return Ok(v.to_string());
                    }
                }
            }
            return match data.measured(op)? {
                Some(v) => Ok(v.to_string()),
                None => self.missing_measure(op),
            };
        }
        let points = if matches!(op, "delay2" | "crossing") {
            let target = self.meas_handle(
                o.0.get("-refwave")
                    .ok_or("reference measurement requires -refwave")?,
            )?;
            let w = self.wave(&target)?;
            let b = Data::new(w, o.bounds(w, "-refxrange")?)?;
            if op == "delay2" {
                delay_two(&data, &b, &o)?
            } else {
                crossing(&data, &b)
            }
        } else {
            events(&data, op, &o)?
        };
        self.meas_output(op, &id, points, &o)
    }
    fn meas_yield(&mut self, key: &str, words: &[&str]) -> Answer {
        let mut words = words.to_vec();
        let (mut output, mut metric, mut xkind) = ("list", "yield", "index");
        if let Some(i) = words.iter().position(|k| *k == "-outstyle") {
            let length = match &words[i..] {
                ["-outstyle", "list", m, ..] => {
                    metric = *m;
                    3
                }
                ["-outstyle", "waveform", "xval", x, "yval", m, ..] => {
                    output = "waveform";
                    xkind = *x;
                    metric = *m;
                    6
                }
                _ => return Err("invalid yield -outstyle".into()),
            };
            words.drain(i..i + length);
        }
        if !matches!(metric, "yield" | "npass" | "nfail" | "cpk" | "dpu")
            || output == "waveform"
                && (!matches!(xkind, "parameter" | "index") || matches!(metric, "npass" | "nfail"))
        {
            return Err("invalid yield metric or x coordinate type".into());
        }
        let o = Opts::read(
            &words,
            &["-trace", "-xrange", "-y1", "-y2", "-ytype", "-yrange"],
            &[],
        )?;
        self.meas_trace(key, &o)?;
        let handles = self.meas_traces(key)?;
        let mut values = vec![];
        let mut params = vec![];
        for h in &handles {
            let w = self.wave(h)?;
            params.push(Self::sweep_params(&self.files[&w.file]));
            let d = Data::new(w, o.bounds(w, "-xrange")?)?;
            let (lo, hi) = (d.level(&o, "-y1", 0.)?, d.level(&o, "-y2", 100.)?);
            if lo > hi {
                return Err("yield limits must increase".into());
            }
            let mut count = 0.;
            let mut pass = 0.;
            let mut mean = 0.;
            let mut ss = 0.;
            for y in d.slice().map(|i| d.y(i)).filter(|v| v.is_finite()) {
                count += 1.;
                if lo <= y && y <= hi {
                    pass += 1.
                }
                let delta = y - mean;
                mean += delta / count;
                ss += delta * (y - mean)
            }
            if count == 0. {
                return Err("no finite samples for yield".into());
            }
            let sd = if count > 1. {
                (ss / (count - 1.)).sqrt()
            } else {
                0.
            };
            let dist = (hi - mean).min(mean - lo);
            values.push(match metric {
                "npass" => pass,
                "nfail" => count - pass,
                "cpk" => dist / (3. * sd),
                "dpu" if sd == 0. => f64::NAN,
                "dpu" => {
                    gaussian_tail((hi - mean).abs() / sd) + gaussian_tail((lo - mean).abs() / sd)
                }
                _ => pass / count,
            });
        }
        if output == "list" {
            return Ok(list([list(
                values.into_iter().map(|v| list([v.to_string()])),
            )]));
        }
        let has_params = params.iter().all(|p| p.len() == 1);
        if xkind == "parameter" && !has_params {
            return Err("parameter output requires a one-dimensional sweep".into());
        }
        let mut rows = values
            .into_iter()
            .enumerate()
            .map(|(i, v)| (if has_params { params[i][0].1 } else { i as f64 }, v))
            .collect::<Vec<_>>();
        rows.sort_by(|a, b| a.0.total_cmp(&b.0));
        let id = self.meas_handle(key)?;
        self.meas_points(
            &format!("{}_{}", metric.to_uppercase(), self.wave(&id)?.name),
            rows,
        )
    }
    fn meas_reduce(&mut self, source: &str, tolerance: f64) -> Answer {
        let id = self.meas_handle(source)?;
        let w = self.wave(&id)?;
        let xs = w.x();
        let indices = if let Some(y) = w.analog() {
            reduce_indices(xs, y, tolerance)
        } else {
            (0..xs.len()).collect()
        };
        let times = indices.iter().map(|&i| xs[i]).collect();
        let data = if let Some(y) = w.analog() {
            Samples::Analog(times, indices.iter().map(|&i| y[i]).collect())
        } else {
            Samples::Logic(times, indices.iter().map(|&i| w.val(i)).collect())
        };
        let imag = w
            .imag
            .as_ref()
            .map(|im| indices.iter().map(|&i| im[i]).collect());
        let (name, unit, width, direct, yunit) = (
            w.name.clone(),
            w.unit.clone(),
            w.width,
            w.direct_complex,
            w.yunit.clone(),
        );
        // A reduced result has its own file object and can be closed independently.
        let previous_user = self.user.take();
        let result = self.create(&name, "real", "1");
        self.user = previous_user;
        let result = result?;
        let w = self.waves.get_mut(&result).unwrap();
        self.files.get_mut(&w.file).unwrap().unit = unit.clone();
        w.name = name;
        w.unit = unit;
        w.width = width;
        w.samples = data;
        w.imag = imag;
        w.direct_complex = direct;
        w.yunit = yunit;
        Ok(result)
    }
}

// Q(1/2, z²/2)/2. Use the gamma series near zero and the upper-tail
// continued fraction beyond it, where subtracting the lower tail loses precision.
fn gaussian_tail(z: f64) -> f64 {
    let x = 0.5 * z * z;
    if x == 0. {
        return 0.5;
    }
    if x > 745. {
        return 0.;
    }
    let scale = (0.5 * x.ln() - x - 0.5 * std::f64::consts::PI.ln()).exp();
    if x < 1.5 {
        let mut term = 2.;
        let mut sum = term;
        for n in 1..256 {
            term *= x / (0.5 + n as f64);
            sum += term;
            if term.abs() <= sum.abs() * f64::EPSILON {
                break;
            }
        }
        return 0.5 * (1. - scale * sum);
    }
    let mut denominator = x + 0.5;
    let mut c = 1e300;
    let mut d = 1. / denominator;
    let mut fraction = d;
    for n in 1..256 {
        let k = n as f64;
        let numerator = k * (0.5 - k);
        denominator += 2.;
        d = 1. / (denominator + numerator * d);
        c = denominator + numerator / c;
        let delta = c * d;
        fraction *= delta;
        if (delta - 1.).abs() <= 2. * f64::EPSILON {
            break;
        }
    }
    0.5 * scale * fraction
}
fn reduce_indices(xs: &[f64], ys: &[f64], tol: f64) -> Vec<usize> {
    if tol <= 0. || xs.len() < 3 {
        return (0..xs.len()).collect();
    }
    let mut keep = vec![false; xs.len()];
    let mut pending = vec![];
    let mut start = None;
    for (i, &y) in ys.iter().enumerate() {
        if !y.is_finite() {
            if let Some(first) = start.take() {
                pending.push((first, i - 1))
            }
            keep[i] = true
        } else if start.is_none() {
            start = Some(i)
        } else if xs[i] <= xs[i - 1] {
            pending.push((start.replace(i).unwrap(), i - 1))
        }
    }
    if let Some(i) = start {
        pending.push((i, xs.len() - 1))
    }
    while let Some((a, b)) = pending.pop() {
        keep[a] = true;
        keep[b] = true;
        let mut knot = None;
        let mut worst = tol;
        for i in a + 1..b {
            let t = (xs[i] - xs[a]) / (xs[b] - xs[a]);
            let y = (1. - t) * ys[a] + t * ys[b];
            let error = (ys[i] - y).abs();
            let ulp = |v: f64| v.abs().next_up() - v.abs();
            if error > worst
                || knot.is_none()
                    && (error - tol).abs()
                        <= (1e-14 * error.max(tol)).max(2. * ulp(y).max(ulp(ys[i])))
            {
                knot = Some(i);
                worst = error
            }
        }
        if let Some(i) = knot {
            pending.extend([(a, i), (i, b)])
        }
    }
    keep.into_iter()
        .enumerate()
        .filter_map(|(i, k)| k.then_some(i))
        .collect()
}

pub(super) mod adc;

#[derive(Clone, Copy, PartialEq, Eq)]
pub(super) enum Analysis {
    Ac,
    Dc,
    Tran,
}
impl Analysis {
    pub(super) fn parse(s: &str) -> Res<Self> {
        match s.to_ascii_lowercase().as_str() {
            "ac" => Ok(Self::Ac),
            "dc" => Ok(Self::Dc),
            "tran" => Ok(Self::Tran),
            _ => Err("expected analysis type AC, DC or TRAN".into()),
        }
    }
    fn matches(self, plot: &crate::io::Dataset) -> bool {
        let unit = plot.unit.as_str();
        let kind = if matches!(
            unit,
            "s" | "ms" | "us" | "µs" | "μs" | "ns" | "ps" | "fs" | "as" | "ks"
        ) {
            Some(Self::Tran)
        } else if matches!(
            unit.to_ascii_lowercase().as_str(),
            "hz" | "khz" | "mhz" | "ghz" | "thz"
        ) {
            Some(Self::Ac)
        } else if matches!(unit, "A" | "V" | "sweep")
            || plot.name.to_ascii_lowercase().contains("dc")
        {
            Some(Self::Dc)
        } else {
            None
        };
        kind == Some(self)
    }
    pub(super) fn select(self, plots: &mut Vec<crate::io::Dataset>) {
        if plots.len() > 1 && plots.iter().any(|p| self.matches(p)) {
            plots.retain(|p| self.matches(p));
        }
    }
}
