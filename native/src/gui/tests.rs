use super::*;
#[test]
fn exercise_real_bus_data_and_analysis_workers() {
    let fixtures = std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join("../tests/reference");
    let super::Event::Added(bus, _) = process(Job::File(fixtures.join("bus.vcd"), true)).unwrap()
    else {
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
    let source = demo();
    let target = Arc::downgrade(&source);
    let super::Event::Derived(_, derived) =
        process(Job::Transform(target.clone(), 0, Transform::Eye(8e-9))).unwrap()
    else {
        panic!()
    };
    assert!(derived.overlay);
    assert!(derived.shown.len() > 1);
    let super::Event::Derived(_, equation) = process(Job::Transform(
        target.clone(),
        0,
        Transform::Equation("v(in)-v(out)".into()),
    ))
    .unwrap() else {
        panic!()
    };
    assert_eq!(equation.run.derivation.as_ref().unwrap().steps.len(), 1);
    let super::Event::Measured(r) = process(Job::Measure(target, 2, [0., 32e-9], None)).unwrap()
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
        self.frame_with_modifiers(events, Modifiers::NONE);
    }
    fn frame_with_modifiers(&mut self, events: Vec<Event>, modifiers: Modifiers) {
        self.time += 0.08;
        let input = RawInput {
            time: Some(self.time),
            events,
            modifiers,
            screen_rect: Some(Rect::from_min_size(Pos2::ZERO, egui::vec2(1140., 720.))),
            ..Default::default()
        };
        let out = self.context.run(input, |ctx| self.app.show(ctx));
        self.shapes = out.shapes;
    }
    fn label_position(&self, label: &str) -> Pos2 {
        fn search(shape: &Shape, label: &str) -> Option<Pos2> {
            match shape {
                Shape::Text(t) if t.galley.text() == label => Some(t.pos + t.galley.size() * 0.5),
                Shape::Vec(list) => list.iter().rev().find_map(|s| search(s, label)),
                _ => None,
            }
        }
        self.shapes
            .iter()
            .rev()
            .find_map(|s| search(&s.shape, label))
            .unwrap_or_else(|| panic!("visible label missing: {label}"))
    }
    fn click(&mut self, label: &str) {
        let at = self.label_position(label);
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
    ui.click("工具");
    ui.click("表达式计算器…");
    ui.click("插入选中信号");
    assert_eq!(ui.app.equation.as_deref(), Some("v(in)"));
    ui.frame(vec![Event::Text("-v(out)".into())]);
    ui.frame(vec![]);
    assert_eq!(ui.app.equation.as_deref(), Some("v(in)-v(out)"));
    ui.click("计算");
    ui.settle();
    assert_eq!(ui.app.pages.len(), 2, "{}", ui.app.status);
    ui.click("波形");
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
        ui.click("工具");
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

#[test]
fn closing_last_source_releases_data_and_discards_late_analysis() {
    let ctx = egui::Context::default();
    let mut app = App::new(&ctx, vec![]);
    let source = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../tests/reference/ramp.raw");
    let (output, input) = mpsc::channel();
    app.rx = input;
    for _ in 0..12 {
        let run = load_file(&source).unwrap().remove(0);
        let weak = Arc::downgrade(&run);
        app.pages = vec![Page::new(run)];
        app.select_page(0);
        app.pages.push(app.pages[0].clone());
        app.select_page(1);
        app.open_pwl();
        let measured = process(Job::Measure(weak.clone(), 0, app.pages[0].range, None)).unwrap();
        let derived = process(Job::Transform(
            weak.clone(),
            0,
            Transform::Equation("v(in)*2".into()),
        ))
        .unwrap();
        app.close_active();
        assert!(app.pwl.is_some());
        assert!(weak.upgrade().is_some());
        app.close_active();
        assert!(app.pwl.is_none());
        assert!(weak.upgrade().is_none(), "closed source is still resident");
        output.send(Ok(measured)).unwrap();
        output.send(Ok(derived)).unwrap();
        app.completed();
        assert_eq!(app.pages.len(), 1);
        assert!(app.pages[0].run.source.is_none());
        assert!(app.measure.is_none());
        assert!(matches!(
            process(Job::Transform(
                weak.clone(),
                0,
                Transform::Equation("0".into())
            ))
            .unwrap(),
            super::Event::Discarded
        ));
        assert!(matches!(
            process(Job::Measure(weak, 0, [0., 1.], None)).unwrap(),
            super::Event::Discarded
        ));
    }
}

#[test]
fn close_only_embedded_workspace_page_from_file_menu() {
    let context = egui::Context::default();
    let source = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../tests/reference/ramp.raw");
    let app = App::new(&context, vec![source]);
    let mut ui = Driver {
        context,
        app,
        shapes: vec![],
        time: 0.,
    };
    ui.settle();
    ui.app.select_page(0);
    ui.app.close_active();
    assert_eq!(ui.app.pages.len(), 1);
    assert!(ui.app.pages[0].run.source.is_some());
    let tmp = tempfile::tempdir().unwrap();
    let path = tmp.path().join("embedded.wvs");
    ui.app.save_export("wvs", path.clone());
    ui.settle();
    ui.app.open(path.clone());
    ui.settle();
    assert_eq!(ui.app.pages.len(), 1);
    let imported = &ui.app.pages[0].run;
    assert_eq!(
        imported.source.as_deref(),
        Some(path.canonicalize().unwrap().as_path())
    );
    let retained = Arc::downgrade(imported);
    ui.click("文件");
    ui.click("关闭当前数据集");
    assert!(retained.upgrade().is_none());
    assert_eq!(ui.app.pages.len(), 1);
    let in_memory = Arc::downgrade(&ui.app.pages[0].run);
    assert!(ui.app.pages[0].run.source.is_none());
    ui.click("文件");
    ui.click("关闭当前数据集");
    assert!(in_memory.upgrade().is_none());
}

#[test]
fn browser_open_select_scope_and_double_click_plots_only_that_signal() {
    let context = egui::Context::default();
    let app = App::new(&context, vec![]);
    let mut ui = Driver {
        context,
        app,
        shapes: vec![],
        time: 0.,
    };
    let path = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../tests/reference/bus.vcd");
    ui.app.open(path);
    ui.settle();
    let page = ui.app.active;
    assert!(ui.app.pages[page].shown.is_empty());
    ui.frame(vec![]);
    assert!(ui.app.filtered.is_empty());
    ui.click("top");
    assert!(ui.app.scope.is_some());
    assert_eq!(ui.app.filtered.len(), 3);
    let at = ui.label_position("a");
    let button = |pressed| Event::PointerButton {
        pos: at,
        pressed,
        button: PointerButton::Primary,
        modifiers: Modifiers::NONE,
    };
    ui.frame(vec![Event::PointerMoved(at)]);
    for _ in 0..2 {
        ui.frame(vec![button(true)]);
        ui.frame(vec![button(false)]);
    }
    let shown = &ui.app.pages[page].shown;
    assert_eq!(shown.len(), 1);
    assert_eq!(ui.app.pages[page].run.data.signals[shown[0]].name, "top.a");
}

#[test]
fn waveform_navigation_uses_b04_bindings_without_stealing_text_keys() {
    let context = egui::Context::default();
    let app = App::new(&context, vec![]);
    let mut ui = Driver {
        context,
        app,
        shapes: vec![],
        time: 0.,
    };
    ui.frame(vec![]);
    let point = egui::pos2(775., 300.);
    ui.frame(vec![Event::PointerMoved(point)]);
    let event = |key, pressed, modifiers| Event::Key {
        key,
        physical_key: None,
        pressed,
        repeat: false,
        modifiers,
    };
    let full = ui.app.pages[0].run.span;
    let press = |ui: &mut Driver, key, modifiers| {
        ui.frame(vec![event(key, true, modifiers)]);
        ui.frame(vec![event(key, false, modifiers)]);
    };
    let none = Modifiers::NONE;
    let ctrl = Modifiers::CTRL;
    ui.click("配置");
    ui.click("显示工具栏");
    assert!(!ui.app.toolbar_visible);
    ui.click("显示工具栏");
    assert!(ui.app.toolbar_visible);
    ui.click("配置");
    ui.frame(vec![Event::PointerMoved(point)]);
    ui.frame_with_modifiers(vec![event(Key::H, true, ctrl)], ctrl);
    assert!(!ui.app.browser_visible);
    ui.frame(vec![event(Key::H, false, none)]);
    ui.frame_with_modifiers(vec![event(Key::H, true, ctrl)], ctrl);
    assert!(ui.app.browser_visible);
    ui.frame(vec![event(Key::H, false, none)]);
    ui.frame_with_modifiers(vec![event(Key::F1, true, ctrl)], ctrl);
    assert!(!ui.app.toolbar_visible);
    ui.frame(vec![event(Key::F1, false, none)]);
    ui.frame_with_modifiers(vec![event(Key::F1, true, ctrl)], ctrl);
    ui.frame(vec![event(Key::F1, false, none)]);
    assert!(ui.app.toolbar_visible);
    ui.app.pages[0].zoom(0.5, 0.25);
    let zoomed = ui.app.pages[0].range;
    press(&mut ui, Key::U, ctrl);
    assert_eq!(ui.app.pages[0].range, full);
    press(&mut ui, Key::R, none);
    assert_eq!(ui.app.pages[0].range, zoomed);
    press(&mut ui, Key::T, ctrl);
    assert!(ui.app.pages[0].fit_rows);
    assert_eq!(ui.app.pages[0].range, zoomed);
    press(&mut ui, Key::ArrowRight, none);
    let span = zoomed[1] - zoomed[0];
    let moved = ui.app.pages[0].range;
    assert!((moved[0] - zoomed[0] - span / 2.).abs() < span * 1e-10);
    press(&mut ui, Key::ArrowLeft, none);
    assert!((ui.app.pages[0].range[0] - zoomed[0]).abs() < span * 1e-10);
    press(&mut ui, Key::X, none);
    assert_eq!(ui.app.pages[0].range, full);
    ui.app.chart.marker = 1;
    let times = ui.app.pages[0].run.data.signals[0].x.clone();
    press(&mut ui, Key::F, none);
    assert_eq!(ui.app.pages[0].cursors, [None, Some(times[1])]);
    let drag = |at, pressed| Event::PointerButton {
        pos: at,
        pressed,
        button: PointerButton::Primary,
        modifiers: none,
    };
    let left = egui::pos2(635., 375.);
    let right = egui::pos2(855., 380.);
    ui.frame(vec![
        event(Key::H, true, none),
        Event::PointerMoved(left),
        drag(left, true),
    ]);
    ui.frame(vec![Event::PointerMoved(right)]);
    ui.frame(vec![drag(right, false), event(Key::H, false, none)]);
    assert!(ui.app.pages[0].range[0] > full[0] && ui.app.pages[0].range[1] < full[1]);
    press(&mut ui, Key::F9, none);
    assert_eq!(ui.app.pages[0].cursors, [None, Some(times[2])]);
    press(&mut ui, Key::B, none);
    assert_eq!(ui.app.pages[0].cursors, [None, Some(times[1])]);
    ui.click("工具");
    ui.click("表达式计算器…");
    ui.click("插入选中信号");
    let before = ui.app.pages[0].cursors;
    ui.frame(vec![
        Event::PointerMoved(point),
        event(Key::F, true, none),
        Event::Text("f".into()),
    ]);
    assert!(ui.app.equation.as_deref().unwrap().ends_with('f'));
    assert_eq!(ui.app.pages[0].cursors, before);
}
