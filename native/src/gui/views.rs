use super::*;

impl App {
    fn sync_view(&mut self, from: usize, to: usize) {
        let src = &self.pages[from];
        if let Some(scale) = model::compatible(&src.run.data.unit, &self.pages[to].run.data.unit) {
            let log = src.log_x;
            let range = src.range.map(|t| t * scale);
            let cursors = src.cursors.map(|t| t.map(|x| x * scale));
            if range[0] < range[1]
                && (range[1] - range[0]).is_finite()
                && cursors.iter().flatten().all(|t| t.is_finite())
            {
                self.pages[to].range = range;
                self.pages[to].log_x = log;
                self.pages[to].cursors = cursors;
            }
        }
    }
    pub(super) fn show_charts(&mut self, ui: &mut egui::Ui) {
        let Some(mut comparison) = self.comparison else {
            self.chart.show(ui, &mut self.pages[self.active]);
            return;
        };
        let size = ui.available_size();
        let height = ((size.y - 32.) * 0.5).max(60.);
        ui.allocate_ui_with_layout(
            egui::vec2(size.x, height),
            egui::Layout::top_down(egui::Align::Min),
            |ui| {
                self.chart.show(ui, &mut self.pages[self.active]);
            },
        );
        let previous = comparison.tab;
        egui::Frame::NONE
            .fill(ui.visuals().panel_fill)
            .inner_margin(egui::Margin::symmetric(5, 2))
            .show(ui, |ui| {
                ui.set_min_width(ui.available_width());
                ui.horizontal(|ui| {
                    ui.label("对照");
                    egui::ComboBox::from_id_salt("comparison_dataset")
                        .selected_text(format!(
                            "{} · {}",
                            comparison.tab + 1,
                            self.pages[comparison.tab].run.data.name
                        ))
                        .show_ui(ui, |ui| {
                            for (i, p) in self
                                .pages
                                .iter()
                                .enumerate()
                                .filter(|(i, _)| *i != self.active)
                            {
                                ui.selectable_value(
                                    &mut comparison.tab,
                                    i,
                                    format!("{} · {}", i + 1, p.run.data.name),
                                );
                            }
                        });
                    let compatible = model::compatible(
                        &self.pages[self.active].run.data.unit,
                        &self.pages[comparison.tab].run.data.unit,
                    )
                    .is_some();
                    ui.add_enabled(
                        compatible,
                        egui::Checkbox::new(&mut comparison.linked, "联动横轴和游标"),
                    );
                    if !compatible {
                        ui.small("横轴单位不同");
                    }
                    if ui.button("关闭分屏").clicked() {
                        self.comparison = None;
                    }
                });
            });
        if self.comparison.is_none() {
            return;
        }
        if previous != comparison.tab {
            self.peer_chart.reset();
        }
        self.comparison = Some(comparison);
        if comparison.linked {
            self.sync_view(self.active, comparison.tab);
        }
        self.peer_chart.marker = self.chart.marker;
        self.peer_chart.snap = self.chart.snap;
        let peer = &mut self.pages[comparison.tab];
        let before = (peer.range, peer.cursors);
        ui.push_id("comparison_plot", |ui| self.peer_chart.show(ui, peer));
        if comparison.linked && before != (peer.range, peer.cursors) {
            self.sync_view(comparison.tab, self.active);
            ui.ctx().request_repaint();
        }
    }
}
