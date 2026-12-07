use super::{
    model::{axis, fmt, Page},
    App,
};
use crate::{
    analysis,
    io::Values,
    session::{smith_grid, RfMode, RfView, SmithInput},
};
use eframe::egui::{self, pos2, vec2, Align2, Color32, FontId, Pos2, Rect, Sense, Shape, Stroke};
use std::sync::Arc;

const COLORS: [Color32; 5] = [
    Color32::from_rgb(103, 223, 183),
    Color32::from_rgb(246, 188, 109),
    Color32::from_rgb(168, 165, 255),
    Color32::from_rgb(244, 152, 182),
    Color32::from_rgb(127, 197, 241),
];
const GRID: Color32 = Color32::from_rgb(53, 76, 85);
const TEXT: Color32 = Color32::from_rgb(193, 208, 216);

#[derive(Clone, Copy)]
struct Sample {
    index: usize,
    x: f64,
    y: f64,
}
struct Trace {
    re: usize,
    im: usize,
    name: String,
    points: Vec<Option<Sample>>,
}
struct Geometry {
    source: usize,
    view: RfView,
    range: [f64; 2],
    traces: Vec<Trace>,
    extent: f64,
}
#[derive(Default)]
pub(super) struct Plane {
    cache: Option<Geometry>,
}

impl Geometry {
    fn new(page: &Page, view: &RfView) -> Result<Self, String> {
        let mut traces = vec![];
        let mut extent: f64 = 0.;
        for (re, im) in view.resolve(&page.run.data)? {
            let (a, b) = (&page.run.data.signals[re], &page.run.data.signals[im]);
            let (Values::Analog(real), Values::Analog(imag)) = (&a.y, &b.y) else {
                unreachable!()
            };
            let start = a.x.partition_point(|x| *x < page.range[0]);
            let stop = a.x.partition_point(|x| *x <= page.range[1]);
            let chunk = (stop - start).div_ceil(3072).max(1);
            let mut points = Vec::new();
            for i in (start..stop).step_by(chunk) {
                let mut extremes: [Option<Sample>; 6] = [None; 6];
                let mut gap = false;
                for j in i..(i + chunk).min(stop) {
                    let Some((x, y)) = view.project(real[j], imag[j]) else {
                        gap = true;
                        continue;
                    };
                    extent = extent.max(x.hypot(y));
                    let s = Sample { index: j, x, y };
                    extremes[0].get_or_insert(s);
                    extremes[5] = Some(s);
                    if extremes[1].is_none_or(|p| x < p.x) {
                        extremes[1] = Some(s);
                    }
                    if extremes[2].is_none_or(|p| x > p.x) {
                        extremes[2] = Some(s);
                    }
                    if extremes[3].is_none_or(|p| y < p.y) {
                        extremes[3] = Some(s);
                    }
                    if extremes[4].is_none_or(|p| y > p.y) {
                        extremes[4] = Some(s);
                    }
                }
                extremes.sort_by_key(|p| p.map_or(usize::MAX, |s| s.index));
                let mut last = None;
                if gap {
                    points.push(None);
                }
                for s in extremes.into_iter().flatten() {
                    if last != Some(s.index) {
                        points.push(Some(s));
                        last = Some(s.index);
                        if gap {
                            points.push(None);
                        }
                    }
                }
            }
            let name = a
                .name
                .strip_suffix(" · Re")
                .map(str::to_owned)
                .unwrap_or_else(|| format!("{} + j({})", a.name, b.name));
            traces.push(Trace {
                re,
                im,
                name,
                points,
            });
        }
        Ok(Self {
            source: Arc::as_ptr(&page.run) as usize,
            view: view.clone(),
            range: page.range,
            traces,
            extent,
        })
    }
    fn matches(&self, p: &Page, v: &RfView) -> bool {
        self.source == Arc::as_ptr(&p.run) as usize
            && self.range == p.range
            && self.view.mode == v.mode
            && self.view.input == v.input
            && self.view.z0 == v.z0
            && self.view.pairs == v.pairs
    }
}

