//! Standalone vector plots; source coordinates, markers and four-state values stay editable.
use crate::{
    io::{Dataset, Values},
    render::TraceIndex,
    session,
};
use std::{fmt::Write as _, path::Path};
mod print;
pub(crate) use print::write_svg_image;
const COLORS: [&str; 6] = [
    "#13795f", "#a15f12", "#4b68a7", "#8f4685", "#5d7632", "#496d75",
];

fn xml(s: &str) -> String {
    s.chars()
        .filter(|c| matches!(*c, '\t' | '\n' | '\r') || (*c as u32) >= 32)
        .map(|c| match c {
            '&' => "&amp;".into(),
            '<' => "&lt;".into(),
            '>' => "&gt;".into(),
            '"' => "&quot;".into(),
            c => c.to_string(),
        })
        .collect()
}
#[cfg(test)]
pub fn svg(
    path: &Path,
    data: &Dataset,
    shown: &[usize],
    range: [f64; 2],
    cursors: [Option<f64>; 2],
    overlay: bool,
) -> Result<(), String> {
    svg_view(
        path,
        data,
        shown,
        range,
        cursors,
        overlay,
        false,
        session::Radix::Binary,
    )
}
#[cfg(test)]
#[allow(clippy::too_many_arguments)]
pub fn svg_view(
    path: &Path,
    data: &Dataset,
    shown: &[usize],
    range: [f64; 2],
    cursors: [Option<f64>; 2],
    overlay: bool,
    log: bool,
    radix: session::Radix,
) -> Result<(), String> {
    svg_view_lanes(path, data, shown, range, cursors, overlay, log, radix, &[])
}

