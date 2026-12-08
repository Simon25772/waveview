use super::{list, Answer, Graph, Panel, State};
use crate::ace::{Samples, Wave};
use crate::{
    analysis::eye::{EyeInput, EyeSetup, FoldedEye},
    render::TraceIndex,
};
use std::fmt::Write;

fn values(w: &Wave) -> std::borrow::Cow<'_, [f64]> {
    if let Some(y) = w.analog() {
        return std::borrow::Cow::Borrowed(y);
    }
    (0..w.x().len())
        .map(|i| match w.val(i).as_str() {
            "0" => 0.,
            "1" => 1.,
            s => u64::from_str_radix(s, 2).map_or(f64::NAN, |v| v as f64),
        })
        .collect()
}
pub(super) fn histogram(w: &Wave, bins: usize) -> Option<(f64, f64, Vec<usize>)> {
    let ys = values(w);
    let (lo, hi) = ys
        .iter()
        .filter(|v| v.is_finite())
        .fold((f64::INFINITY, f64::NEG_INFINITY), |(lo, hi), &v| {
            (lo.min(v), hi.max(v))
        });
    if lo > hi {
        return None;
    }
    if lo == hi {
        return Some((lo, hi, vec![ys.iter().filter(|y| y.is_finite()).count()]));
    }
    let mut counts = vec![0; bins];
    for &v in ys.iter().filter(|y| y.is_finite()) {
        counts[(((v - lo) / (hi - lo) * bins as f64) as usize).min(bins - 1)] += 1;
    }
    Some((lo, hi, counts))
}
pub(super) fn period(p: &Panel, w: &Wave) -> f64 {
    p.width.unwrap_or_else(|| {
        w.x()
            .first()
            .zip(w.x().last())
            .map_or(1., |(a, b)| (b - a) * w.factor() / 8.)
            .max(f64::MIN_POSITIVE)
    })
}
pub(super) fn project(value: f64, bounds: [f64; 2], log: bool) -> f64 {
    let [lo, hi] = bounds;
    if hi <= lo {
        return 0.5;
    }
    if log && lo > 0. && hi > 0. {
        if value <= 0. {
            return f64::NAN;
        }
        return (value.log10() - lo.log10()) / (hi.log10() - lo.log10());
    }
    (value - lo) / (hi - lo)
}
impl Graph {
    pub(super) fn limits(&self, s: &State, p: &Panel, axis: usize, full: bool) -> [f64; 2] {
        if p.rf.is_some() {
            return if axis == 0 { [0., 0.] } else { [0., 1.] };
        }
        let ax = &p.axes[axis];
        if let Some(v) = ax.visible.filter(|_| !full).or(ax.full) {
            return v;
        }
        if axis == 0 {
            if let Some(w) = p.xwave.as_ref().and_then(|k| s.waves.get(k)) {
                if let Ok(m) = w.metrics(None) {
                    return [m.min, m.max];
                }
            }
        }
        let mut bounds = [f64::INFINITY, f64::NEG_INFINITY];
        for line in &p.lines {
            let Ok(w) = s.wave(&self.lines[line].wave) else {
                continue;
            };
            let Some((&a, &b)) = w.x().first().zip(w.x().last()) else {
                continue;
            };
            if axis == 1 && p.right_axis && w.name.to_lowercase().starts_with("i(") {
                continue;
            }
            let ab = if super::workflow::is_db(&ax.scale) {
                let bounds = |source: &[f64], factor: f64| {
                    source
                        .iter()
                        .map(|n| super::workflow::db(n * factor, &ax.scale))
                        .filter(|n| n.is_finite())
                        .fold([f64::INFINITY, f64::NEG_INFINITY], |r, n| {
                            [r[0].min(n), r[1].max(n)]
                        })
                };
                if axis == 0 {
                    bounds(w.x(), w.factor())
                } else {
                    bounds(&values(w), 1.)
                }
            } else if p.kind == "histogram" {
                let Some((lo, hi, counts)) = histogram(w, p.bins) else {
                    continue;
                };
                if axis == 0 {
                    [lo, hi]
                } else {
                    [0., counts.into_iter().max().unwrap_or(0) as f64]
                }
            } else if axis == 0 {
                if p.kind == "eyediag" {
                    [0., period(p, w)]
                } else {
                    [a * w.factor(), b * w.factor()]
                }
            } else if let Some((mode, pair)) = self.lines[line]
                .projection
                .as_deref()
                .zip(super::rf::parts(s, w))
            {
                super::rf::range(pair, mode)
            } else if let Some(y) = w.analog() {
                let mut ext = [f64::INFINITY, f64::NEG_INFINITY];
                if let Ok(m) = w.metrics(None) {
                    ext = [m.min, m.max]
                } else {
                    for &v in y.iter().filter(|v| v.is_finite()) {
                        ext = [ext[0].min(v), ext[1].max(v)]
                    }
                }
                ext
            } else {
                [0., 1.]
            };
            bounds[0] = bounds[0].min(ab[0]);
            bounds[1] = bounds[1].max(ab[1]);
        }
        if bounds[0] > bounds[1] {
            [0., 1.]
        } else {
            bounds
        }
    }
    pub(super) fn scene(&self, s: &State) -> Answer {
        let mut panels = vec![];
        if let Some(v) = self.views.get(&self.active) {
            for (slot, k) in v.panels.iter().enumerate() {
                let p = &self.panels[k];
                let xr = self.limits(s, p, 0, false);
                let yr = self.limits(s, p, 1, false);
                let cs = list(self.markers.values().filter(|(parent, _)| parent == k).map(
                    |(_, x)| {
                        list([
                            x.to_string(),
                            project(*x, xr, p.axes[0].scale == "log").to_string(),
                        ])
                    },
                ));
                let lines = list(p.lines.iter().map(|id| {
                    let l = &self.lines[id];
                    let wave = &s.waves[&l.wave];
                    let [r, g, b] = l.color;
                    list([
                        id.clone(),
                        if wave.alias.is_empty() {
                            wave.name.clone()
                        } else {
                            wave.alias.clone()
                        },
                        format!("#{r:02x}{g:02x}{b:02x}"),
                        l.style.to_string(),
                        if l.highlighted {
                            "4"
                        } else if l.thick {
                            "3"
                        } else {
                            "1"
                        }
                        .into(),
                        u8::from(l.points).to_string(),
                    ])
                }));
                let mut info = vec![];
                for m in self.measures.values().filter(|m| m.panel == *k) {
                    if let Ok(t) = self.readout(s, m) {
                        info.push(t)
                    }
                }
                for m in self
                    .monitors
                    .values()
                    .filter(|m| m.parent == *k || m.parent == p.view)
                {
                    for id in &p.lines {
                        let w = &s.waves[&self.lines[id].wave];
                        if let Ok(value) =
                            w.prop(&m.op, if m.zoom { Some((xr[0], xr[1])) } else { None })
                        {
                            info.push(format!(
                                "{} {} {}",
                                w.name,
                                m.op,
                                super::readout::eng(value.parse().unwrap_or(f64::NAN))
                            ))
                        }
                    }
                }
                let [row, col] = match v.mode.as_str() {
                    "row" => [1, slot + 1],
                    "column" | "stack" => [slot + 1, 1],
                    "tile" => {
                        let cols = (v.panels.len() as f64).sqrt().ceil() as usize;
                        [slot / cols + 1, slot % cols + 1]
                    }
                    _ => p.pos,
                };
                let axis = |i: usize, b: [f64; 2]| {
                    list([
                        b[0].to_string(),
                        b[1].to_string(),
                        self.axis_label(s, p, i),
                        p.axes[i].scale.clone(),
                        p.axes[i].grid.clone(),
                    ])
                };
                panels.push(list([
                    k.clone(),
                    p.title.clone(),
                    row.to_string(),
                    col.to_string(),
                    axis(0, xr),
                    axis(1, yr),
                    cs,
                    lines,
                    list(info),
                    self.notes_for(s, p, xr, yr),
                ]));
            }
        }
        let views = list(
            self.order
                .iter()
                .map(|id| list([id.as_str(), self.views[id].name.as_str()])),
        );
        Ok(list([
            self.active.clone(),
            views,
            self.views
                .get(&self.active)
                .map(|v| v.title.clone())
                .unwrap_or_default(),
            list(panels),
        ]))
    }
    pub(super) fn points(&mut self, s: &State, line: &str, pixels: usize) -> Answer {
        let pixels = pixels.clamp(8, 16384);
        let l = self.line(line)?;
        let wave = l.wave.clone();
        let w = s.wave(&wave)?;
        let p = self.panel(&l.panel)?;
        if let Some(points) = self.rf_points(s, l, p, pixels) {
            return points;
        }
        let x = self.limits(s, p, 0, false);
        let y = if p.right_axis && w.name.to_lowercase().starts_with("i(") {
            self.right_range(s, p)
        } else {
            self.limits(s, p, 1, false)
        };
        let sx = p.axes[0].scale.clone();
        let sy = p.axes[1].scale.clone();
        let xlog = p.axes[0].scale == "log";
        let ylog = p.axes[1].scale == "log";
        let mut segments = vec![];
        let mut output = String::new();
        let finish = |segments: &mut Vec<String>, output: &mut String| {
            if !output.is_empty() {
                segments.push(std::mem::take(output));
            }
        };
        let point = |a: f64, b: f64, segments: &mut Vec<String>, output: &mut String| {
            let nx = project(super::workflow::db(a, &sx), x, xlog);
            let ny = 1. - project(super::workflow::db(b, &sy), y, ylog);
            if nx.is_finite() && ny.is_finite() {
                let _ = write!(
                    output,
                    " {:.8} {:.8}",
                    nx.clamp(-100., 100.),
                    ny.clamp(-100., 100.)
                );
            } else {
                finish(segments, output)
            }
        };
        if let Some(e) = p.eye.as_ref().and_then(|e| s.eyes.get(e)) {
            if p.lines.first().is_some_and(|id| id == line) {
                for path in &e.folded.paths {
                    for &[a, b] in path {
                        point(a, b, &mut segments, &mut output)
                    }
                    finish(&mut segments, &mut output);
                }
            }
        } else if let Some(horizontal) = p.xwave.as_ref().and_then(|key| s.waves.get(key)) {
            let ys = values(w);
            let xv = values(horizontal);
            for (t, v) in w.x().iter().zip(ys.iter()) {
                if let Some(a) = crate::analysis::interpolate(
                    horizontal.x(),
                    &xv,
                    *t * w.factor() / horizontal.factor(),
                ) {
                    point(a, *v, &mut segments, &mut output)
                }
            }
            finish(&mut segments, &mut output);
        } else {
            match p.kind.as_str() {
                "histogram" => {
                    if let Some((lo, hi, counts)) = histogram(w, p.bins) {
                        let dx = (hi - lo) / counts.len() as f64;
                        for (i, n) in counts.into_iter().enumerate() {
                            let a = lo + i as f64 * dx;
                            let b = a + dx;
                            for (t, v) in [(a, 0.), (a, n as f64), (b, n as f64), (b, 0.)] {
                                point(t, v, &mut segments, &mut output)
                            }
                            finish(&mut segments, &mut output)
                        }
                    }
                }
                "eyediag" => {
                    if let Some((&first, &last)) = w.x().first().zip(w.x().last()) {
                        let ui = period(p, w);
                        let ys = values(w);
                        let input = EyeInput {
                            x: w.x(),
                            y: &ys,
                            time_scale: w.factor(),
                            step: w.width != 0,
                        };
                        let settings = EyeSetup {
                            ui,
                            interval: Some(ui),
                            phase: 0.,
                            start: first * w.factor(),
                            stop: last * w.factor(),
                            first: 0,
                            count: None,
                            skip: 0,
                        };
                        let folded = FoldedEye::build(&[input], settings, &[])?;
                        for path in folded.paths {
                            for [a, b] in path {
                                point(a, b, &mut segments, &mut output)
                            }
                            finish(&mut segments, &mut output)
                        }
                    }
                }
                _ => {
                    let factor = w.factor();
                    let raw = if super::workflow::is_db(&sx) {
                        [
                            w.x().first().copied().unwrap_or(0.) * factor,
                            w.x().last().copied().unwrap_or(0.) * factor,
                        ]
                    } else {
                        x
                    };
                    if let Samples::Loaded(signal) = &w.samples {
                        let n = signal.x.len();
                        let entry = self
                            .indices
                            .entry(wave)
                            .or_insert_with(|| (n, TraceIndex::new(signal)));
                        if n != entry.0 {
                            *entry = (n, TraceIndex::new(signal));
                        }
                        let visible = if xlog && x[0] > 0. {
                            entry
                                .1
                                .visible_log(signal, raw[0] / factor, raw[1] / factor, pixels)
                        } else {
                            entry
                                .1
                                .visible(signal, raw[0] / factor, raw[1] / factor, pixels)
                        };
                        let mut prev = None;
                        for pt in visible {
                            if w.width > 0 {
                                if let Some(b) = prev {
                                    point(pt.x * factor, b, &mut segments, &mut output)
                                }
                            }
                            point(pt.x * factor, pt.y, &mut segments, &mut output);
                            prev = Some(pt.y)
                        }
                    } else {
                        let ys = values(w);
                        let start = w
                            .x()
                            .partition_point(|a| *a < raw[0] / factor)
                            .saturating_sub(1);
                        let stop =
                            (w.x().partition_point(|a| *a <= raw[1] / factor) + 1).min(w.x().len());
                        for i in start..stop {
                            if w.width > 0 && i > start {
                                point(w.x()[i] * factor, ys[i - 1], &mut segments, &mut output)
                            }
                            point(w.x()[i] * factor, ys[i], &mut segments, &mut output)
                        }
                    }
                    finish(&mut segments, &mut output)
                }
            }
        }
        // Coordinates only contain finite numbers and spaces. Braces avoid scalar-by-scalar quoting.
        Ok(segments
            .into_iter()
            .map(|path| format!("{{{path}}}"))
            .collect::<Vec<_>>()
            .join(" "))
    }
}
