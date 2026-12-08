use super::model::{axis, fmt, sample, Page};
use crate::{io::Values, render::Point};
use eframe::egui::{self, pos2, vec2, Align2, Color32, FontId, Pos2, Rect, Sense, Shape, Stroke};
use std::{
    collections::HashMap,
    sync::{Arc, Weak},
};

const GRID: Color32 = Color32::from_rgb(43, 57, 67);
const MUTED: Color32 = Color32::from_rgb(157, 175, 188);
const LABEL: Color32 = Color32::from_rgb(218, 229, 235);
const COLORS: [Color32; 6] = [
    Color32::from_rgb(103, 223, 183),
    Color32::from_rgb(246, 188, 109),
    Color32::from_rgb(168, 165, 255),
    Color32::from_rgb(244, 152, 182),
    Color32::from_rgb(127, 197, 241),
    Color32::from_rgb(217, 225, 125),
];
const CURSORS: [Color32; 2] = [
    Color32::from_rgb(255, 215, 111),
    Color32::from_rgb(134, 193, 255),
];

struct Cache {
    range: [f64; 2],
    width: usize,
    log_x: bool,
    points: Vec<Point>,
}
enum Drag {
    Pan([f64; 2]),
    Marker(usize),
    Box(f64),
}
#[derive(Default)]
pub struct Chart {
    rf: super::rf::Plane,
    cache: HashMap<usize, Cache>,
    drag: Option<Drag>,
    last_click: Option<Pos2>,
    context_row: Option<usize>,
    canvas_id: Option<egui::Id>,
    group_bands: Option<(Weak<super::Run>, Vec<usize>, Arc<GroupBands>)>,
    pub(super) group_drop: Option<(usize, Vec<usize>)>,
    pub marker: usize,
    pub snap: bool,
}

struct GroupBands {
    tracks: Vec<(usize, usize)>,
    ordered: bool,
    max_members: usize,
    ids: Vec<Vec<usize>>,
    bounds: Vec<Option<(f64, f64)>>,
}

impl GroupBands {
    fn from_page(p: &Page) -> Option<Self> {
        if !p.overlay || p.group_lanes.is_empty() {
            return None;
        }
        let mut bands = Self {
            tracks: vec![],
            ordered: true,
            max_members: 0,
            ids: vec![],
            bounds: vec![],
        };
        let mut rows = HashMap::new();
        for &id in &p.shown {
            let &(signal, _) = p.group_lanes.get(id)?;
            let row = *rows.entry(signal).or_insert_with(|| {
                bands.bounds.push(None);
                bands.ids.push(vec![]);
                bands.ids.len() - 1
            });
            let offset = bands.ids[row].len();
            bands.ids[row].push(id);
            bands.ordered &= bands.tracks.last().is_none_or(|prev| prev.0 <= row);
            bands.tracks.push((row, offset));
            bands.max_members = bands.max_members.max(offset + 1);
            if let Some((lo, hi)) = p.run.indexes[id].bounds(&p.run.data.signals[id]) {
                let old = bands.bounds[row].unwrap_or((lo, hi));
                bands.bounds[row] = Some((old.0.min(lo), old.1.max(hi)));
            }
        }
        Some(bands)
    }
}

