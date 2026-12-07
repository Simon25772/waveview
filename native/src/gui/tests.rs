use super::*;
#[test]
fn exercise_real_bus_data_and_analysis_workers() {
    let fixtures = std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join("../tests/reference");
    let super::Event::Added(bus, _) = process(Job::File(fixtures.join("bus.vcd"))).unwrap() else {
        panic!()
    };
    let lane = bus[0]
        .run
        .data
        .signals
        .iter()
        .find(|s| s.name.contains("lane"))
        .unwrap();
    assert_eq!(
        model::sample(lane, lane.x[1], session::Radix::Binary),
        "x01"
    );
    assert_eq!(
        model::sample(lane, lane.x[3], session::Radix::Binary),
        "z00"
    );
    let super::Event::Added(derived, _) =
        process(Job::Transform(demo(), 0, Transform::Eye(8e-9))).unwrap()
    else {
        panic!()
    };
    assert!(derived[0].overlay);
    assert!(derived[0].shown.len() > 1);
    let super::Event::Added(equation, _) = process(Job::Transform(
        demo(),
        0,
        Transform::Equation("v(in)-v(out)".into()),
    ))
    .unwrap() else {
        panic!()
    };
    assert_eq!(equation[0].run.derivation.as_ref().unwrap().steps.len(), 1);
    let super::Event::Measured(r) = process(Job::Measure(demo(), 2, [0., 32e-9], None)).unwrap()
    else {
        panic!()
    };
    assert!(r
        .report
        .rows("s")
        .iter()
        .any(|(k, v, _)| *k == "频率" && v.is_some()));
}
#[test]
#[cfg(target_os = "macos")]
fn installed_font_renders_chinese_desktop_controls() {
    let ctx = egui::Context::default();
    system_fonts(&ctx);
    let _ = ctx.run(Default::default(), |ctx| {
        ctx.fonts(|fonts| {
            assert!(fonts.has_glyphs(
                &egui::FontId::proportional(13.),
                "文件视图分析选择信号范围波形表达式计算器"
            ));
        })
    });
}

use egui::{Event, Modifiers, PointerButton, Pos2, RawInput, Rect, Shape};
struct Driver {
    context: egui::Context,
    app: App,
    shapes: Vec<egui::epaint::ClippedShape>,
    time: f64,
}
impl Driver {
    fn frame(&mut self, events: Vec<Event>) {
        self.time += 0.08;
        let input = RawInput {
            time: Some(self.time),
            events,
            screen_rect: Some(Rect::from_min_size(Pos2::ZERO, egui::vec2(1140., 720.))),
            ..Default::default()
        };
        let out = self.context.run(input, |ctx| self.app.show(ctx));
        self.shapes = out.shapes;
    }
    fn click(&mut self, label: &str) {
        fn search(shape: &Shape, label: &str) -> Option<Pos2> {
            match shape {
                Shape::Text(t) if t.galley.text() == label => Some(t.pos + t.galley.size() * 0.5),
                Shape::Vec(list) => list.iter().rev().find_map(|s| search(s, label)),
                _ => None,
            }
        }
        let at = self
            .shapes
            .iter()
            .rev()
            .find_map(|s| search(&s.shape, label))
            .unwrap_or_else(|| panic!("visible label missing: {label}"));
        let button = |pressed| Event::PointerButton {
            pos: at,
            pressed,
            button: PointerButton::Primary,
            modifiers: Modifiers::NONE,
        };
        self.frame(vec![Event::PointerMoved(at)]);
        self.frame(vec![button(true)]);
        self.frame(vec![button(false)]);
        self.frame(vec![]);
        self.frame(vec![]);
    }
    fn settle(&mut self) {
        for _ in 0..250 {
            self.frame(vec![]);
            if self.app.pending == 0 {
                return;
            }
            std::thread::sleep(std::time::Duration::from_millis(3));
        }
        panic!("worker did not finish");
    }
}

