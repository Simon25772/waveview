use super::App;
use crate::analysis::eye::stateye;
use eframe::egui;

pub(super) struct Window {
    ports: Vec<String>,
    selected: String,
    ber: bool,
    threshold: String,
    texture: egui::TextureHandle,
    info: String,
    bounds: String,
}
impl App {
    fn stat_raster(
        &self,
        name: &str,
        ber: bool,
        threshold: f64,
    ) -> Result<stateye::Raster, String> {
        let run = &self.pages[self.active].run;
        stateye::raster(
            self.pages
                .iter()
                .filter(|p| p.run.source == run.source)
                .map(|p| p.run.data.as_ref()),
            name,
            ber,
            threshold,
            640,
            320,
        )
    }
    pub(super) fn open_stateye(&mut self, ctx: &egui::Context) {
        let run = &self.pages[self.active].run;
        let ports: Vec<_> = stateye::ports(&run.data)
            .into_iter()
            .map(str::to_owned)
            .collect();
        let Some(name) = ports.first() else {
            self.status = "请打开含 stateye-N 的概率密度扫描文件".into();
            return;
        };
        match self.stat_raster(name, false, 0.) {
            Ok(r) => self.stat_eye = Some(Window::new(ctx, &run.data.unit, ports, r)),
            Err(e) => self.status = e,
        }
    }
    pub(super) fn stateye_window(&mut self, ctx: &egui::Context) {
        let Some(mut w) = self.stat_eye.take() else {
            return;
        };
        let mut open = true;
        let mut update = false;
        egui::Window::new("统计眼概率图")
            .open(&mut open)
            .resizable(true)
            .show(ctx, |ui| {
                ui.horizontal(|ui| {
                    egui::ComboBox::from_id_salt("stat-eye-port")
                        .selected_text(&w.selected)
                        .show_ui(ui, |ui| {
                            for n in &w.ports {
                                update |=
                                    ui.selectable_value(&mut w.selected, n.clone(), n).changed();
                            }
                        });
                    update |= ui.selectable_value(&mut w.ber, false, "概率密度").changed();
                    update |= ui.selectable_value(&mut w.ber, true, "BER").changed();
                    ui.label("概率门限");
                    let field =
                        ui.add(egui::TextEdit::singleline(&mut w.threshold).desired_width(65.));
                    if ui.button("更新").clicked()
                        || field.lost_focus() && ui.input(|i| i.key_pressed(egui::Key::Enter))
                    {
                        update = true;
                    }
                });
                ui.image((w.texture.id(), egui::vec2(640., 320.)));
                ui.label(&w.bounds);
                ui.label(&w.info);
            });
        if update {
            match w
                .threshold
                .trim()
                .parse::<f64>()
                .map_err(|_| "概率门限应为数值".to_string())
                .and_then(|t| self.stat_raster(&w.selected, w.ber, t))
            {
                Ok(r) => w.apply(&self.pages[self.active].run.data.unit, r),
                Err(e) => w.info = e,
            }
        }
        if open {
            self.stat_eye = Some(w);
        }
    }
}
impl Window {
    fn image(r: &stateye::Raster) -> egui::ColorImage {
        egui::ColorImage::from_rgb([r.width as usize, r.height as usize], &r.rgb)
    }
    fn new(ctx: &egui::Context, unit: &str, ports: Vec<String>, r: stateye::Raster) -> Self {
        let mut w = Self {
            selected: ports[0].clone(),
            ports,
            ber: false,
            threshold: "0".into(),
            texture: ctx.load_texture(
                "statistical-eye",
                Self::image(&r),
                egui::TextureOptions::NEAREST,
            ),
            info: String::new(),
            bounds: String::new(),
        };
        w.labels(unit, &r);
        w
    }
    fn apply(&mut self, unit: &str, r: stateye::Raster) {
        self.texture
            .set(Self::image(&r), egui::TextureOptions::NEAREST);
        self.labels(unit, &r);
    }
    fn labels(&mut self, unit: &str, r: &stateye::Raster) {
        self.bounds = format!(
            "时间 {:.5e} 至 {:.5e} {}　　电压 {:.5} 至 {:.5} V",
            r.time[0], r.time[1], unit, r.volts[0], r.volts[1]
        );
        self.info = format!(
            "VIHL_AC = {:.6} V，t = {:.6e} {}，低电平 {:.6} V，高电平 {:.6} V",
            r.opening.high - r.opening.low,
            r.opening.time,
            unit,
            r.opening.low,
            r.opening.high
        );
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::gui::{process, Event, Job};
    use std::path::Path;

    #[test]
    fn desktop_stateye_density_ber_and_opening_on_real_scan() {
        let path =
            Path::new(env!("CARGO_MANIFEST_DIR")).join("../tests/fixtures/stateye-loaded.dat.gz");
        let Event::Added(pages, _) = process(Job::File(path, true)).unwrap() else {
            panic!()
        };
        let ctx = egui::Context::default();
        let mut app = App::new(&ctx, vec![]);
        app.pages = pages;
        app.active = 0;
        app.open_stateye(&ctx);
        assert!(app.stat_eye.as_ref().unwrap().info.contains("0.59199"));
        let a = app.stat_raster("stateye-2", false, 0.).unwrap();
        let b = app.stat_raster("stateye-2", true, 0.).unwrap();
        assert_eq!(a.width, 640);
        assert_eq!(a.rgb.len(), 640 * 320 * 3);
        assert_ne!(a.rgb, b.rgb);
        assert!(a.rgb.chunks_exact(3).any(|p| p == [13, 24, 35]));
        assert!(a.rgb.chunks_exact(3).any(|p| p != [13, 24, 35]));
        assert!(app.stat_raster("stateye-2", false, 1.).is_err());
    }
}