impl Chart {
    pub fn reset(&mut self) {
        self.cache = HashMap::new();
        self.group_bands = None;
        self.rf = Default::default();
        self.last_click = None;
        self.context_row = None;
        self.canvas_id = None;
        self.drag = None;
    }
    pub fn has_keyboard_focus(&self, ctx: &egui::Context) -> bool {
        self.canvas_id
            .is_some_and(|id| ctx.memory(|m| m.has_focus(id)))
    }
    fn navigation(&self, ui: &egui::Ui, p: &mut Page, canvas: &egui::Response) {
        if !canvas.has_focus() && (!canvas.hovered() || ui.ctx().wants_keyboard_input()) {
            return;
        }
        use egui::Key;
        let previous_fit = p.fit_rows;
        ui.input_mut(|input| {
            input.events.retain(|event| {
                let egui::Event::Key {
                    key,
                    pressed,
                    modifiers,
                    ..
                } = event
                else {
                    return true;
                };
                let ctrl =
                    modifiers.ctrl && !modifiers.alt && !modifiers.shift && !modifiers.mac_cmd;
                if ctrl && *pressed {
                    match key {
                        Key::U => p.step_history(true),
                        Key::T => p.fit_rows = true,
                        _ => return true,
                    }
                } else if modifiers.is_none() {
                    match (key, pressed) {
                        (Key::R, true) => p.step_history(false),
                        (Key::X, true) | (Key::I, false) => p.fit(),
                        (Key::F | Key::F9, true) => p.jump_cursor(self.marker, true),
                        (Key::B, true) => p.jump_cursor(self.marker, false),
                        (Key::ArrowLeft | Key::ArrowRight, true) => {
                            let fraction = if *key == Key::ArrowRight { 0.5 } else { -0.5 };
                            let axis = p.axis();
                            p.set_range([axis.at(fraction), axis.at(1. + fraction)]);
                        }
                        _ => return true,
                    }
                } else {
                    return true;
                }
                false
            });
        });
        if p.fit_rows != previous_fit {
            ui.ctx().request_repaint();
        }
    }
    fn place(&self, p: &mut Page, marker: usize, mut x: f64, row: Option<usize>) {
        if self.snap {
            if let Some(signal) = row.or(p.highlight).and_then(|i| p.run.data.signals.get(i)) {
                let split = signal.x.partition_point(|&t| t < x);
                if let Some(near) = signal.x
                    [split.saturating_sub(1)..(split + 1).min(signal.x.len())]
                    .iter()
                    .min_by(|a, b| (*a - x).abs().total_cmp(&(*b - x).abs()))
                {
                    x = *near;
                }
            }
        }
        p.cursors[marker] = Some(x);
    }