/// Exercise menu hit testing, text entry and asynchronous results. The exporter receives the
/// chosen temporary path at the same boundary used by the platform's native save dialog.
#[test]
fn menu_calculator_split_and_export() {
    let context = egui::Context::default();
    let app = App::new(&context, vec![]);
    let mut ui = Driver {
        context,
        app,
        shapes: vec![],
        time: 0.,
    };
    ui.frame(vec![]);
    ui.frame(vec![]);
    ui.click("分析");
    ui.click("表达式计算器…");
    ui.click("插入选中信号");
    assert_eq!(ui.app.equation.as_deref(), Some("v(in)"));
    ui.frame(vec![Event::Text("-v(out)".into())]);
    ui.frame(vec![]);
    assert_eq!(ui.app.equation.as_deref(), Some("v(in)-v(out)"));
    ui.click("计算");
    ui.settle();
    assert_eq!(ui.app.pages.len(), 2, "{}", ui.app.status);
    ui.click("视图");
    ui.click("分屏对比…");
    let comparison = ui.app.comparison.unwrap();
    assert!(comparison.linked);
    assert_ne!(comparison.tab, ui.app.active);
    let current = ui.app.active;
    let active = &mut ui.app.pages[current];
    active.set_range([1e-9, 5e-9]);
    active.set_log(true);
    active.radix = session::Radix::Hex;
    active.cursors = [Some(2e-9), None];
    ui.frame(vec![]);
    assert_eq!(ui.app.pages[comparison.tab].cursors, [Some(2e-9), None]);
    let temp = tempfile::tempdir().unwrap();
    for (label, kind) in [
        ("导出波形图 SVG…", "svg"),
        ("导出所绘信号 CSV…", "csv"),
        ("导出 MATLAB 数据…", "mat"),
        ("保存自包含工作区…", "wvs"),
    ] {
        ui.click("文件");
        ui.click(label);
        assert_eq!(ui.app.export_dialog.take(), Some(kind));
        let path = temp.path().join(format!("bench.{kind}"));
        ui.app.save_export(kind, path.clone());
        ui.settle();
        assert!(path.metadata().unwrap().len() > 30);
        if kind == "wvs" {
            let (saved, _) = session::open(&path).unwrap();
            assert!(saved.tabs[saved.active].log_x);
            assert_eq!(saved.tabs[saved.active].radix, session::Radix::Hex);
        }
        if kind != "svg" {
            assert!(!crate::io::load(&path).unwrap()[0].signals.is_empty());
        }
    }
}

#[test]
fn rf_menu_source_points_and_workspace_roundtrip() {
    let fixtures = std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join("../tests/reference");
    let context = egui::Context::default();
    let app = App::new(&context, vec![fixtures.join("loop.raw")]);
    let mut ui = Driver {
        context,
        app,
        shapes: vec![],
        time: 0.,
    };
    ui.settle();
    ui.frame(vec![]);
    for (menu, mode) in [
        ("极坐标图…", session::RfMode::Polar),
        ("Smith 图…", session::RfMode::Smith),
    ] {
        ui.click("分析");
        ui.click(menu);
        ui.click("生成复平面视图");
        let p = &ui.app.pages[ui.app.active];
        let rf = p.rf.as_ref().unwrap();
        assert_eq!(rf.mode, mode);
        assert_eq!(rf.resolve(&p.run.data).unwrap().len(), 1);
        let point = ui
            .shapes
            .iter()
            .find_map(|s| match &s.shape {
                Shape::Circle(c) if c.radius == 2. => Some(c.center),
                _ => None,
            })
            .expect("sample markers painted");
        ui.frame(vec![Event::PointerMoved(point)]);
        for pressed in [true, false] {
            ui.frame(vec![Event::PointerButton {
                pos: point,
                button: PointerButton::Primary,
                pressed,
                modifiers: Modifiers::NONE,
            }]);
        }
        ui.frame(vec![]);
        assert!(ui.app.pages[ui.app.active].cursors[0].is_some());
        assert!(ui
            .shapes
            .iter()
            .any(|s| matches!(&s.shape,Shape::Text(t) if t.galley.text().contains("∠"))));
    }
    let temp = tempfile::tempdir().unwrap();
    for kind in ["svg", "wvs"] {
        let path = temp.path().join(format!("smith.{kind}"));
        ui.app.save_export(kind, path.clone());
        ui.settle();
        if kind == "svg" {
            assert!(std::fs::read_to_string(path).unwrap().contains("Smith"));
        } else {
            let (saved, _) = session::open(&path).unwrap();
            assert_eq!(
                saved.tabs[saved.active].rf.as_ref().unwrap().mode,
                session::RfMode::Smith
            );
        }
    }
    ui.app.open(fixtures.join("rf_layout.sx"));
    ui.settle();
    assert_eq!(ui.app.pages.len(), 3, "{}", ui.app.status);
    assert_eq!(ui.app.pages[0].describe().shown, ["v(out) · 幅值"]);
    assert_eq!(
        ui.app.pages[1].rf.as_ref().unwrap().mode,
        session::RfMode::Polar
    );
    let smith = ui.app.pages[2].rf.as_ref().unwrap();
    assert_eq!(smith.project(50., 0.), Some((0., 0.)));
    assert_eq!(smith.project(0., 0.), Some((-1., 0.)));
    assert_eq!(smith.impedance(0.5, 0.), Some((150., 0.)));
}
