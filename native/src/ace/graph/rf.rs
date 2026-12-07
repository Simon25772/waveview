use super::{readout::eng, Answer, Graph, Line, Measure, Panel, State};
use crate::ace::{number, Wave};
use crate::session::{RfMode, RfView, SmithInput};
use rustfft::num_complex::Complex64 as C;
use std::fmt::Write;

pub(super) struct Pair<'a> {
    x: &'a [f64],
    re: &'a [f64],
    im: &'a [f64],
    scale: f64,
}
impl Pair<'_> {
    fn values(&self) -> impl Iterator<Item = C> + '_ {
        self.re.iter().zip(self.im).map(|(&r, &i)| C::new(r, i))
    }
}
pub(super) fn parts<'a>(s: &'a State, w: &'a Wave) -> Option<Pair<'a>> {
    let (axis, re, im) = if let Some(im) = &w.imag {
        (w.x(), w.analog()?, im.as_slice())
    } else {
        let (name, suffix) = w.name.rsplit_once(" · ")?;
        if !matches!(suffix, "Re" | "Im" | "dB" | "幅值" | "相位 °") {
            return None;
        }
        let file = s.files.get(&w.file)?;
        let a = s.wave(&s.find(file, &format!("{name} · Re"))).ok()?;
        let b = s.wave(&s.find(file, &format!("{name} · Im"))).ok()?;
        if !std::ptr::eq(a.x(), b.x()) && a.x() != b.x() {
            return None;
        }
        (a.x(), a.analog()?, b.analog()?)
    };
    if axis.len() != re.len() || re.len() != im.len() {
        return None;
    }
    Some(Pair {
        x: axis,
        re,
        im,
        scale: w.factor(),
    })
}
pub(super) fn new_view(kind: &str) -> Option<RfView> {
    let mode = match kind {
        "polar" => RfMode::Polar,
        "smith" => RfMode::Smith,
        _ => return None,
    };
    Some(RfView {
        mode,
        input: SmithInput::Impedance,
        z0: 50.,
        radius: None,
        pairs: vec![],
    })
}
fn projection(z: C, mode: &str) -> f64 {
    match mode {
        "real" => z.re,
        "imag" => z.im,
        "db" => 20. * z.norm().log10(),
        "db10" => 10. * z.norm().log10(),
        "phase" => z.arg().to_degrees(),
        _ => z.norm(),
    }
}
pub(super) fn valid_mode(m: &str) -> bool {
    matches!(m, "mag" | "real" | "imag" | "db" | "db10" | "phase")
}
pub(super) fn range(pair: Pair, mode: &str) -> [f64; 2] {
    if mode == "phase" {
        return [-180., 180.];
    }
    pair.values()
        .map(|z| projection(z, mode))
        .filter(|v| v.is_finite())
        .fold([f64::INFINITY, f64::NEG_INFINITY], |[lo, hi], v| {
            [lo.min(v), hi.max(v)]
        })
}
impl Graph {
    pub(super) fn plane_radius(&self, s: &State, p: &Panel) -> f64 {
        let rf = p.rf.as_ref().unwrap();
        if let Some(radius) = rf.radius {
            return radius;
        }
        let mut max = if rf.mode == RfMode::Smith {
            1.0
        } else {
            0.0_f64
        };
        for line in &p.lines {
            if let Some(pair) = s
                .wave(&self.lines[line].wave)
                .ok()
                .and_then(|w| parts(s, w))
            {
                for z in pair.values().filter_map(|z| rf.project(z.re, z.im)) {
                    max = max.max(z.0.hypot(z.1));
                }
            }
        }
        if max > 0. && max.is_finite() {
            max
        } else {
            1.
        }
    }
    pub(super) fn plane_grid(&self, s: &State, id: &str) -> Answer {
        let p = self.panel(id)?;
        let Some(rf) = &p.rf else {
            return Ok(String::new());
        };
        let radius = self.plane_radius(s, p);
        let mut lines = vec![];
        let circle = |r: f64| {
            (0..=120)
                .map(|i| {
                    let (s, c) = (std::f64::consts::TAU * i as f64 / 120.).sin_cos();
                    (r * c, r * s)
                })
                .collect()
        };
        if rf.mode == RfMode::Smith {
            lines.extend(crate::session::smith_grid());
            lines.push(circle(1.0));
            lines.push(vec![(-radius, 0.), (radius, 0.)]);
        } else {
            for i in 1..=4 {
                lines.push(circle(radius * i as f64 / 4.));
            }
            for i in 0..6 {
                let (si, co) = (std::f64::consts::PI * i as f64 / 6.).sin_cos();
                lines.push(vec![
                    (-co * radius, -si * radius),
                    (co * radius, si * radius),
                ]);
            }
        }
        let mut out = format!("{radius} {{");
        for line in lines {
            out.push('{');
            for (x, y) in line {
                let _ = write!(
                    out,
                    " {:.8} {:.8}",
                    0.5 + x / (2. * radius),
                    0.5 - y / (2. * radius)
                );
            }
            out.push_str("} ");
        }
        out.push('}');
        Ok(out)
    }
    pub(super) fn set_projection(&mut self, s: &State, line: &str, mode: &str) -> Answer {
        if !valid_mode(mode) {
            return Err("expected mag, db, db10, phase, real or imag".into());
        }
        let l = self.line(line)?;
        if parts(s, s.wave(&l.wave)?).is_none() {
            return Err("complex signal required".into());
        }
        self.lines.get_mut(line).unwrap().projection = Some(mode.into());
        Ok(String::new())
    }
    pub(super) fn rf_points(
        &self,
        s: &State,
        l: &Line,
        p: &Panel,
        pixels: usize,
    ) -> Option<Answer> {
        let w = s.wave(&l.wave).ok()?;
        let rf = p.rf.as_ref();
        if rf.is_none() && l.projection.is_none() {
            return None;
        }
        let pair = parts(s, w)?;
        let radius = rf.map(|_| self.plane_radius(s, p)).unwrap_or(1.);
        let limits = if rf.is_none() {
            Some((self.limits(s, p, 0, false), self.limits(s, p, 1, false)))
        } else {
            None
        };
        let mut out = String::new();
        let mut current = String::new();
        let emit = |current: &mut String, out: &mut String| {
            if !current.is_empty() {
                let _ = write!(out, "{{{current}}} ");
                current.clear();
            }
        };
        let map = |i: usize| {
            let z = C::new(pair.re[i], pair.im[i]);
            if let Some(view) = rf {
                view.project(z.re, z.im)
                    .map(|(x, y)| (0.5 + x / (2. * radius), 0.5 - y / (2. * radius)))
            } else {
                let (xr, yr) = limits.unwrap();
                let x = super::scene::project(pair.x[i] * pair.scale, xr, p.axes[0].scale == "log");
                let y = super::scene::project(
                    projection(z, l.projection.as_deref().unwrap_or("mag")),
                    yr,
                    p.axes[1].scale == "log",
                );
                (x.is_finite() && y.is_finite()).then_some((x, 1. - y))
            }
        };
        let n = pair.x.len();
        let chunk = n.div_ceil(pixels.max(1)).max(1);
        for start in (0..n).step_by(chunk) {
            let end = (start + chunk).min(n);
            let mut best = [start; 4];
            let mut ext = [
                f64::INFINITY,
                f64::NEG_INFINITY,
                f64::INFINITY,
                f64::NEG_INFINITY,
            ];
            let mut gap = None;
            for i in start..end {
                if let Some((x, y)) = map(i) {
                    for (j, v) in [x, x, y, y].into_iter().enumerate() {
                        if j % 2 == 0 && v < ext[j] || j % 2 == 1 && v > ext[j] {
                            best[j] = i;
                            ext[j] = v;
                        }
                    }
                } else {
                    gap = Some(i);
                }
            }
            let mut ids = [
                start,
                best[0],
                best[1],
                best[2],
                best[3],
                gap.unwrap_or(start),
                end - 1,
            ];
            ids.sort_unstable();
            for (k, &i) in ids.iter().enumerate() {
                if k > 0 && i == ids[k - 1] {
                    continue;
                }
                if let Some((x, y)) = map(i) {
                    let _ = write!(
                        current,
                        " {:.8} {:.8}",
                        x.clamp(-100., 100.),
                        y.clamp(-100., 100.)
                    );
                } else {
                    emit(&mut current, &mut out);
                }
            }
        }
        emit(&mut current, &mut out);
        Some(Ok(out))
    }
    pub(super) fn rf_readout(&self, s: &State, m: &Measure) -> Option<Answer> {
        if !matches!(
            m.op.as_str(),
            "nyfreq" | "quality" | "dampratio" | "naturalfreq" | "gain_m" | "phase_m"
        ) {
            return None;
        }
        Some((|| {
            let p = self.panel(&m.panel)?;
            let pair = parts(s, s.wave(&self.line(&m.line)?.wave)?)
                .ok_or("complex network wave required")?;
            let check = m.options.len() % 2 == 0;
            if !check {
                return Err("invalid RF measurement options".into());
            }
            let mut options = std::collections::BTreeMap::new();
            for kv in m.options.chunks(2) {
                options.insert(kv[0].as_str(), number(&kv[1])?);
            }
            let op = m.op.as_str();
            if matches!(op, "gain_m" | "phase_m") {
                if p.kind != "linear" || options.keys().any(|&v| v != "-basedeg") {
                    return Err("loop margins require a linear panel".into());
                }
                let base = *options.get("-basedeg").unwrap_or(&-180.);
                if base != 0. && base != -180. {
                    return Err("phase reference must be zero or −180 degrees".into());
                }
                let (name, metric) = if op == "phase_m" {
                    ("PhaseM", "PhaseMargin")
                } else {
                    ("GainM", "GainMargin")
                };
                return Ok(
                    crate::analysis::rf::first_margin(pair.values(), op, base).map_or_else(
                        || format!("{name}: "),
                        |v| format!("{name}: {metric}:{}", eng(v)),
                    ),
                );
            }
            if p.kind != "polar" || options.len() != 2 {
                return Err("a Polar panel and a real/imaginary location are required".into());
            }
            let target = C::new(
                *options.get("-real").ok_or("missing -real")?,
                *options.get("-imag").ok_or("missing -imag")?,
            );
            let (i, z) = pair
                .values()
                .enumerate()
                .filter(|(_, z)| z.is_finite())
                .min_by(|(_, a), (_, b)| {
                    (*a - target)
                        .norm_sqr()
                        .total_cmp(&(*b - target).norm_sqr())
                })
                .ok_or("no finite samples")?;
            let (label, value) = match op {
                "nyfreq" => ("NYFreq: Frequency:", pair.x[i] * pair.scale),
                "naturalfreq" => ("NaturalF: Natural Freq:", z.norm()),
                "quality" => ("QFactor: Quality Factor:", z.norm() / (-2. * z.re)),
                _ => ("DRatio: Damping Ratio:", -z.re / z.norm()),
            };
            Ok(format!(
                "{label}{}",
                if value.is_finite() {
                    eng(value)
                } else {
                    value.to_string()
                }
            ))
        })())
    }
}