    pub fn show(&mut self, ui: &mut egui::Ui, p: &mut Page) {
        if p.rf.is_some() {
            self.rf.show(ui, p, self.marker);
            return;
        }
        let full = ui.available_size();
        if full.x < 65. || full.y < 30. {
            return;
        }
        let gutter = (full.x * 0.19).clamp(95., 198.).min(full.x * 0.42);
        // The signal-name gutter scrolls vertically. A wheel over a curve zooms its x axis.
        if ui.rect_contains_pointer(ui.available_rect_before_wrap()) {
            if let Some(pos) = ui.ctx().pointer_hover_pos() {
                let left = ui.min_rect().left() + gutter;
                if pos.x >= left && !ui.input(|i| i.modifiers.shift) {
                    let dy = ui.input_mut(|i| {
                        let dy = i.smooth_scroll_delta.y;
                        i.smooth_scroll_delta.y = 0.;
                        dy
                    });
                    if dy.abs() > 0.01 {
                        let frac =
                            ((pos.x - left) / (full.x - gutter - 12.).max(1.)).clamp(0., 1.) as f64;
                        p.zoom(frac, f64::exp((-f64::from(dy) * 0.006).clamp(-2., 2.)));
                    }
                }
            }
        }
        if p.overlay && !p.group_lanes.is_empty() {
            if self.group_bands.as_ref().is_none_or(|(run, shown, _)| {
                run.as_ptr() != Arc::as_ptr(&p.run) || shown != &p.shown
            }) {
                self.group_bands = GroupBands::from_page(p)
                    .map(|b| (Arc::downgrade(&p.run), p.shown.clone(), Arc::new(b)));
            }
        } else {
            self.group_bands = None;
        }
        let groups = self.group_bands.as_ref().map(|(_, _, g)| Arc::clone(g));
        let rows = groups
            .as_ref()
            .map(|g| g.ids.len().max(1))
            .unwrap_or_else(|| if p.overlay { 1 } else { p.shown.len().max(1) });
        let min_row_height: f32 = if p.fit_rows { 24. } else { 95. };
        let min_row_height = groups
            .as_ref()
            .map(|g| g.max_members)
            .map_or(min_row_height, |n| min_row_height.max(n as f32 * 22. + 12.));
        let height = full.y.max(min_row_height * rows as f32 + 34.);
        egui::ScrollArea::vertical()
            .id_salt("signal_rows")
            .auto_shrink([false, false])
            .show(ui, |ui| {
                let (response, painter) = ui
                    .allocate_painter(vec2(ui.available_width(), height), Sense::click_and_drag());
                self.canvas_id = Some(response.id);
                if response.clicked() || response.drag_started() {
                    response.request_focus();
                }
                self.navigation(ui, p, &response);
                let rect = response.rect;
                let bottom = rect.bottom() - 28.;
                let plot = Rect::from_min_max(
                    pos2(rect.left() + gutter, rect.top() + 8.),
                    pos2(rect.right() - 12., bottom),
                );
                if plot.width() <= 1. {
                    return;
                }
                let unit = &p.run.data.unit;
                let [lo, hi] = p.range;
                let coord = p.axis();
                let to_px =
                    |t: f64| plot.left() + coord.fraction(t).clamp(-32., 33.) as f32 * plot.width();
                let to_x =
                    |x: f32| coord.at(f64::from(((x - plot.left()) / plot.width()).clamp(0., 1.)));
                let row_h = plot.height() / rows as f32;
                painter.rect_filled(rect, 0., Color32::from_rgb(19, 27, 33));
                let active_row = |pos: Pos2| {
                    if let Some(groups) = &groups {
                        let row = ((pos.y - plot.top()) / row_h).floor().max(0.) as usize;
                        groups.ids.get(row).and_then(|ids| {
                            let offset = ((pos.y - plot.top() - row as f32 * row_h - 5.) / 22.)
                                .max(0.) as usize;
                            if pos.x < plot.left() {
                                ids.get(offset.min(ids.len() - 1)).copied()
                            } else {
                                p.highlight
                                    .filter(|id| ids.contains(id))
                                    .or_else(|| ids.first().copied())
                            }
                        })
                    } else if p.overlay {
                        p.highlight
                    } else {
                        let row = ((pos.y - plot.top()) / row_h).floor().max(0.) as usize;
                        p.shown.get(row).copied()
                    }
                };
                let width = plot.width().ceil() as usize;
                let ticks = (plot.width() / 110.).round().clamp(2., 12.) as usize;
                for value in coord.ticks(ticks) {
                    let fraction = coord.fraction(value) as f32;
                    let x = plot.left() + fraction * plot.width();
                    painter.line_segment(
                        [pos2(x, plot.top()), pos2(x, plot.bottom())],
                        Stroke::new(1_f32, GRID),
                    );
                    let alignment = if fraction > 0.96 {
                        Align2::RIGHT_TOP
                    } else if fraction < 0.04 {
                        Align2::LEFT_TOP
                    } else {
                        Align2::CENTER_TOP
                    };
                    painter.text(
                        pos2(x, bottom + 6.),
                        alignment,
                        axis(value, unit),
                        FontId::monospace(11.),
                        MUTED,
                    );
                }
                let bounds = if p.overlay && groups.is_none() {
                    p.shown
                        .iter()
                        .filter_map(|&i| p.run.indexes[i].bounds(&p.run.data.signals[i]))
                        .reduce(|a, b| (a.0.min(b.0), a.1.max(b.1)))
                } else {
                    None
                };
                let visible = painter.clip_rect();
                let lanes = if !visible.intersects(plot) {
                    0..0
                } else if let Some(g) = groups.as_ref().filter(|g| g.ordered) {
                    let row_at = |y: f32| ((y - plot.top()) / row_h).floor().max(0.) as usize;
                    g.tracks
                        .partition_point(|(r, _)| *r < row_at(visible.top()))
                        ..g.tracks
                            .partition_point(|(r, _)| *r <= row_at(visible.bottom()))
                } else if p.overlay {
                    0..p.shown.len()
                } else {
                    let row_at = |y: f32| ((y - plot.top()) / row_h).floor().max(0.) as usize;
                    row_at(visible.top()).min(p.shown.len())
                        ..row_at(visible.bottom())
                            .saturating_add(1)
                            .min(p.shown.len())
                };
                let visible_ids = &p.shown[lanes.clone()];
                if !p.overlay {
                    self.cache.retain(|id, _| visible_ids.contains(id));
                } else if self.cache.len() > visible_ids.len() {
                    let keep: std::collections::HashSet<_> = visible_ids.iter().copied().collect();
                    self.cache.retain(|id, _| keep.contains(id));
                }
                for (r, &id) in lanes.zip(visible_ids) {
                    let (row, legend_index) = groups
                        .as_ref()
                        .map(|g| g.tracks[r])
                        .unwrap_or_else(|| if p.overlay { (0, r) } else { (r, 0) });
                    let top = plot.top() + row as f32 * row_h;
                    let band =
                        Rect::from_min_max(pos2(plot.left(), top), pos2(plot.right(), top + row_h));
                    if !visible.intersects(band) {
                        continue;
                    }
                    let s = &p.run.data.signals[id];
                    let color = COLORS[r % COLORS.len()];
                    let row_painter = painter.with_clip_rect(band.intersect(visible));
                    let logic_width = p.run.logic_widths[id];
                    let (min, max) = if !p.overlay && logic_width > 0 {
                        (0., 1.)
                    } else {
                        groups
                            .as_ref()
                            .and_then(|g| g.bounds[row])
                            .or(bounds)
                            .or_else(|| p.run.indexes[id].bounds(s))
                            .unwrap_or((0., 1.))
                    };
                    let y_of = |v: f64| {
                        if min < max {
                            band.bottom()
                                - 9.
                                - ((v - min) / (max - min)) as f32 * (band.height() - 18.)
                        } else {
                            band.center().y
                        }
                    };
                    if legend_index == 0 {
                        painter.line_segment(
                            [pos2(rect.left(), top), pos2(plot.right(), top)],
                            Stroke::new(1_f32, GRID),
                        );
                        row_painter.line_segment(
                            [
                                pos2(plot.left(), band.center().y),
                                pos2(plot.right(), band.center().y),
                            ],
                            Stroke::new(0.6_f32, GRID),
                        );
                        if logic_width <= 1 {
                            row_painter.text(
                                band.left_top() + vec2(4., 2.),
                                Align2::LEFT_TOP,
                                fmt(max),
                                FontId::monospace(10.),
                                MUTED,
                            );
                            row_painter.text(
                                band.left_bottom() + vec2(4., -2.),
                                Align2::LEFT_BOTTOM,
                                fmt(min),
                                FontId::monospace(10.),
                                MUTED,
                            );
                        }
                    }
                    let text = if p.overlay {
                        top + 6. + legend_index as f32 * 22.
                    } else {
                        band.center().y - 11.
                    };
                    let legend = painter.with_clip_rect(
                        Rect::from_min_max(rect.min, pos2(plot.left() - 4., rect.bottom()))
                            .intersect(visible),
                    );
                    legend.text(
                        pos2(rect.left() + 8., text),
                        Align2::LEFT_TOP,
                        &s.name,
                        FontId::proportional(13.),
                        color,
                    );
                    if !p.overlay {
                        if let Some(x) = p.cursors[self.marker] {
                            legend.text(
                                pos2(rect.left() + 8., text + 19.),
                                Align2::LEFT_TOP,
                                sample(s, x, p.radix),
                                FontId::monospace(11.),
                                MUTED,
                            );
                        }
                    }
                    if let Values::Logic(v) = &s.y {
                        let start = s.x.partition_point(|&x| x < lo).saturating_sub(1);
                        let end = s.x.partition_point(|&x| x <= hi);
                        let dense = end.saturating_sub(start) > width * 2;
                        if logic_width > 1 || !dense {
                            let mut prev = None;
                            let mut cursor = start;
                            while cursor < end {
                                let mut j = cursor;
                                if dense {
                                    // Jump over changes sharing one display pixel, then draw the last held word.
                                    let x = to_px(s.x[j]).max(plot.left());
                                    let edge = to_x((x - plot.left()).floor() + plot.left() + 1.);
                                    let grouped = s.x[j + 1..end].partition_point(|t| *t < edge);
                                    if grouped > 0 {
                                        row_painter.line_segment(
                                            [
                                                pos2(x, band.center().y - 12.),
                                                pos2(x, band.center().y + 12.),
                                            ],
                                            Stroke::new(1.2_f32, color),
                                        );
                                        j += grouped;
                                    }
                                }
                                cursor = j + 1;
                                let a = to_px(s.x[j]).max(plot.left());
                                let b = to_px(s.x.get(j + 1).copied().unwrap_or(p.run.span[1]))
                                    .min(plot.right());
                                let bits = v.get(j).unwrap_or("x");
                                if b < a {
                                    continue;
                                }
                                if logic_width == 1 && (bits == "0" || bits == "1") {
                                    let y = y_of(if bits == "1" { 1. } else { 0. });
                                    if let Some(previous) = prev {
                                        row_painter.line_segment(
                                            [pos2(a, previous), pos2(a, y)],
                                            Stroke::new(1.3_f32, color),
                                        );
                                    }
                                    row_painter.line_segment(
                                        [pos2(a, y), pos2(b, y)],
                                        Stroke::new(1.3_f32, color),
                                    );
                                    prev = Some(y);
                                } else {
                                    prev = None;
                                    let mid = band.center().y;
                                    let up = mid - 12.;
                                    let down = mid + 12.;
                                    let dx = ((b - a) / 2.).clamp(0., 4.);
                                    let c = if bits.bytes().any(|b| b == b'x' || b == b'X') {
                                        Color32::from_rgb(245, 132, 135)
                                    } else if bits.bytes().any(|b| b == b'z' || b == b'Z') {
                                        Color32::from_rgb(125, 201, 246)
                                    } else {
                                        color
                                    };
                                    for y in [up, down] {
                                        row_painter.add(Shape::line(
                                            vec![
                                                pos2(a, mid),
                                                pos2(a + dx, y),
                                                pos2(b - dx, y),
                                                pos2(b, mid),
                                            ],
                                            Stroke::new(1.2_f32, c),
                                        ));
                                    }
                                    if b - a > 16. && (bits.len() as f32) < (b - a) * 1.5 {
                                        let label = p.radix.format(bits);
                                        if b - a > 12. + label.len() as f32 * 6.4 {
                                            row_painter.text(
                                                pos2((a + b) / 2., mid),
                                                Align2::CENTER_CENTER,
                                                label.as_ref(),
                                                FontId::monospace(11.),
                                                c,
                                            );
                                        }
                                    }
                                }
                            }
                            continue;
                        }
                    }
                    let cached = self.cache.entry(id).or_insert_with(|| Cache {
                        range: [0., 0.],
                        width: 0,
                        log_x: false,
                        points: Vec::new(),
                    });
                    if cached.range != p.range || cached.width != width || cached.log_x != p.log_x {
                        cached.points = if p.log_x {
                            p.run.indexes[id].visible_log(s, lo, hi, width)
                        } else {
                            p.run.indexes[id].visible(s, lo, hi, width)
                        };
                        cached.log_x = p.log_x;
                        cached.range = p.range;
                        cached.width = width;
                    }
                    let steps = matches!(&s.y, Values::Logic(_));
                    let mut strip: Vec<Pos2> = Vec::with_capacity(cached.points.len());
                    let draw_strip = |strip: &mut Vec<Pos2>| match strip.len() {
                        0 => {}
                        1 => {
                            row_painter.circle_filled(strip[0], 1.7, color);
                            strip.clear();
                        }
                        _ => {
                            row_painter.add(Shape::line(
                                std::mem::take(strip),
                                Stroke::new(1.35_f32, color),
                            ));
                        }
                    };
                    for point in &cached.points {
                        if !point.y.is_finite() {
                            draw_strip(&mut strip);
                            continue;
                        }
                        let at = pos2(to_px(point.x), y_of(point.y));
                        if steps {
                            if let Some(last) = strip.last() {
                                strip.push(pos2(at.x, last.y));
                            }
                        }
                        strip.push(at);
                    }
                    draw_strip(&mut strip);
                }
                for (i, &t) in p.cursors.iter().enumerate() {
                    if let Some(t) = t.filter(|t| *t >= lo && *t <= hi) {
                        let x = to_px(t);
                        let c = CURSORS[i];
                        painter.line_segment(
                            [pos2(x, plot.top()), pos2(x, plot.bottom())],
                            Stroke::new(1_f32, c),
                        );
                        painter.text(
                            pos2(x + 3., plot.top()),
                            Align2::LEFT_TOP,
                            ["A", "B"][i],
                            FontId::monospace(13.),
                            c,
                        );
                    }
                }
                if p.shown.is_empty() {
                    painter.text(
                        plot.center(),
                        Align2::CENTER_CENTER,
                        "双击左侧信号加入图窗",
                        FontId::proportional(15.),
                        LABEL,
                    );
                }
                let pos = response.interact_pointer_pos();
                let row = pos.and_then(active_row);
                if response
                    .dnd_hover_payload::<super::grouping::GroupDrag>()
                    .is_some()
                {
                    painter.rect_stroke(
                        plot,
                        0.,
                        Stroke::new(2_f32, CURSORS[1]),
                        egui::StrokeKind::Inside,
                    );
                    if let Some(data) = response.dnd_release_payload::<super::grouping::GroupDrag>()
                    {
                        self.group_drop = Some((data.0, data.1.clone()));
                    }
                }
                let run_id = std::sync::Arc::as_ptr(&p.run) as usize;
                if response
                    .dnd_hover_payload::<(usize, Vec<usize>)>()
                    .is_some_and(|v| v.0 == run_id)
                {
                    if let Some(at) = ui.ctx().pointer_hover_pos() {
                        let slot = if p.overlay {
                            p.shown.len()
                        } else {
                            (((at.y - plot.top()) / row_h).round().max(0.) as usize)
                                .min(p.shown.len())
                        };
                        let y = if p.overlay {
                            plot.top()
                        } else {
                            plot.top() + slot as f32 * row_h
                        };
                        painter.line_segment(
                            [pos2(rect.left(), y), pos2(plot.right(), y)],
                            Stroke::new(2_f32, CURSORS[1]),
                        );
                        if let Some(data) = response.dnd_release_payload::<(usize, Vec<usize>)>() {
                            p.place_traces(&data.1, slot);
                            p.highlight = data.1.first().copied();
                        }
                    }
                }
                let nearby = pos
                    .zip(self.last_click)
                    .is_some_and(|(p, q)| p.distance(q) < 7.);
                if response.clicked() {
                    self.last_click = pos;
                }
                if response.double_clicked() && nearby && pos.is_some_and(|p| plot.contains(p)) {
                    p.fit();
                } else if response.clicked() {
                    if let Some(at) = pos {
                        if plot.contains(at) {
                            self.place(p, self.marker, to_x(at.x), row);
                        } else if at.x < plot.left() {
                            p.highlight = row;
                        }
                    }
                }
                if response.drag_started() {
                    if let Some(origin) = ui
                        .input(|i| i.pointer.press_origin())
                        .filter(|p| plot.contains(*p))
                    {
                        self.drag = if ui.input(|i| i.modifiers.shift || i.key_down(egui::Key::H)) {
                            Some(Drag::Box(to_x(origin.x)))
                        } else if let Some(i) = p
                            .cursors
                            .iter()
                            .enumerate()
                            .filter_map(|(i, t)| t.map(|v| (i, (to_px(v) - origin.x).abs())))
                            .filter(|(_, dist)| *dist < 7.)
                            .min_by(|(a, da), (b, db)| {
                                da.total_cmp(db)
                                    .then_with(|| (*b == self.marker).cmp(&(*a == self.marker)))
                            })
                            .map(|(i, _)| i)
                        {
                            self.marker = i;
                            Some(Drag::Marker(i))
                        } else {
                            p.remember();
                            Some(Drag::Pan(p.range))
                        };
                    }
                }
                if let Some(at) = pos {
                    match self.drag {
                        Some(Drag::Pan(r)) => {
                            if let Some(origin) = ui.input(|i| i.pointer.press_origin()) {
                                let delta = f64::from((origin.x - at.x) / plot.width());
                                let original = crate::session::Axis::new(r, p.log_x);
                                let moved = [original.at(delta), original.at(1. + delta)];
                                if moved[0] < moved[1]
                                    && (moved[1] - moved[0]).is_finite()
                                    && (!p.log_x || moved[0] > 0.)
                                {
                                    p.range = moved;
                                }
                            }
                        }
                        Some(Drag::Box(start)) => {
                            painter.rect_filled(
                                Rect::from_two_pos(
                                    pos2(to_px(start), plot.top()),
                                    pos2(at.x, plot.bottom()),
                                ),
                                0.,
                                Color32::from_rgba_premultiplied(30, 42, 56, 65),
                            );
                            let end = to_x(at.x);
                            if response.drag_stopped() && (at.x - to_px(start)).abs() > 3. {
                                p.set_range([start.min(end), start.max(end)]);
                            }
                        }
                        Some(Drag::Marker(i)) => self.place(p, i, to_x(at.x), row),
                        None => {}
                    }
                }
                if response.drag_stopped() {
                    self.drag = None
                }
                if response.secondary_clicked() {
                    self.context_row = row;
                }
                response.context_menu(|ui| {
                    if let Some(id) = self.context_row {
                        ui.label(&p.run.data.signals[id].name);
                        for (label, direction) in [("上移轨道", -1), ("下移轨道", 1)] {
                            if ui.button(label).clicked() {
                                p.move_trace(id, direction);
                                ui.close_menu();
                            }
                        }
                        if ui.button("仅显示此轨道").clicked() {
                            p.shown = vec![id];
                            p.highlight = Some(id);
                            ui.close_menu();
                        }
                        if ui.button("隐藏轨道").clicked() {
                            p.shown.retain(|&i| i != id);
                            ui.close_menu();
                        }
                        ui.separator();
                    }
                    if ui.button("适合窗口").clicked() {
                        p.fit();
                        ui.close_menu();
                    }
                    if ui.button("撤销缩放或平移").clicked() {
                        p.step_history(true);
                        ui.close_menu();
                    }
                    if ui.button("清除游标").clicked() {
                        p.cursors = [None, None];
                        ui.close_menu();
                    }
                });
            });
    }
}