#[allow(clippy::too_many_arguments)]
pub fn svg_view_lanes(
    path: &Path,
    data: &Dataset,
    shown: &[usize],
    range: [f64; 2],
    cursors: [Option<f64>; 2],
    overlay: bool,
    log: bool,
    radix: session::Radix,
    lanes: &[(usize, usize)],
) -> Result<(), String> {
    let [lo, hi] = range;
    if !lo.is_finite()
        || !hi.is_finite()
        || lo >= hi
        || shown.is_empty()
        || shown.iter().any(|&i| i >= data.signals.len())
    {
        return Err("请选择有效的信号和横轴范围".into());
    }
    let width = 1200.;
    let left = if lanes.is_empty() {
        164.
    } else {
        let longest = shown
            .iter()
            .map(|&i| data.signals[i].name.chars().count())
            .max()
            .unwrap_or(0);
        (longest as f64 * 7.5 + 88.).clamp(204., 520.)
    };
    let right = 1175.;
    let top = 48.;
    if !lanes.is_empty() && lanes.len() != data.signals.len() {
        return Err("分组导出缺少面板信息".into());
    }
    let grouped = overlay && !lanes.is_empty();
    let mut panel_ids = std::collections::HashMap::new();
    let mut counts = Vec::new();
    let mut positions = Vec::with_capacity(shown.len());
    for (i, &id) in shown.iter().enumerate() {
        let key = if grouped {
            lanes[id].0
        } else if overlay {
            0
        } else {
            i
        };
        let row = *panel_ids.entry(key).or_insert_with(|| {
            counts.push(0);
            counts.len() - 1
        });
        positions.push((row, counts[row]));
        counts[row] += 1;
    }
    let rows = counts.len();
    let lane = if overlay && !grouped {
        360.
    } else {
        112.0_f64.max((counts.iter().max().copied().unwrap_or(1) * 15 + 18) as f64)
    };
    let bottom = top + lane * rows as f64;
    let height = bottom + 46.;
    let axis = session::Axis::new(range, log);
    let x = |t: f64| left + axis.fraction(t) * (right - left);
    let mut doc = format!(
        r##"<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" font-family="sans-serif" font-size="13"><title>{}</title><rect width="100%" height="100%" fill="white"/><defs><clipPath id="chart"><rect x="{left}" y="{top}" width="{}" height="{}"/></clipPath></defs><text x="12" y="26" font-size="18">{}</text>"##,
        xml(&data.name),
        right - left,
        bottom - top,
        xml(&data.name)
    );
    for tick in 0..=6 {
        let t = axis.at(tick as f64 / 6.);
        let px = x(t);
        write!(doc,r##"<path d="M{px:.2} {top}V{bottom}" stroke="#dae1e4"/><text x="{px:.2}" y="{}" text-anchor="{}">{t:.3e} {}</text>"##,bottom+24.,if tick==6{"end"}else{"start"},xml(&data.unit)).unwrap();
    }
    let traces: Vec<_> = shown
        .iter()
        .map(|&i| {
            let s = &data.signals[i];
            let ix = TraceIndex::new(s);
            (s, ix)
        })
        .collect();
    let mut bounds = vec![None; rows];
    for ((s, index), &(row, _)) in traces.iter().zip(&positions) {
        if matches!(s.y, Values::Analog(_)) {
            if let Some((a, b)) = index.bounds(s) {
                let value: Option<(f64, f64)> = bounds[row];
                bounds[row] = Some(value.map_or((a, b), |(lo, hi)| (a.min(lo), b.max(hi))));
            }
        }
    }
    for (i, (s, index)) in traces.iter().enumerate() {
        let (row, line) = positions[i];
        let off = top + lane * row as f64;
        let colour = COLORS[i % COLORS.len()];
        let label = if overlay {
            off + 15. + 15. * line as f64
        } else {
            off + lane / 2.
        };
        write!(
            doc,
            r##"<text x="10" y="{label}" fill="{colour}">{}</text><g clip-path="url(#chart)">"##,
            xml(&s.name)
        )
        .unwrap();
        match &s.y {
            Values::Analog(_) => {
                if let Some((min, max)) = bounds[row] {
                    let v = |y: f64| {
                        off + lane
                            * (if max == min {
                                0.5
                            } else {
                                0.90 - 0.8 * (y - min) / (max - min)
                            })
                    };
                    let mut points = String::new();
                    let mut first = true;
                    let width = (right - left) as usize;
                    let vertices = if log && lo > 0. {
                        index.visible_log(s, lo, hi, width)
                    } else {
                        index.visible(s, lo, hi, width)
                    };
                    for p in vertices {
                        if p.y.is_finite() {
                            write!(
                                points,
                                "{}{:.2} {:.2}",
                                if first { 'M' } else { 'L' },
                                x(p.x).clamp(-1e7, 1e7),
                                v(p.y)
                            )
                            .unwrap();
                            first = false;
                        } else {
                            first = true;
                        }
                    }
                    write!(doc,r##"<path d="{points}" fill="none" stroke="{colour}" stroke-width="1.25"/>"##).unwrap();
                    if !overlay || grouped && line == 0 {
                        let axis_label = left - 6.;
                        write!(doc,r##"</g><text x="{axis_label}" text-anchor="end" y="{}">{max:.3e}</text><text x="{axis_label}" text-anchor="end" y="{}">{min:.3e}</text><g>"##,off+lane*0.12,off+lane*0.9).unwrap();
                    }
                }
            }
            Values::Logic(values) => {
                let upper = off + lane * 0.2;
                let lower = off + lane * 0.8;
                let mid = off + lane / 2.;
                let end = s.x.partition_point(|&t| t <= hi);
                let mut k = s.x.partition_point(|&t| t <= lo).saturating_sub(1);
                while k < end {
                    let t = s.x[k].max(lo);
                    let px = x(t);
                    let boundary = axis.at(axis.fraction(t) + 1. / (right - left));
                    let next = k + 1 + s.x[k + 1..end].partition_point(|&t| t < boundary);
                    let stop = x(s.x.get(next).copied().unwrap_or(hi).min(hi));
                    let state = &values[next - 1];
                    if next > k + 1 || k > 0 && s.x[k] >= lo {
                        write!(
                            doc,
                            r##"<path d="M{px:.2} {upper:.2}V{lower:.2}" stroke="{colour}"/>"##
                        )
                        .unwrap();
                    }
                    if state == "0" || state == "1" {
                        let y = if state == "0" { lower } else { upper };
                        write!(
                            doc,
                            r##"<path d="M{px:.2} {y:.2}H{stop:.2}" stroke="{colour}"/>"##
                        )
                        .unwrap();
                    } else {
                        write!(doc,r##"<path d="M{px:.2} {upper:.2}H{stop:.2}V{lower:.2}H{px:.2}Z" fill="none" stroke="{colour}"/>"##).unwrap();
                        if stop - px > 20. {
                            let word: String = radix
                                .format(state)
                                .chars()
                                .take(((stop - px) / 8.) as usize)
                                .collect();
                            write!(
                                doc,
                                r##"<text x="{:.2}" y="{mid:.2}" fill="{colour}">{}</text>"##,
                                px + 3.,
                                xml(&word)
                            )
                            .unwrap();
                        }
                    }
                    k = next;
                }
            }
        }
        doc.push_str("</g>");
    }
    for (i, t) in cursors
        .into_iter()
        .enumerate()
        .filter_map(|(i, t)| t.map(|v| (i, v)))
        .filter(|(_, t)| *t >= lo && *t <= hi)
    {
        let px = x(t);
        write!(doc,r##"<path d="M{px:.2} {top}V{bottom}" stroke="#943d36" stroke-dasharray="5 3"/><text x="{px:.2}" y="{}">{}</text>"##,top-3.,if i==0{"A"}else{"B"}).unwrap();
    }
    doc.push_str("</svg>\n");
    print::write(path, &doc)
}
#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn export_range_and_escape_labels() {
        let mut d = crate::demo::dataset();
        d.name = "R&D <scope>".into();
        let dir = tempfile::tempdir().unwrap();
        let p = dir.path().join("view.svg");
        svg(&p, &d, &[0], [0., 1.], [Some(0.5), None], false).unwrap();
        let saved = std::fs::read_to_string(p).unwrap();
        assert!(saved.contains("R&amp;D &lt;scope&gt;") && saved.contains("stroke-dasharray="));
    }
}

type XY = (f64, f64);
pub(crate) struct RfChart<'a> {
    data: &'a Dataset,
    view: &'a session::RfView,
    pairs: Vec<(usize, usize)>,
    range: [f64; 2],
    pub center: XY,
    pub size: f64,
    pub radius: f64,
}
impl<'a> RfChart<'a> {
    pub fn new(
        data: &'a Dataset,
        view: &'a session::RfView,
        range: [f64; 2],
        width: f64,
        height: f64,
    ) -> Result<Self, String> {
        let pairs = view.resolve(data)?;
        if !range[0].is_finite() || !range[1].is_finite() || range[0] > range[1] {
            return Err("无效的扫描范围".into());
        }
        let mut c = Self {
            data,
            view,
            pairs,
            range,
            center: (width * 0.5, (height + 12.) * 0.5),
            size: ((width - 100.).min(height - 110.) * 0.5).max(1.),
            radius: 1.,
        };
        c.radius = if let Some(r) = view.radius {
            r
        } else {
            let peak = c
                .pairs
                .iter()
                .flat_map(|&pair| c.samples(pair))
                .filter_map(|(_, point)| point.map(|(x, y)| x.hypot(y)))
                .filter(|r| r.is_finite())
                .fold(0., f64::max);
            peak.max(if view.mode == session::RfMode::Smith {
                1.
            } else {
                1e-15
            })
        };
        Ok(c)
    }
    pub fn title(&self) -> String {
        match self.view.mode {
            session::RfMode::Polar => format!("Polar · 极坐标 · R = {:.5}", self.radius),
            session::RfMode::Smith => format!(
                "Smith · Z₀ = {:.4} Ω · |Γ| ≤ {:.4}",
                self.view.z0, self.radius
            ),
        }
    }
    pub fn label(&self, i: usize) -> String {
        let (r, j) = &self.view.pairs[i];
        let base = r.strip_suffix(" · Re");
        if base.is_some_and(|b| j.strip_suffix(" · Im") == Some(b)) {
            base.unwrap().into()
        } else {
            format!("{r} + j·{j}")
        }
    }
    pub fn len(&self) -> usize {
        self.pairs.len()
    }
    fn samples(
        &self,
        pair: (usize, usize),
    ) -> impl ExactSizeIterator<Item = (f64, Option<XY>)> + '_ {
        let a = &self.data.signals[pair.0];
        let b = &self.data.signals[pair.1];
        let (Values::Analog(re), Values::Analog(im)) = (&a.y, &b.y) else {
            unreachable!()
        };
        let n = a.x.len().min(re.len()).min(im.len());
        let time = &a.x[..n];
        let start = time.partition_point(|t| *t < self.range[0]);
        let end = time.partition_point(|t| *t <= self.range[1]);
        (start..end).map(move |i| (time[i], self.view.project(re[i], im[i])))
    }
    fn screen(&self, (x, y): XY) -> XY {
        (
            self.center.0 + (x / self.radius) * self.size,
            self.center.1 - (y / self.radius) * self.size,
        )
    }
    fn contains(&self, (x, y): XY) -> bool {
        x.hypot(y) <= self.radius * (1. + 1e-12)
    }
    pub fn grid(&self) -> Vec<Vec<XY>> {
        let mut grid = Vec::new();
        let r = self.radius;
        if self.view.mode == session::RfMode::Smith {
            grid.extend(session::smith_grid());
        }
        let rings = if self.view.mode == session::RfMode::Smith {
            vec![1.]
        } else {
            (1..=4).map(|k| r * k as f64 / 4.).collect()
        };
        for radius in rings {
            grid.push(
                (0..=128)
                    .map(|i| {
                        let t = i as f64 * std::f64::consts::TAU / 128.;
                        (radius * t.cos(), radius * t.sin())
                    })
                    .collect(),
            )
        }
        let spokes = if self.view.mode == session::RfMode::Smith {
            2
        } else {
            6
        };
        for i in 0..spokes {
            let a = i as f64 * std::f64::consts::PI / spokes as f64;
            let (dy, dx) = a.sin_cos();
            grid.push(vec![(-r * dx, -r * dy), (r * dx, r * dy)]);
        }
        grid.into_iter()
            .flat_map(|points| self.segments(points.into_iter().map(Some)))
            .collect()
    }
    pub fn ticks(&self) -> Vec<(XY, String)> {
        let r = self.radius;
        let mut labels = Vec::new();
        if self.view.mode == session::RfMode::Polar {
            for deg in (0..360).step_by(30) {
                let a = (deg as f64).to_radians();
                let (x, y) = self.screen((r * a.cos(), r * a.sin()));
                labels.push(((x + 15. * a.cos(), y - 12. * a.sin()), format!("{deg}°")));
            }
            for k in 1..=3 {
                let v = r * k as f64 / 4.;
                let (x, y) = self.screen((v, 0.));
                labels.push(((x, y + 10.), format!("{v:.3}")));
            }
        } else {
            for z in [0., 0.2, 0.5, 1., 2., 5.] {
                let p = ((z - 1.) / (z + 1.), 0.);
                if self.contains(p) {
                    let (x, y) = self.screen(p);
                    labels.push(((x, y + 10.), format!("{z}")));
                }
            }
            for reactance in [-2., -1., -0.5, 0.5, 1., 2.] {
                let q = reactance * reactance;
                let p = ((q - 1.) / (q + 1.), 2. * reactance / (q + 1.));
                if self.contains(p) {
                    let (x, y) = self.screen(p);
                    labels.push(((x + 10. * p.0, y - 10. * p.1), format!("{reactance:+}j")));
                }
            }
        }
        labels
    }
    fn segments(&self, points: impl IntoIterator<Item = Option<XY>>) -> Vec<Vec<XY>> {
        let mut out = Vec::new();
        let mut path = Vec::new();
        let mut prev = None;
        let flush = |out: &mut Vec<Vec<XY>>, path: &mut Vec<XY>| {
            if !path.is_empty() {
                out.push(std::mem::take(path));
            }
        };
        for cur in points {
            if let Some(point) = cur {
                if let Some(old) = prev {
                    if let Some((a, b)) = clip_disk(old, point, self.radius) {
                        let (a, b) = (self.screen(a), self.screen(b));
                        if path
                            .last()
                            .is_none_or(|v: &XY| (v.0 - a.0).hypot(v.1 - a.1) > 0.25)
                        {
                            flush(&mut out, &mut path);
                            path.push(a);
                        }
                        if path.len() > 1 {
                            let n = path.len();
                            let q = path[n - 2];
                            let last = path[n - 1];
                            if (last.0 - q.0).hypot(last.1 - q.1) < 0.6 {
                                path.pop();
                            }
                        }
                        path.push(b);
                    } else {
                        flush(&mut out, &mut path)
                    }
                } else if self.contains(point) {
                    path.push(self.screen(point))
                }
            } else {
                flush(&mut out, &mut path)
            }
            prev = cur;
        }
        flush(&mut out, &mut path);
        out
    }
    pub fn trace(&self, i: usize) -> Vec<Vec<XY>> {
        let samples = self.samples(self.pairs[i]);
        let bins = (self.size * 3.).ceil().max(1.) as usize;
        let group = samples.len().div_ceil(bins).max(1);
        if group == 1 {
            return self.segments(samples.map(|(_, p)| p));
        }
        // Keep frequency order, extrema in both dimensions, and discontinuities.
        // Picking still searches all source samples.
        let mut reduced = Vec::new();
        let mut first = None;
        let mut extrema = [(0, (0., 0.)); 6];
        let flush = |reduced: &mut Vec<Option<XY>>, extrema: &mut [(usize, XY); 6]| {
            extrema.sort_unstable_by_key(|(i, _)| *i);
            let mut last = None;
            for &(i, p) in &*extrema {
                if last != Some(i) {
                    reduced.push(Some(p));
                    last = Some(i)
                }
            }
        };
        for (i, (_, coord)) in samples.enumerate() {
            let Some(p) = coord else {
                if first.take().is_some() {
                    flush(&mut reduced, &mut extrema);
                }
                if reduced.last().is_some_and(Option::is_some) {
                    reduced.push(None)
                }
                continue;
            };
            if first.is_none() {
                extrema = [(i, p); 6];
                first = Some(i);
            }
            if p.0 < extrema[1].1 .0 {
                extrema[1] = (i, p)
            }
            if p.0 > extrema[2].1 .0 {
                extrema[2] = (i, p)
            }
            if p.1 < extrema[3].1 .1 {
                extrema[3] = (i, p)
            }
            if p.1 > extrema[4].1 .1 {
                extrema[4] = (i, p)
            }
            extrema[5] = (i, p);
            if (i + 1) % group == 0 {
                flush(&mut reduced, &mut extrema);
                first = None;
            }
        }
        if first.is_some() {
            flush(&mut reduced, &mut extrema)
        }
        self.segments(reduced)
    }
    pub fn nearest(&self, x: f64, y: f64) -> Option<f64> {
        let mut best = f64::INFINITY;
        let mut t = None;
        for &pair in &self.pairs {
            for (at, p) in self.samples(pair) {
                if let Some(coords) = p.filter(|p| self.contains(*p)) {
                    let (px, py) = self.screen(coords);
                    let dist = (px - x).hypot(py - y);
                    if dist < best {
                        best = dist;
                        t = Some(at)
                    }
                }
            }
        }
        t
    }
    pub fn marker(&self, i: usize, t: f64) -> Option<(Option<XY>, String)> {
        if !(self.range[0]..=self.range[1]).contains(&t) {
            return None;
        }
        let (a, b) = self.pairs[i];
        let (a, b) = (&self.data.signals[a], &self.data.signals[b]);
        if t < *a.x.first()? || t > *a.x.last()? {
            return None;
        }
        let (Values::Analog(ar), Values::Analog(ai)) = (&a.y, &b.y) else {
            return None;
        };
        let re = crate::analysis::interpolate(&a.x, ar, t)?;
        let im = crate::analysis::interpolate(&a.x, ai, t)?;
        let (x, y) = self.view.project(re, im)?;
        let readout = if self.view.mode == session::RfMode::Smith {
            let z = self
                .view
                .impedance(x, y)
                .map(|(r, i)| format!("{r:.5}{i:+.5}j Ω"))
                .unwrap_or_else(|| "∞ Ω".into());
            format!("Γ={x:.5}{y:+.5}j   Z={z}")
        } else {
            format!(
                "Re={re:.5}   Im={im:.5}   |v|={:.5}   ∠{:.3}°",
                re.hypot(im),
                im.atan2(re).to_degrees()
            )
        };
        Some((self.contains((x, y)).then(|| self.screen((x, y))), readout))
    }
}
fn clip_disk(a: XY, b: XY, r: f64) -> Option<(XY, XY)> {
    let inside = |p: XY| p.0.hypot(p.1) <= r * (1. + 1e-12);
    if inside(a) && inside(b) {
        return Some((a, b));
    }
    let scale = r
        .max(a.0.abs())
        .max(a.1.abs())
        .max(b.0.abs())
        .max(b.1.abs());
    let (x, y) = (a.0 / scale, a.1 / scale);
    let (u, v) = (b.0 / scale, b.1 / scale);
    let (dx, dy) = (u - x, v - y);
    let q = dx * dx + dy * dy;
    if q == 0. {
        return None;
    }
    let h = x * dx + y * dy;
    let cross = x * dy - y * dx;
    let disc = (r / scale) * (r / scale) * q - cross * cross;
    if disc < 0. {
        return None;
    }
    let k = disc.sqrt();
    let l = ((-h - k) / q).max(0.);
    let t = ((-h + k) / q).min(1.);
    if l > t {
        return None;
    }
    let at = |s: f64| ((x + s * dx) * scale, (y + s * dy) * scale);
    Some((at(l), at(t)))
}
pub fn svg_rf(
    path: &Path,
    data: &Dataset,
    view: &session::RfView,
    range: [f64; 2],
    cursors: [Option<f64>; 2],
) -> Result<(), String> {
    let chart = RfChart::new(data, view, range, 800., 700.)?;
    let mut captions = vec![];
    let mut marks = vec![];
    for i in 0..chart.len() {
        captions.push((COLORS[i % COLORS.len()], chart.label(i)));
        for (k, t) in cursors.iter().enumerate() {
            if let Some(t) = t {
                if let Some((p, txt)) = chart.marker(i, *t) {
                    let id = if k == 0 { "A" } else { "B" };
                    captions.push((
                        COLORS[i % COLORS.len()],
                        format!("{id} {t:.5e} {}   {txt}", data.unit),
                    ));
                    if let Some(p) = p {
                        marks.push((id, p));
                    }
                }
            }
        }
    }
    let height = 720 + captions.len() * 22;
    let mut doc = format!(
        r##"<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 800 {height}" font-family="sans-serif" font-size="13"><title>{}</title><rect width="100%" height="100%" fill="white"/><text x="15" y="22">{} · {}</text>"##,
        xml(&data.name),
        xml(&data.name),
        xml(&chart.title())
    );
    let draw = |doc: &mut String, pts: &[XY], color: &str, stroke: f64| {
        if pts.len() == 1 {
            let (x, y) = pts[0];
            write!(
                doc,
                r#"<circle cx="{x:.2}" cy="{y:.2}" r="2" fill="{color}"/>"#
            )
            .unwrap();
            return;
        }
        let mut shape = String::new();
        for (i, &(x, y)) in pts.iter().enumerate() {
            write!(shape, "{}{x:.2} {y:.2}", if i == 0 { 'M' } else { 'L' }).unwrap();
        }
        write!(
            doc,
            r#"<path d="{shape}" stroke="{color}" stroke-width="{stroke}" fill="none"/>"#
        )
        .unwrap();
    };
    for line in chart.grid() {
        draw(&mut doc, &line, "#cdd7dd", 0.8);
    }
    for ((x, y), t) in chart.ticks() {
        write!(
            doc,
            r##"<text x="{x:.2}" y="{y:.2}" text-anchor="middle" fill="#50616a">{}</text>"##,
            xml(&t)
        )
        .unwrap();
    }
    for i in 0..chart.len() {
        for line in chart.trace(i) {
            draw(&mut doc, &line, COLORS[i % COLORS.len()], 1.8);
        }
    }
    for (id, (x, y)) in marks {
        write!(doc,r##"<circle cx="{x:.2}" cy="{y:.2}" r="4" fill="white" stroke="#923f38"/><text x="{:.2}" y="{:.2}">{id}</text>"##,x+6.,y-4.).unwrap();
    }
    for (i, (color, txt)) in captions.iter().enumerate() {
        write!(
            doc,
            r#"<text x="16" y="{}" fill="{color}">{}</text>"#,
            706 + i * 22,
            xml(txt)
        )
        .unwrap();
    }
    doc.push_str("</svg>\n");
    print::write(path, &doc)
}

#[cfg(test)]
mod rf_tests {
    use super::*;
    #[test]
    fn smith_mapped_impedance_and_real_picker_match_svg() {
        let mut d = crate::demo::dataset();
        let axis: std::sync::Arc<[f64]> = vec![1e9, 2e9, 3e9].into();
        d.signals = vec![("Z.re", vec![0., 50., 50.]), ("Z.im", vec![0., 0., 50.])]
            .into_iter()
            .map(|(n, y)| crate::io::Signal {
                name: n.into(),
                x: axis.clone(),
                y: Values::analog(y),
            })
            .collect();
        d.unit = "Hz".into();
        let rf = session::RfView {
            mode: session::RfMode::Smith,
            input: session::SmithInput::Impedance,
            z0: 50.,
            radius: None,
            pairs: vec![("Z.re".into(), "Z.im".into())],
        };
        let chart = RfChart::new(&d, &rf, [1e9, 3e9], 800., 700.).unwrap();
        let (p, message) = chart.marker(0, 3e9).unwrap();
        let expected = chart.screen((0.2, 0.4));
        let actual = p.unwrap();
        assert!((actual.0 - expected.0).abs() < 1e-9 && (actual.1 - expected.1).abs() < 1e-9);
        assert_eq!(chart.nearest(actual.0, actual.1), Some(3e9));
        assert!(message.contains("50.00000+50.00000j Ω"));
        let tmp = tempfile::tempdir().unwrap();
        let file = tmp.path().join("rf.svg");
        svg_rf(&file, &d, &rf, [1e9, 3e9], [Some(3e9), None]).unwrap();
        let saved = std::fs::read_to_string(file).unwrap();
        assert!(
            saved.contains("50.00000+50.00000j Ω")
                && saved.contains(&format!(
                    "cx=\"{:.2}\" cy=\"{:.2}\"",
                    expected.0, expected.1
                ))
        );
        let clipped = clip_disk((-2., 0.), (2., 0.), 1.).unwrap();
        assert_eq!(clipped, ((-1., 0.), (1., 0.)));
    }
}
