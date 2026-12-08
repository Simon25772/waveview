use super::{model::Run, App, Job};
use crate::{io, pwl::Editor, session, tools::Transform};
use eframe::egui::{self, pos2, vec2, Color32, Sense, Stroke};
use std::sync::Arc;

pub(super) struct Window {
    pub(super) base: Arc<Run>,
    preview: Option<Preview>,
    signal: usize,
    edit: Editor,
    fields: [String; 2],
    drag: Option<[f64; 2]>,
    message: String,
}
struct Preview {
    width: usize,
    bounds: [[f64; 2]; 2],
    points: Vec<[f64; 2]>,
}
impl Window {
    fn change(&mut self, replace: bool, point: Option<[f64; 2]>) -> Result<(), String> {
        self.edit.change(replace, point)?;
        self.preview = None;
        Ok(())
    }
    fn undo(&mut self) {
        self.edit.undo();
        self.preview = None;
    }
    fn preview(&mut self, width: usize) -> &Preview {
        if self
            .preview
            .as_ref()
            .is_none_or(|cache| cache.width != width)
        {
            self.preview = Some(Preview {
                width,
                bounds: self.edit.limits(),
                points: self.edit.preview(width),
            });
        }
        self.preview.as_ref().unwrap()
    }
    fn select(&mut self, i: usize) {
        self.edit.selected = Some(i);
        self.fields = self.edit.stimulus.points[i].map(|v| v.to_string());
    }
    fn entry(&mut self, replace: bool) {
        let p = self.fields.each_ref().map(|s| s.parse::<f64>());
        match p {
            [Ok(x), Ok(y)] => {
                if let Err(e) = self.change(replace, Some([x, y])) {
                    self.message = e;
                }
            }
            _ => self.message = "横轴和幅值必须为数值".into(),
        }
    }
    fn plot(&mut self, ui: &mut egui::Ui) {
        let (rect, response) =
            ui.allocate_exact_size(vec2(ui.available_width(), 185.), Sense::click_and_drag());
        let rect = rect.shrink(9.);
        let preview = self.preview(rect.width().max(1.) as usize);
        let [[lo, hi], [min, max]] = preview.bounds;
        let pixel = |[x, y]: [f64; 2]| {
            pos2(
                rect.left() + (rect.width() as f64 * ((x - lo) / (hi - lo))) as f32,
                rect.bottom() - (rect.height() as f64 * ((y - min) / (max - min))) as f32,
            )
        };
        let datum = |p: egui::Pos2| {
            [
                lo + (hi - lo) * ((p.x - rect.left()) / rect.width()) as f64,
                min + (max - min) * ((rect.bottom() - p.y) / rect.height()) as f64,
            ]
        };
        let paint = ui.painter_at(rect.expand(5.));
        paint.rect_filled(rect, 0., Color32::from_rgb(21, 32, 39));
        let line = preview
            .points
            .iter()
            .copied()
            .map(pixel)
            .collect::<Vec<_>>();
        if line.len() > 1 {
            paint.add(egui::Shape::line(
                line,
                Stroke::new(1.6_f32, Color32::LIGHT_GREEN),
            ));
        }
        if self.edit.stimulus.points.len() <= 150 {
            for &p in &self.edit.stimulus.points {
                paint.circle_filled(pixel(p), 2.5, Color32::LIGHT_GREEN);
            }
        }
        if let Some(p) = self.drag.or_else(|| {
            self.edit
                .selected
                .and_then(|i| self.edit.stimulus.points.get(i).copied())
        }) {
            paint.circle_stroke(pixel(p), 5., Stroke::new(2.0_f32, Color32::GOLD));
        }
        if let Some(p) = response.interact_pointer_pos() {
            if response.drag_started() || response.clicked() {
                let origin = if response.drag_started() {
                    p - response.drag_delta()
                } else {
                    p
                };
                if let Some((i, _)) =
                    self.edit
                        .stimulus
                        .points
                        .iter()
                        .enumerate()
                        .min_by(|(_, a), (_, b)| {
                            pixel(**a)
                                .distance_sq(origin)
                                .total_cmp(&pixel(**b).distance_sq(origin))
                        })
                {
                    self.select(i);
                }
            }
            if response.dragged() {
                self.drag = Some(datum(p));
            }
        }
        if response.drag_stopped() {
            if let Some(p) = self.drag.take() {
                let result = self.change(true, Some(p));
                if let Err(e) = result {
                    self.message = e;
                } else {
                    self.fields = p.map(|x| x.to_string());
                }
            }
        }
    }
}
impl App {
    pub(super) fn open_pwl(&mut self) {
        let p = &self.pages[self.active];
        let Some(i) = p.highlight else {
            self.status = "请选择一个模拟信号".into();
            return;
        };
        match Editor::new(&p.run.data.signals[i]) {
            Ok(edit) => {
                self.pwl = Some(Window {
                    base: p.run.clone(),
                    preview: None,
                    signal: i,
                    edit,
                    fields: ["0".into(), "0".into()],
                    drag: None,
                    message: String::new(),
                })
            }
            Err(e) => self.status = e,
        }
    }
    pub(super) fn pwl_dialog(&mut self, ctx: &egui::Context) {
        let Some(mut window) = self.pwl.take() else {
            return;
        };
        let mut open = true;
        let mut apply = false;
        let mut save = false;
        egui::Window::new("PWL 激励编辑器")
            .open(&mut open)
            .default_width(460.)
            .show(ctx, |ui| {
                ui.horizontal(|ui| {
                    ui.label("信号名称");
                    ui.text_edit_singleline(&mut window.edit.stimulus.name);
                });
                window.plot(ui);
                ui.horizontal(|ui| {
                    ui.label(format!("横轴 ({})", window.base.data.unit));
                    ui.add(egui::TextEdit::singleline(&mut window.fields[0]).desired_width(88.));
                    ui.label("幅值");
                    ui.add(egui::TextEdit::singleline(&mut window.fields[1]).desired_width(88.));
                });
                ui.horizontal(|ui| {
                    if ui.button("插入点").clicked() {
                        window.entry(false);
                    }
                    if ui.button("修改点").clicked() {
                        window.entry(true);
                    }
                    if ui.button("删除点").clicked() {
                        if let Err(e) = window.change(true, None) {
                            window.message = e;
                        }
                    }
                    if ui.button("撤销").clicked() {
                        window.undo();
                    }
                });
                egui::ScrollArea::vertical().max_height(135.).show_rows(
                    ui,
                    18.,
                    window.edit.stimulus.points.len(),
                    |ui, rows| {
                        for i in rows {
                            let [x, y] = window.edit.stimulus.points[i];
                            if ui
                                .selectable_label(
                                    window.edit.selected == Some(i),
                                    format!("{i:>5}    {x:.8e}    {y:.8e}"),
                                )
                                .clicked()
                            {
                                window.select(i);
                            }
                        }
                    },
                );
                ui.horizontal(|ui| {
                    apply = ui.button("添加编辑后的轨道").clicked();
                    save = ui.button("导出 PWL…").clicked();
                });
                if !window.message.is_empty() {
                    ui.label(&window.message);
                }
            });
        if apply {
            self.send(Job::Transform(
                Arc::downgrade(&window.base),
                window.signal,
                Transform::Pwl(window.edit.stimulus),
            ));
            return;
        } else if save {
            if let Some(path) = rfd::FileDialog::new()
                .set_file_name("stimulus.pwl")
                .add_filter("SPICE PWL", &["pwl"])
                .save_file()
            {
                let result = session::check_destination(
                    &path,
                    self.pages.iter().filter_map(|p| p.run.source.as_deref()),
                )
                .and_then(|()| window.edit.stimulus.dataset(&window.base.data.unit))
                .and_then(|d| io::write_traces(&path, &d, &[0], "pwl"));
                window.message =
                    result.map_or_else(|e| e, |()| format!("已保存 {}", path.display()));
            }
        }
        if open {
            self.pwl = Some(window);
        }
    }
}

#[cfg(test)]
#[test]
fn preview_is_reused_and_reflects_each_edit() {
    let ctx = egui::Context::default();
    let mut app = App::new(&ctx, vec![]);
    app.open_pwl();
    let w = app.pwl.as_mut().unwrap();
    let original = w.preview(70).points.clone();
    let ptr = w.preview(70).points.as_ptr();
    w.select(1);
    assert_eq!(w.preview(70).points.as_ptr(), ptr);
    w.change(false, Some([1e-8, 100.])).unwrap();
    assert_eq!(w.preview(70).bounds[1][1], 100.);
    assert!(w.preview(70).points.contains(&[1e-8, 100.]));
    w.undo();
    assert_eq!(w.preview(70).points, original);
    assert_eq!(w.preview(130).width, 130);
}