impl Plane {
    pub(super) fn show(&mut self, ui: &mut egui::Ui, p: &mut Page, marker: usize) {
        let view = p.rf.as_ref().unwrap();
        if self
            .cache
            .as_ref()
            .is_none_or(|cached| !cached.matches(p, view))
        {
            match Geometry::new(p, view) {
                Ok(g) => self.cache = Some(g),
                Err(e) => {
                    ui.label(e);
                    return;
                }
            }
        }
        let g = self.cache.as_ref().unwrap();
        let size = ui.available_size();
        if size.x < 80. || size.y < 90. {
            return;
        }
        let (response, paint) = ui.allocate_painter(size, Sense::click_and_drag());
        let rect = response.rect;
        paint.rect_filled(rect, 0., Color32::from_rgb(19, 27, 33));
        let title = if view.mode == RfMode::Polar {
            "极坐标图"
        } else {
            "Smith 图"
        };
        let header = if view.mode == RfMode::Polar {
            title.to_owned()
        } else {
            format!("{title}  ·  Z₀ = {} Ω", fmt(view.z0))
        };
        paint.text(
            rect.left_top() + vec2(9., 6.),
            Align2::LEFT_TOP,
            header,
            FontId::proportional(14.),
            TEXT,
        );
        let free = Rect::from_min_max(
            rect.left_top() + vec2(36., 33.),
            rect.right_bottom() - vec2(36., 45.),
        );
        let center = free.center();
        let radius = (free.width().min(free.height()) * 0.5).max(4.);
        let extent = view.radius.unwrap_or(if g.extent.is_finite() {
            g.extent.max(if view.mode == RfMode::Smith {
                1.
            } else {
                1e-15
            })
        } else {
            1.
        });
        let xy = |x: f64, y: f64| {
            pos2(
                center.x + (x / extent).clamp(-10., 10.) as f32 * radius,
                center.y - (y / extent).clamp(-10., 10.) as f32 * radius,
            )
        };
        let graph = paint.with_clip_rect(free.intersect(paint.clip_rect()));
        for (x0, y0, x1, y1) in [(-extent, 0., extent, 0.), (0., -extent, 0., extent)] {
            graph.line_segment([xy(x0, y0), xy(x1, y1)], Stroke::new(1_f32, GRID));
        }
        if view.mode == RfMode::Smith {
            for line in smith_grid() {
                let points = line.into_iter().map(|(x, y)| xy(x, y)).collect();
                graph.add(Shape::line(points, Stroke::new(0.75_f32, GRID)));
            }
            let ur = (radius as f64 / extent).min(1e5) as f32;
            graph.circle_stroke(center, ur, Stroke::new(1.3_f32, TEXT));
            for r in [0.2, 0.5, 1., 2., 5.] {
                let at = xy((r - 1.) / (r + 1.), 0.);
                graph.text(
                    at + vec2(2., 2.),
                    Align2::LEFT_TOP,
                    r.to_string(),
                    FontId::monospace(10.),
                    TEXT,
                );
            }
        } else {
            for k in 1..=4 {
                let r = k as f32 / 4.;
                graph.circle_stroke(center, r * radius, Stroke::new(1_f32, GRID));
                graph.text(
                    center + vec2(r * radius - 2., 2.),
                    Align2::RIGHT_TOP,
                    fmt(extent * f64::from(r)),
                    FontId::monospace(10.),
                    TEXT,
                );
            }
            for degrees in (30..360).step_by(30) {
                let a = (degrees as f64).to_radians();
                graph.line_segment(
                    [center, xy(extent * a.cos(), extent * a.sin())],
                    Stroke::new(0.7_f32, GRID),
                );
            }
        }
        for (x, y, text) in [
            (1., 0., "Re"),
            (0., 1., "+j"),
            (-1., 0., "−Re"),
            (0., -1., "−j"),
        ] {
            let at = xy(x * extent, y * extent);
            paint.text(
                at + vec2((x * 13.) as f32, (-y * 8.) as f32),
                Align2::CENTER_CENTER,
                text,
                FontId::monospace(11.),
                TEXT,
            );
        }
        let pointer = response
            .hover_pos()
            .or_else(|| response.interact_pointer_pos());
        let mut nearest: Option<(f32, usize, Sample)> = None;
        for (i, t) in g.traces.iter().enumerate() {
            let color = COLORS[i % COLORS.len()];
            let mut strip = vec![];
            for sample in &t.points {
                if let Some(s) = sample {
                    let pt = xy(s.x, s.y);
                    strip.push(pt);
                    if t.points.len() <= 96 {
                        graph.circle_filled(pt, 2., color);
                    }
                    if let Some(at) = pointer {
                        let d = at.distance_sq(pt);
                        if nearest.is_none_or(|(old, _, _)| d < old) {
                            nearest = Some((d, i, *s));
                        }
                    }
                } else {
                    draw(&graph, &mut strip, color);
                }
            }
            draw(&graph, &mut strip, color);
            if i < 4 {
                paint.text(
                    pos2(rect.right() - 8., rect.top() + 5. + i as f32 * 15.),
                    Align2::RIGHT_TOP,
                    &t.name,
                    FontId::proportional(12.),
                    color,
                );
            }
        }
        if let Some((_, i, s)) = nearest.filter(|(d, _, _)| *d < 225.) {
            graph.circle_stroke(xy(s.x, s.y), 4., Stroke::new(1.4_f32, TEXT));
            if response.clicked() || response.dragged() {
                p.cursors[marker] = Some(p.run.data.signals[g.traces[i].re].x[s.index]);
            }
        }
        let mut selected_sample = None;
        for (k, t) in p.cursors.iter().enumerate() {
            if let Some(x) = t {
                for (i, trace) in g.traces.iter().enumerate() {
                    let a = &p.run.data.signals[trace.re];
                    let b = &p.run.data.signals[trace.im];
                    if a.x.first().is_none_or(|lo| x < lo) || a.x.last().is_none_or(|hi| x > hi) {
                        continue;
                    }
                    if let (Values::Analog(re), Values::Analog(im)) = (&a.y, &b.y) {
                        if let Some((u, v)) = analysis::interpolate(&a.x, re, *x)
                            .zip(analysis::interpolate(&a.x, im, *x))
                            .and_then(|(r, i)| view.project(r, i))
                        {
                            if k == marker && selected_sample.is_none() {
                                selected_sample = Some((i, *x, u, v));
                            }
                            let at = xy(u, v);
                            graph.circle_stroke(at, 4., Stroke::new(1.3_f32, TEXT));
                            graph.text(
                                at + vec2(4., -3.),
                                Align2::LEFT_BOTTOM,
                                ["A", "B"][k],
                                FontId::monospace(11.),
                                TEXT,
                            );
                        }
                    }
                }
            }
        }
        let hover = nearest
            .filter(|(d, _, _)| *d < 900.)
            .map(|(_, i, s)| (i, p.run.data.signals[g.traces[i].re].x[s.index], s.x, s.y));
        if let Some((i, f, real, imag)) = hover.or(selected_sample) {
            let trace = &g.traces[i];
            let mut label = format!(
                "{}  ·  {}   Re {}   Im {}   |{}| {}   ∠ {:.2}°",
                trace.name,
                axis(f, &p.run.data.unit),
                fmt(real),
                fmt(imag),
                if view.mode == RfMode::Smith {
                    "Γ"
                } else {
                    "z"
                },
                fmt(real.hypot(imag)),
                imag.atan2(real).to_degrees()
            );
            if view.mode == RfMode::Smith {
                if let Some((r, x)) = view.impedance(real, imag) {
                    label.push_str(&format!("   Z = {} + j({}) Ω", fmt(r), fmt(x)));
                }
            }
            paint.text(
                rect.left_bottom() + vec2(8., -8.),
                Align2::LEFT_BOTTOM,
                label,
                FontId::monospace(12.),
                TEXT,
            );
        }
    }
}
fn draw(p: &egui::Painter, points: &mut Vec<Pos2>, color: Color32) {
    if points.len() == 1 {
        p.circle_filled(points[0], 2., color);
        points.clear();
    } else if !points.is_empty() {
        p.add(Shape::line(
            std::mem::take(points),
            Stroke::new(1.4_f32, color),
        ));
    }
}