#[cfg(test)]
mod tests {
    use super::super::model::demo;
    use super::*;
    use egui::{Event, Modifiers, PointerButton, RawInput};

    #[test]
    fn cursor_pan_shift_box_and_history() {
        let context = egui::Context::default();
        let mut chart = Chart::default();
        let mut page = Page::new(demo());
        let full = page.range;
        let size = vec2(900., 540.);
        let mut now = 0.;
        let mut frame =
            |chart: &mut Chart, page: &mut Page, events: Vec<Event>, modifiers: Modifiers| {
                now += 0.05;
                let _ = context.run(
                    RawInput {
                        screen_rect: Some(Rect::from_min_size(Pos2::ZERO, size)),
                        time: Some(now),
                        events,
                        modifiers,
                        ..Default::default()
                    },
                    |ctx| {
                        egui::CentralPanel::default()
                            .frame(egui::Frame::NONE)
                            .show(ctx, |ui| chart.show(ui, page));
                    },
                );
            };
        let none = Modifiers::NONE;
        let shift = Modifiers::SHIFT;
        let button = |pos, pressed, modifiers| Event::PointerButton {
            pos,
            pressed,
            button: PointerButton::Primary,
            modifiers,
        };
        let a = pos2(500., 80.);
        let b = pos2(650., 100.);
        frame(&mut chart, &mut page, vec![], none);
        frame(
            &mut chart,
            &mut page,
            vec![Event::PointerMoved(a), button(a, true, none)],
            none,
        );
        frame(&mut chart, &mut page, vec![button(a, false, none)], none);
        assert!(page.cursors[0].is_some_and(|x| x > full[0] && x < full[1]));
        chart.marker = 1;
        frame(
            &mut chart,
            &mut page,
            vec![Event::PointerMoved(b), button(b, true, none)],
            none,
        );
        frame(&mut chart, &mut page, vec![button(b, false, none)], none);
        assert!(page.cursors[1] > page.cursors[0]);
        let first = pos2(390., 280.);
        let last = pos2(705., 280.);
        frame(
            &mut chart,
            &mut page,
            vec![Event::PointerMoved(first), button(first, true, shift)],
            shift,
        );
        frame(
            &mut chart,
            &mut page,
            vec![Event::PointerMoved(last)],
            shift,
        );
        frame(
            &mut chart,
            &mut page,
            vec![button(last, false, shift)],
            shift,
        );
        assert!(
            page.range[0] > full[0] && page.range[1] < full[1],
            "box zoom: {:?}",
            page.range
        );
        let zoom = page.range;
        frame(
            &mut chart,
            &mut page,
            vec![Event::PointerMoved(first), button(first, true, none)],
            none,
        );
        frame(&mut chart, &mut page, vec![Event::PointerMoved(last)], none);
        frame(&mut chart, &mut page, vec![button(last, false, none)], none);
        assert_ne!(page.range, zoom);
        page.step_history(true);
        assert_eq!(page.range, zoom);
        page.step_history(true);
        assert_eq!(page.range, full);
        page.range = [1e-12, 1e-6];
        page.set_log(true);
        page.cursors = [None, None];
        chart.marker = 0;
        let middle = pos2(529.5, 100.);
        frame(
            &mut chart,
            &mut page,
            vec![Event::PointerMoved(middle), button(middle, true, none)],
            none,
        );
        frame(
            &mut chart,
            &mut page,
            vec![button(middle, false, none)],
            none,
        );
        let placed = page.cursors[0].expect("logarithmic cursor");
        assert!((placed / 1e-9 - 1.).abs() < 0.04, "log coordinate {placed}");
    }
}

