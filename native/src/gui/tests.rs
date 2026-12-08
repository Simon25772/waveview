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
        for command in out.platform_output.commands {
            if let egui::OutputCommand::CopyText(text) = command {
                self.context
                    .data_mut(|d| d.insert_temp(egui::Id::new("test_clipboard"), text));
            }
        }
        self.shapes = out.shapes;
    }
    fn label_position(&self, label: &str) -> Pos2 {
        self.label_positions(label)
            .into_iter()
            .next()
            .unwrap_or_else(|| panic!("visible label missing: {label}"))
    }
    fn label_positions(&self, label: &str) -> Vec<Pos2> {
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
            .filter_map(|s| search(&s.shape, label))
            .collect()
    }
    fn click(&mut self, label: &str) {
        self.click_with(label, PointerButton::Primary);
    }
    fn click_with(&mut self, label: &str, which: PointerButton) {
        let at = self.label_position(label);
        let button = |pressed| Event::PointerButton {
            pos: at,
            pressed,
            button: which,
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
                // The worker can open a modal on this frame. egui measures a new Area
                // before painting its text on the next frame.
                self.frame(vec![]);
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

#[test]
fn file_popup_targets_clicked_root_updates_titles_and_closes_chosen_files() {
    let fixtures = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../tests/reference");
    let context = egui::Context::default();
    let app = App::new(
        &context,
        vec![fixtures.join("ramp.raw"), fixtures.join("bus.vcd")],
    );
    let mut ui = Driver {
        context,
        app,
        shapes: vec![],
        time: 0.,
    };
    ui.settle();
    let active = ui.app.active;
    let old_vcd = ui.app.pages[active].run.clone();
    let raw_label = "D0:ramp.raw";
    let vcd_label = "D0:bus.vcd";
    ui.click_with(raw_label, PointerButton::Secondary);
    assert_eq!(ui.app.active, active);
    assert_eq!(ui.app.file_menu.inspected, Some(1));
    ui.click("Show Title");
    let title = format!("{raw_label} <Transient Analysis>");
    let vcd_title = format!("{vcd_label} <N/A>");
    ui.click_with(&title, PointerButton::Secondary);
    ui.click("Copy Label");
    assert_eq!(
        ui.context
            .data(|d| d.get_temp::<String>(egui::Id::new("test_clipboard")))
            .as_deref(),
        Some(title.as_str())
    );
    ui.click_with(&title, PointerButton::Secondary);
    ui.click("WDF Properties");
    ui.click("OK");
    ui.click_with(&title, PointerButton::Secondary);
    ui.click("Edit Title");
    ui.click("Transient Analysis");
    let keys = Modifiers {
        command: true,
        ..Default::default()
    };
    ui.frame_with_modifiers(
        vec![Event::Key {
            key: Key::A,
            physical_key: None,
            pressed: true,
            repeat: false,
            modifiers: keys,
        }],
        keys,
    );
    ui.frame(vec![Event::Text("corner".into())]);
    ui.click("OK");
    let edited = format!("{raw_label} <corner>");
    ui.click_with(&edited, PointerButton::Secondary);
    ui.click("Hide Title");
    ui.click_with(raw_label, PointerButton::Secondary);
    ui.click("Directory/File Table");
    ui.click("OK");
    let old_raw = ui.app.pages[1].run.clone();
    ui.click_with(raw_label, PointerButton::Secondary);
    ui.click("Update WDF");
    ui.settle();
    assert!(Arc::ptr_eq(&old_raw, &ui.app.pages[1].run));
    assert!(Arc::ptr_eq(&old_vcd, &ui.app.pages[active].run));
    ui.click_with(raw_label, PointerButton::Secondary);
    ui.click("Update All WDF");
    ui.settle();
    assert!(Arc::ptr_eq(&old_vcd, &ui.app.pages[active].run));
    ui.click_with(raw_label, PointerButton::Secondary);
    ui.click("Close This File");
    ui.label_position("Close waveform file ?");
    ui.click("Cancel");
    assert_eq!(ui.app.pages.len(), 3);
    ui.click_with(raw_label, PointerButton::Secondary);
    ui.click("Close All");
    ui.label_position("Close all waveform files ?");
    ui.click("Cancel");
    ui.click_with(raw_label, PointerButton::Secondary);
    ui.click("Close Selected Files");
    ui.click(raw_label);
    ui.click(vcd_label);
    ui.click("OK");
    assert_eq!(ui.app.pages.len(), 2);
    assert_eq!(
        ui.app.pages[1]
            .run
            .source
            .as_ref()
            .unwrap()
            .file_name()
            .unwrap(),
        "ramp.raw"
    );
    ui.click_with(raw_label, PointerButton::Secondary);
    ui.click("Close This File");
    ui.click("OK");
    assert!(ui.app.pages.is_empty());
    ui.frame(vec![]);
    ui.label_position("打开…");
    ui.app.open(fixtures.join("bus.vcd"));
    ui.settle();
    assert_eq!(ui.app.pages.len(), 1);
    ui.click_with(vcd_label, PointerButton::Secondary);
    assert!(ui.label_positions("Update All WDF").is_empty());
    assert!(ui.label_positions("Close All").is_empty());
    ui.click("Show Title");
    ui.label_position(&vcd_title);
}

#[test]
fn file_popup_rebinds_every_plot_drops_missing_names_and_keeps_original_source() {
    let temp = tempfile::tempdir().unwrap();
    let fixtures = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../tests/reference");
    let source_a = temp.path().join("run-a.raw");
    let source_b = temp.path().join("run-b.raw");
    let raw = std::fs::read_to_string(fixtures.join("ramp.raw")).unwrap();
    std::fs::write(&source_a, &raw).unwrap();
    std::fs::write(&source_b, raw.replace("v(out)", "v(aux)")).unwrap();
    let context = egui::Context::default();
    let app = App::new(&context, vec![source_a.clone()]);
    let mut ui = Driver {
        context,
        app,
        shapes: vec![],
        time: 0.,
    };
    ui.settle();
    ui.click("波形");
    ui.click("复制当前视图");
    ui.app.pages[2].cursors = [Some(2e-9), None];
    ui.app.open(source_b.clone());
    ui.settle();
    ui.app.select_page(1);
    ui.frame(vec![]);
    ui.click_with("D0:run-b.raw", PointerButton::Secondary);
    ui.click("Set as Source of Plotted Signals");
    assert_eq!(ui.label_positions("D0:run-b.raw").len(), 1);
    ui.click("视图 2");
    assert_eq!(ui.app.active, 2);
    let b = source_b.canonicalize().unwrap();
    for page in &ui.app.pages[1..=2] {
        assert_eq!(page.run.source.as_ref(), Some(&b));
        assert_eq!(page.describe().shown, ["v(in)"]);
    }
    assert_eq!(ui.app.pages[2].cursors, [Some(2e-9), None]);
    let a = source_a.canonicalize().unwrap();
    assert!(ui
        .app
        .pages
        .iter()
        .any(|page| page.run.source.as_ref() == Some(&a) && page.shown.is_empty()));
}

#[test]
fn closing_file_before_its_update_finishes_does_not_reopen_it() {
    let fixtures = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../tests/reference");
    let temp = tempfile::tempdir().unwrap();
    let path = temp.path().join("ramp.raw");
    let raw = std::fs::read_to_string(fixtures.join("ramp.raw")).unwrap();
    std::fs::write(&path, &raw).unwrap();
    let context = egui::Context::default();
    let app = App::new(&context, vec![path.clone(), fixtures.join("bus.vcd")]);
    let mut ui = Driver {
        context,
        app,
        shapes: vec![],
        time: 0.,
    };
    ui.settle();
    let keep = ui.app.pages[ui.app.active].run.clone();
    std::fs::write(path, format!("{raw}\n")).unwrap();
    let (job_tx, job_rx) = mpsc::channel();
    let (result_tx, result_rx) = mpsc::channel();
    ui.app.tx = job_tx;
    ui.app.rx = result_rx;
    ui.click_with("D0:ramp.raw", PointerButton::Secondary);
    ui.click("Update WDF");
    let result = process(job_rx.try_recv().unwrap()).unwrap();
    assert!(matches!(&result, super::Event::Refreshed(runs) if runs.len() == 1));
    ui.click_with("D0:ramp.raw", PointerButton::Secondary);
    ui.click("Close This File");
    ui.click("OK");
    result_tx.send(Ok(result)).unwrap();
    ui.settle();
    assert_eq!(ui.app.pages.len(), 2);
    assert!(Arc::ptr_eq(&keep, &ui.app.pages[ui.app.active].run));
    assert!(ui.label_positions("D0:ramp.raw").is_empty());
}

#[test]
fn regenerated_file_prompts_and_updates_remaining_curves() {
    let temp = tempfile::tempdir().unwrap();
    let path = temp.path().join("target.raw");
    let raw = std::fs::read_to_string(
        PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../tests/reference/ramp.raw"),
    )
    .unwrap();
    std::fs::write(&path, &raw).unwrap();
    let context = egui::Context::default();
    let app = App::new(&context, vec![path.clone()]);
    let mut ui = Driver {
        context,
        app,
        shapes: vec![],
        time: 0.,
    };
    ui.settle();
    let active = ui.app.active;
    let old = ui.app.pages[active].run.clone();
    let replacement = temp.path().join("new.raw");
    std::fs::write(&replacement, raw.replace("v(out)", "v(aux)")).unwrap();
    std::fs::rename(replacement, &path).unwrap();
    let root = "D0:target.raw";
    let confirm = format!(
        "waveform file '{}' regenerated, reload new data ?",
        path.canonicalize().unwrap().display()
    );
    ui.click_with(root, PointerButton::Secondary);
    ui.click("Update WDF");
    ui.settle();
    ui.label_position(&confirm);
    ui.click("Cancel");
    assert!(Arc::ptr_eq(&ui.app.pages[active].run, &old));
    ui.click_with(root, PointerButton::Secondary);
    ui.click("Update WDF");
    ui.settle();
    ui.click("OK");
    ui.settle();
    assert!(!Arc::ptr_eq(&ui.app.pages[active].run, &old));
    assert_eq!(ui.app.pages[active].describe().shown, ["v(in)"]);
    assert!(ui.app.status.contains("some signals no longer available"));
}

#[test]
fn file_group_dialog_compares_real_files_and_restores_grouped_curves() {
    let temp = tempfile::tempdir().unwrap();
    let fixture = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../tests/reference/ramp.raw");
    let a = temp.path().join("first.raw");
    let b = temp.path().join("second.raw");
    std::fs::copy(&fixture, &a).unwrap();
    let source = std::fs::read_to_string(&fixture).unwrap();
    std::fs::write(&b, source.replace(" 0.75", " 8.75")).unwrap();
    let ctx = egui::Context::default();
    let app = App::new(&ctx, vec![a.clone(), b.clone()]);
    let mut ui = Driver {
        context: ctx,
        app,
        shapes: vec![],
        time: 0.,
    };
    ui.settle();
    let a = a.canonicalize().unwrap();
    let b = b.canonicalize().unwrap();
    ui.click_with("D0:first.raw", PointerButton::Secondary);
    ui.click("File Grouping");
    ui.click("All");
    ui.click("Group");
    assert_eq!(
        ui.app.grouping.groups.members(&a),
        Some([a.clone(), b.clone()].as_slice())
    );
    assert!(ui.app.pages.iter().all(|page| page.group_view.is_none()));
    ui.click("Close");
    ui.click("(1) D0:first.raw");
    ui.click("toplevel");
    let at = ui
        .label_positions("v(out)")
        .into_iter()
        .min_by(|a, b| a.x.total_cmp(&b.x))
        .unwrap();
    ui.frame(vec![Event::PointerMoved(at)]);
    for _ in 0..2 {
        for pressed in [true, false] {
            ui.frame(vec![Event::PointerButton {
                pos: at,
                button: PointerButton::Primary,
                pressed,
                modifiers: Modifiers::NONE,
            }]);
        }
    }
    ui.settle();
    let active = ui.app.active;
    let p = &ui.app.pages[active];
    let view = p.group_view.as_ref().unwrap();
    assert_eq!(view.signals, ["v(out)"]);
    assert!(p.overlay);
    assert_eq!(p.group_lanes, [(0, 0), (0, 1)]);
    assert_eq!(p.shown, [0, 1]);
    for (s, expected) in p.run.data.signals.iter().zip([0.75, 8.75]) {
        let Values::Analog(values) = &s.y else {
            panic!()
        };
        assert_eq!(values.last(), Some(&expected));
    }
    let state = Session {
        version: 1,
        active,
        comparison: None,
        groups: ui.app.grouping.groups.clone(),
        tabs: ui.app.pages.iter().map(Page::describe).collect(),
    };
    let path = temp.path().join("compare.wvr");
    state.write(&path).unwrap();
    let (reopened, tabs, _, groups) = load_session(&path).unwrap();
    assert_eq!(groups.number(&b), Some(1));
    assert_eq!(tabs[reopened].group_view.as_ref(), Some(view));
    assert_eq!(tabs[reopened].shown, [0, 1]);
    let portable = temp.path().join("compare.wvs");
    ui.app.save_export("wvs", portable.clone());
    ui.settle();
    let (idx, embedded, _, _) = load_session(&portable).unwrap();
    assert!(embedded[idx].overlay);
    assert_eq!(embedded[idx].group_lanes, [(0, 0), (0, 1)]);
    let hierarchy = &embedded[idx].run.hierarchy;
    assert_eq!(
        hierarchy
            .scopes
            .iter()
            .map(|s| s.label.as_str())
            .collect::<Vec<_>>(),
        ["", "toplevel"]
    );
    assert_eq!(hierarchy.scopes[1].signals, [0, 1]);
    for s in &embedded[idx].run.data.signals {
        assert_eq!(hierarchy.leaf_name(&s.name), s.name);
    }

    let at = ui
        .label_positions("v(in)")
        .into_iter()
        .min_by(|a, b| a.x.total_cmp(&b.x))
        .unwrap();
    let drop_pos = Pos2::new(725., 325.);
    let button = |pos, pressed| Event::PointerButton {
        pos,
        button: PointerButton::Primary,
        pressed,
        modifiers: Modifiers::NONE,
    };
    ui.frame(vec![Event::PointerMoved(at), button(at, true)]);
    ui.frame(vec![Event::PointerMoved(at + egui::vec2(14., 0.))]);
    ui.frame(vec![Event::PointerMoved(drop_pos)]);
    ui.frame(vec![button(drop_pos, false)]);
    ui.settle();
    assert_eq!(
        ui.app.pages[active].group_view.as_ref().unwrap().signals,
        ["v(out)", "v(in)"]
    );
    assert_eq!(
        ui.app.pages[active].group_lanes,
        [(0, 0), (0, 1), (1, 0), (1, 1)]
    );

    ui.app.transform(Transform::Derivative);
    ui.settle();
    let derived = ui.app.active;
    assert!(ui.app.pages[derived].run.derivation.is_some());
    assert!(ui.app.pages[derived].group_view.is_some());
    let derived_session = temp.path().join("derived.wvr");
    Session {
        version: 1,
        active: derived,
        comparison: None,
        groups: ui.app.grouping.groups.clone(),
        tabs: ui.app.pages.iter().map(Page::describe).collect(),
    }
    .write(&derived_session)
    .unwrap();
    let (idx, reopened, _, _) = load_session(&derived_session).unwrap();
    assert_eq!(
        reopened[idx].run.data.signals[0].name,
        ui.app.pages[derived].run.data.signals[0].name
    );
    ui.app.select_page(active);
    ui.frame(vec![]);

    ui.click_with("(1) D0:first.raw", PointerButton::Secondary);
    ui.click("File Grouping");
    ui.click("All");
    ui.click("Ungrp");
    ui.click("Close");
    assert!(ui.app.grouping.groups.is_empty());
    assert_eq!(ui.app.pages[active].shown, [0, 1, 2, 3]);
}

#[test]
fn grouped_plot_updates_member_values_and_keeps_other_files_on_ungroup_and_close() {
    let temp = tempfile::tempdir().unwrap();
    let fixture = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../tests/reference/ramp.raw");
    let raw = std::fs::read_to_string(fixture).unwrap();
    let paths: Vec<_> = ["A.raw", "B.raw", "C.raw"]
        .map(|name| {
            let p = temp.path().join(name);
            std::fs::write(&p, &raw).unwrap();
            p.canonicalize().unwrap()
        })
        .into();
    let ctx = egui::Context::default();
    let app = App::new(&ctx, paths.clone());
    let mut ui = Driver {
        context: ctx,
        app,
        shapes: vec![],
        time: 0.,
    };
    ui.settle();
    ui.click_with("D0:A.raw", PointerButton::Secondary);
    ui.click("File Grouping");
    ui.click("Update plots when adding/removing files to/from a group");
    ui.click("All");
    ui.click("Group");
    ui.click("Close");
    ui.settle();
    let compare = ui.app.active;
    let plot = &ui.app.pages[compare];
    assert_eq!(plot.group_view.as_ref().unwrap().members.len(), 3);
    assert_eq!(
        plot.group_lanes,
        [(0, 0), (0, 1), (0, 2), (1, 0), (1, 1), (1, 2)]
    );
    let replacement = temp.path().join("replace");
    std::fs::write(&replacement, raw.replace(" 0.75", " 7.25")).unwrap();
    std::fs::rename(replacement, &paths[2]).unwrap();
    ui.click_with("(1) D0:C.raw", PointerButton::Secondary);
    ui.click("Update WDF");
    ui.settle();
    ui.click("OK");
    ui.settle();
    let plot = &ui.app.pages[compare];
    let Values::Analog(values) = &plot.run.data.signals[5].y else {
        panic!()
    };
    assert_eq!(values.last(), Some(&7.25));
    ui.click_with("(1) D0:A.raw", PointerButton::Secondary);
    ui.click("File Grouping");
    ui.click(&format!("(1) {}", paths[0].display()));
    ui.click("Ungrp");
    ui.click("Close");
    ui.settle();
    let plot = &ui.app.pages[compare];
    assert_eq!(
        plot.group_view
            .as_ref()
            .unwrap()
            .members
            .iter()
            .map(|m| m.path.clone())
            .collect::<Vec<_>>(),
        paths[1..]
    );
    assert_eq!(plot.shown.len(), 4);
    ui.click_with("(1) D0:B.raw", PointerButton::Secondary);
    ui.click("Close This File");
    ui.click("OK");
    ui.settle();
    assert!(ui.app.grouping.groups.number(&paths[1]).is_none());
    let view = ui
        .app
        .pages
        .iter()
        .find_map(|p| p.group_view.as_ref())
        .unwrap();
    assert_eq!(view.members.len(), 1);
    assert_eq!(view.members[0].path, paths[2]);
}