impl App {
    pub(super) fn configure_rf(&mut self, mode: RfMode) {
        let p = &self.pages[self.active];
        let data = &p.run.data;
        let analog: Vec<_> = data
            .signals
            .iter()
            .filter(|s| matches!(s.y, Values::Analog(_)))
            .collect();
        if analog.len() < 2 {
            self.status = "复平面至少需要两个模拟分量".into();
            return;
        }
        let preferred = p
            .highlight
            .and_then(|i| data.signals[i].name.rsplit_once(" · ").map(|pair| pair.0));
        let find_pair = |base: &str| {
            let a = format!("{base} · Re");
            let b = format!("{base} · Im");
            (analog.iter().any(|s| s.name == a) && analog.iter().any(|s| s.name == b))
                .then_some((a, b))
        };
        let pair = preferred
            .and_then(find_pair)
            .or_else(|| {
                analog
                    .iter()
                    .filter_map(|s| s.name.strip_suffix(" · Re"))
                    .find_map(find_pair)
            })
            .unwrap_or_else(|| (analog[0].name.clone(), analog[1].name.clone()));
        let input = if pair.0.to_ascii_uppercase().starts_with('S') {
            SmithInput::Reflection
        } else {
            SmithInput::Impedance
        };
        self.rf_editor = Some(RfView {
            mode,
            input,
            z0: 50.,
            radius: None,
            pairs: vec![pair],
        });
    }
    pub(super) fn rf_dialog(&mut self, ctx: &egui::Context) {
        let Some(v) = &mut self.rf_editor else { return };
        let mut open = true;
        let mut submit = false;
        let p = &self.pages[self.active];
        egui::Window::new("复数轨迹设置")
            .open(&mut open)
            .show(ctx, |ui| {
                let (re, im) = &mut v.pairs[0];
                for (id, (label, value)) in [("实部", re), ("虚部", im)].into_iter().enumerate()
                {
                    ui.horizontal(|ui| {
                        ui.label(label);
                        egui::ComboBox::from_id_salt(("rf_component", id))
                            .selected_text(value.as_str())
                            .show_ui(ui, |ui| {
                                for s in p
                                    .run
                                    .data
                                    .signals
                                    .iter()
                                    .filter(|s| matches!(s.y, Values::Analog(_)))
                                {
                                    ui.selectable_value(value, s.name.clone(), &s.name);
                                }
                            });
                    });
                }
                if v.mode == RfMode::Smith {
                    ui.horizontal(|ui| {
                        ui.label("输入量");
                        for (label, kind) in [
                            ("反射系数 Γ", SmithInput::Reflection),
                            ("阻抗 Z", SmithInput::Impedance),
                            ("导纳 Y", SmithInput::Admittance),
                        ] {
                            ui.selectable_value(&mut v.input, kind, label);
                        }
                    });
                    ui.horizontal(|ui| {
                        ui.label("参考阻抗 (Ω)");
                        ui.add(
                            egui::DragValue::new(&mut v.z0)
                                .speed(0.5)
                                .range(1e-12..=1e15),
                        );
                    });
                }
                submit = ui.button("生成复平面视图").clicked();
            });
        if submit {
            match v.resolve(&p.run.data) {
                Ok(pairs) => {
                    let mut page = p.clone();
                    page.rf = Some(v.clone());
                    page.shown = pairs.into_iter().flat_map(|(i, j)| [i, j]).collect();
                    page.highlight = page.shown.first().copied();
                    self.pages.push(page);
                    self.select_page(self.pages.len() - 1);
                    open = false;
                }
                Err(e) => self.status = e,
            }
        }
        if !open {
            self.rf_editor = None;
        }
    }
}