#[cfg(test)]
#[test]
fn scrolling_releases_geometry_for_lanes_outside_the_viewport() {
    use crate::gui::model::Run;
    use crate::io::{Dataset, Signal};
    use std::sync::Arc;
    let xs: Arc<[f64]> = vec![0., 1., 2.].into();
    let run = Run::new(
        Dataset {
            name: "lanes".into(),
            unit: "s".into(),
            signals: (0..200)
                .map(|i| Signal {
                    name: format!("V{i}"),
                    x: xs.clone(),
                    y: Values::analog(vec![1., 2., 1.]),
                })
                .collect(),
        },
        None,
    );
    let mut page = Page::new(run);
    page.shown = (0..200).collect();
    let mut chart = Chart::default();
    let ctx = egui::Context::default();
    for i in 0..25 {
        let _ = ctx.run(
            egui::RawInput {
                screen_rect: Some(Rect::from_min_size(Pos2::ZERO, vec2(700., 420.))),
                ..Default::default()
            },
            |ctx| {
                egui::CentralPanel::default().show(ctx, |ui| {
                    let id = ui.make_persistent_id(egui::Id::new("signal_rows"));
                    let mut state = egui::scroll_area::State::load(ctx, id).unwrap_or_default();
                    state.offset.y = i as f32 * 520.;
                    state.store(ctx, id);
                    chart.show(ui, &mut page);
                });
            },
        );
        assert!(!chart.cache.is_empty() && chart.cache.len() <= 6);
    }
    assert!(!chart.cache.contains_key(&0));
}
