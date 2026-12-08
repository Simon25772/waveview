//! Time-domain eyes built by slicing the actual trace at periodic or external trigger times.
pub mod display;
pub mod stateye;
use crate::analysis::interpolate;
use std::collections::BTreeMap;

pub struct EyeInput<'a> {
    pub x: &'a [f64],
    pub y: &'a [f64],
    pub time_scale: f64,
    pub step: bool,
}
pub struct EyeSetup {
    pub ui: f64,
    pub interval: Option<f64>,
    pub phase: f64,
    pub start: f64,
    pub stop: f64,
    pub first: usize,
    pub count: Option<usize>,
    pub skip: usize,
}
pub struct FoldedEye {
    pub paths: Vec<Vec<[f64; 2]>>,
    pub config: EyeSetup,
}
pub type EyeReport = BTreeMap<&'static str, Vec<f64>>;

impl EyeInput<'_> {
    fn at(&self, x: f64) -> f64 {
        if self.step {
            self.y[self.x.partition_point(|&t| t <= x).saturating_sub(1)]
        } else {
            interpolate(self.x, self.y, x).unwrap_or(f64::NAN)
        }
    }
    pub fn crossings(&self, level: f64, rise: bool, fall: bool) -> impl Iterator<Item = f64> + '_ {
        self.x
            .windows(2)
            .zip(self.y.windows(2))
            .filter_map(move |(t, y)| {
                if rise && y[0] < level && level <= y[1] || fall && y[1] <= level && level < y[0] {
                    let x = if self.step {
                        t[1]
                    } else {
                        t[0] + (t[1] - t[0]) * (level - y[0]) / (y[1] - y[0])
                    };
                    Some(x * self.time_scale)
                } else {
                    None
                }
            })
    }
    fn cut(&self, origin: f64, ui: f64) -> Vec<[f64; 2]> {
        let start = origin / self.time_scale;
        let end = (origin + ui) / self.time_scale;
        let mut path = vec![[0.0, self.at(start)]];
        let a = self.x.partition_point(|&x| x <= start);
        let b = self.x.partition_point(|&x| x <= end);
        for i in a..b {
            let x = ((self.x[i] - start) / (end - start)).clamp(0.0, 1.0) * ui;
            if self.step {
                path.push([x, path.last().unwrap()[1]]);
            }
            path.push([x, self.y[i]]);
        }
        if path.last().unwrap()[0] < ui {
            path.push([ui, self.at(end)]);
        }
        path
    }
}
fn coordinates(path: &[[f64; 2]], at: f64) -> f64 {
    let i = path.partition_point(|p| p[0] <= at);
    if i == 0 {
        return path[0][1];
    }
    if i == path.len() {
        return path[i - 1][1];
    }
    let a = path[i - 1];
    let b = path[i];
    a[1] + (at - a[0]) / (b[0] - a[0]) * (b[1] - a[1])
}
fn boundaries(xs: &[f64]) -> Result<[f64; 4], String> {
    let mut split = 0;
    let mut gap = f64::NEG_INFINITY;
    for i in 1..xs.len() {
        let d = xs[i] - xs[i - 1];
        if d > gap {
            gap = d;
            split = i;
        }
    }
    if split == 0 {
        return Err("eye needs at least two threshold crossings".into());
    }
    Ok([xs[0], xs[split - 1], xs[split], *xs.last().unwrap()])
}
impl FoldedEye {
    pub fn build(
        sources: &[EyeInput<'_>],
        config: EyeSetup,
        external: &[f64],
    ) -> Result<Self, String> {
        if !(config.ui.is_finite() && config.ui > 0.0)
            || config.interval.is_some_and(|x| !x.is_finite() || x <= 0.0)
            || config.start >= config.stop
            || config.count.is_some_and(|n| n == 0 || n > 250000)
            || !config.phase.is_finite()
        {
            return Err("invalid eye timing or trigger count".into());
        }
        let stride = config.skip.checked_add(1).ok_or("invalid trigger skip")?;
        let limit = config.count.unwrap_or(250000);
        let mut paths = Vec::new();
        let mut vertices = 0;
        for source in sources {
            if source.x.len() < 2 || source.x.len() != source.y.len() {
                return Err("eye input needs two or more samples".into());
            }
            let left = config.start.max(source.x[0] * source.time_scale);
            let right = config
                .stop
                .min(source.x.last().unwrap() * source.time_scale);
            let tolerance = 8.0 * f64::EPSILON * left.abs().max(right.abs()).max(config.ui);
            let mut origins = Vec::new();
            if let Some(period) = config.interval {
                let first =
                    ((left - config.phase - tolerance) / period).ceil() + config.first as f64;
                let end = ((right - config.ui - config.phase + tolerance) / period).floor();
                let n = ((end - first) / stride as f64).floor() + 1.0;
                if n > limit as f64 && config.count.is_none() {
                    return Err("more than 250000 eye intervals; narrow the selected range".into());
                }
                for i in 0..(n as usize).min(limit) {
                    origins.push((first + i as f64 * stride as f64) * period + config.phase);
                }
            } else {
                origins.extend(
                    external
                        .iter()
                        .map(|t| t + config.phase)
                        .filter(|&t| t >= left - tolerance && t + config.ui <= right + tolerance)
                        .skip(config.first)
                        .step_by(stride)
                        .take(limit),
                );
            }
            let before = paths.len();
            for t in origins {
                let path = source.cut(t, config.ui);
                if path.iter().all(|p| p[1].is_finite()) {
                    vertices += path.len();
                    if vertices > 4_000_000 {
                        return Err("eye exceeds 4000000 points; narrow the range".into());
                    }
                    paths.push(path);
                }
            }
            if paths.len() == before {
                return Err("selected range has no complete eye intervals".into());
            }
        }
        Ok(Self { paths, config })
    }
    fn crossings(&self, level: f64) -> Vec<f64> {
        let mut xs = Vec::new();
        for path in &self.paths {
            for pair in path.windows(2) {
                let [a, b] = [pair[0], pair[1]];
                if a[1] < level && level <= b[1] || b[1] <= level && level < a[1] {
                    xs.push(a[0] + (b[0] - a[0]) * (level - a[1]) / (b[1] - a[1]));
                }
            }
        }
        xs.sort_by(f64::total_cmp);
        xs
    }
    pub fn margins(&self, phase: f64, level: f64) -> Result<[f64; 4], String> {
        let (mut high_min, mut high_max) = (f64::INFINITY, f64::NEG_INFINITY);
        let (mut low_min, mut low_max) = (f64::INFINITY, f64::NEG_INFINITY);
        for path in &self.paths {
            let v = coordinates(path, phase);
            if v >= level {
                high_min = high_min.min(v);
                high_max = high_max.max(v);
            } else {
                low_min = low_min.min(v);
                low_max = low_max.max(v);
            }
        }
        if !high_min.is_finite() || !low_max.is_finite() {
            return Err("no high/low pair at measurement phase".into());
        }
        Ok([
            high_min - level,
            level - low_max,
            high_max - level,
            level - low_min,
        ])
    }
    pub fn measure(
        &self,
        kind: &str,
        level: f64,
        dc: f64,
        ac: f64,
        center: Option<f64>,
        inputs: &[EyeInput<'_>],
    ) -> Result<EyeReport, String> {
        if dc < 0.0 || ac < 0.0 {
            return Err("offset levels must be nonnegative".into());
        }
        let xs = self.crossings(level);
        let [x1, x2, x3, x4] = boundaries(&xs)?;
        let center = center.unwrap_or((x2 + x3) * 0.5);
        if !(0.0..=self.config.ui).contains(&center) {
            return Err("eye center outside interval".into());
        }
        let mut report = BTreeMap::new();
        let mut add = |key, v| {
            report.insert(key, vec![v]);
        };
        add("phase", self.config.phase);
        match kind {
            "crossing" => {
                for (key, v) in [("x1", x1), ("x2", x2), ("x3", x3), ("x4", x4)] {
                    add(key, v);
                }
                report.insert("cross_xall", xs);
            }
            "opening" => {
                let [mh, ml, oh, ol] = self.margins(center, level)?;
                let width = |v| {
                    let [_, a, b, _] = boundaries(&self.crossings(v))?;
                    Ok::<_, String>(b - a)
                };
                for (key, v) in [
                    ("wh", width(level + dc)?),
                    ("wl", width(level - dc)?),
                    ("mh", mh - dc),
                    ("ml", ml - dc),
                    ("oh", oh - ac),
                    ("ol", ol - ac),
                    ("skew1", x2 - x1),
                    ("skew2", x4 - x3),
                    ("fuss", (x2 - x1).max(x4 - x3)),
                    ("xval_center", center),
                    ("height_center", mh + ml),
                    ("oheight_center", oh + ol),
                ] {
                    add(key, v);
                }
            }
            "aperture" => {
                for (key, v) in [
                    ("xmin", x1 + self.config.phase),
                    ("xmax", x2 + self.config.phase),
                    ("aper", x3 - x2),
                    ("skew", x2 - x1),
                    ("jitter_p2p", x2 - x1),
                ] {
                    add(key, v);
                }
                if let Some(interval) = self.config.interval {
                    let (mut n, mut mean, mut m2) = (0, 0.0, 0.0);
                    for w in inputs {
                        for x in w
                            .crossings(level, true, true)
                            .filter(|&x| x >= self.config.start && x <= self.config.stop)
                        {
                            let d = x - (self.config.phase + x1);
                            let jitter = d - (d / interval).round_ties_even() * interval;
                            n += 1;
                            let delta = jitter - mean;
                            mean += delta / (n as f64);
                            m2 += delta * (jitter - mean);
                        }
                    }
                    if n > 1 {
                        add("jitter_rms", (m2 / (n as f64 - 1.0)).sqrt());
                    }
                }
            }
            _ => return Err(format!("unknown eye measurement {kind}")),
        }
        Ok(report)
    }
}
