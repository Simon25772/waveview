use super::*;

impl App {
    pub(super) fn dialogs(&mut self, ctx: &egui::Context) {
        if self.table {
            let p = &self.pages[self.active];
            let mut open = true;
            egui::Window::new("数据表")
                .open(&mut open)
                .default_size([410., 400.])
                .show(ctx, |ui| {
                    let Some(i) = p.highlight else {
                        ui.label("请选择信号");
                        return;
                    };
                    let s = &p.run.data.signals[i];
                    ui.heading(&s.name);
                    let first = s.x.partition_point(|&x| x < p.range[0]);
                    let end = s.x.partition_point(|&x| x <= p.range[1]);
                    ui.label(format!(
                        "横轴 [{}]   ·   {} 个可见样本",
                        p.run.data.unit,
                        end - first
                    ));
                    egui::ScrollArea::vertical()
                        .id_salt("samples_table")
                        .show_rows(ui, 20., end - first, |ui, range| {
                            for j in range.map(|r| r + first) {
                                let y = match &s.y {
                                    Values::Analog(v) => v[j].to_string(),
                                    Values::Logic(v) => {
                                        p.radix.format(v.get(j).unwrap_or("—")).into_owned()
                                    }
                                };
                                ui.horizontal(|ui| {
                                    ui.monospace(format!("{:>8}", j + 1));
                                    ui.monospace(format!("{:>18.9e}", s.x[j]));
                                    ui.monospace(y);
                                });
                            }
                        });
                });
            self.table = open;
        }
        if let Some((run, result)) = self
            .measure
            .as_mut()
            .and_then(|r| Some((r.run.upgrade()?, r)))
        {
            let mut open = true;
            let mut recalculate = None;
            egui::Window::new("波形分析 · 区间测量")
                .open(&mut open)
                .resizable(true)
                .vscroll(true)
                .show(ctx, |ui| {
                    let unit = &run.data.unit;
                    ui.strong(&run.data.signals[result.index].name);
                    ui.label(format!(
                        "{} 至 {}",
                        axis(result.report.range[0], unit),
                        axis(result.report.range[1], unit)
                    ));
                    ui.horizontal(|ui| {
                        ui.label("阈值");
                        ui.add(
                            egui::TextEdit::singleline(&mut result.threshold)
                                .hint_text("自动")
                                .desired_width(78.),
                        );
                        if ui.button("重新测量").clicked() {
                            let text = result.threshold.trim();
                            match text.parse::<f64>() {
                                Ok(x) if x.is_finite() => recalculate = Some(Some(x)),
                                _ if text.is_empty() => recalculate = Some(None),
                                _ => self.status = "请输入有限阈值，或留空使用自动阈值".into(),
                            }
                        }
                    });
                    egui::Grid::new("metrics").striped(true).show(ui, |ui| {
                        for (label, value, u) in result.report.rows(unit) {
                            ui.label(label);
                            ui.monospace(value.map_or_else(|| "—".into(), |v| axis(v, &u)));
                            ui.end_row();
                        }
                    });
                });
            let job = recalculate.map(|threshold| {
                Job::Measure(result.run.clone(), result.index, result.range, threshold)
            });
            if let Some(job) = job {
                self.send(job);
            }
            if !open {
                self.measure = None;
            }
        }
        if let Some(expr) = &mut self.equation {
            let mut open = true;
            let mut evaluate = false;
            egui::Window::new("表达式计算器")
                .open(&mut open)
                .default_width(450.)
                .show(ctx, |ui| {
                    let p = &self.pages[self.active];
                    ui.label("表达式");
                    let edit = ui.add(
                        egui::TextEdit::singleline(expr)
                            .hint_text("例如 v(in)-v(out)")
                            .desired_width(f32::INFINITY),
                    );
                    if edit.lost_focus() && ui.input(|i| i.key_pressed(Key::Enter)) {
                        evaluate = true;
                    }
                    if let Some(s) = p.highlight.map(|id| &p.run.data.signals[id]) {
                        ui.horizontal_wrapped(|ui| {
                            if ui.button("插入选中信号").clicked() {
                                expr.push_str(&s.name);
                                edit.request_focus();
                            }
                            if ui.button("复制名称").clicked() {
                                ui.ctx().copy_text(s.name.clone());
                            }
                            ui.monospace(&s.name);
                        });
                    }
                    if ui
                        .add_enabled(!expr.trim().is_empty(), egui::Button::new("计算"))
                        .clicked()
                    {
                        evaluate = true;
                    }
                });
            let expression = evaluate
                .then(|| expr.trim().to_owned())
                .filter(|s| !s.is_empty());
            if let Some(expr) = expression {
                self.transform(Transform::Equation(expr));
                open = false;
            }
            if !open {
                self.equation = None;
            }
        }
        if let Some(input) = &mut self.eye_editor {
            let mut open = true;
            let mut value = None;
            egui::Window::new("眼图").open(&mut open).show(ctx, |ui| {
                ui.label(format!(
                    "单位间隔 UI [{}]",
                    self.pages[self.active].run.data.unit
                ));
                ui.text_edit_singleline(input);
                if ui.button("生成眼图").clicked() {
                    if let Ok(t) = input.trim().parse::<f64>() {
                        if t.is_finite() && t > 0. {
                            value = Some(t);
                        }
                    }
                    if value.is_none() {
                        self.status = "单位间隔须大于零".into();
                    }
                }
            });
            if let Some(t) = value {
                self.transform(Transform::Eye(t));
                open = false;
            }
            if !open {
                self.eye_editor = None;
            }
        }
        if let Some(range) = &mut self.range_editor {
            let mut open = true;
            let mut submitted = false;
            egui::Window::new("横轴范围")
                .open(&mut open)
                .show(ctx, |ui| {
                    for (label, field) in ["起点", "终点"].into_iter().zip(range.iter_mut()) {
                        ui.horizontal(|ui| {
                            ui.label(label);
                            ui.text_edit_singleline(field);
                        });
                    }
                    submitted = ui.button("应用").clicked();
                });
            if submitted {
                match (
                    range[0].trim().parse::<f64>(),
                    range[1].trim().parse::<f64>(),
                ) {
                    (Ok(a), Ok(b)) if a < b && (b - a).is_finite() => {
                        self.pages[self.active].set_range([a, b]);
                        open = false;
                    }
                    _ => self.status = "请输入有限且递增的范围".into(),
                }
            }
            if !open {
                self.range_editor = None;
            }
        }
    }
}
