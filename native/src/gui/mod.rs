mod browser;
mod chart;
mod dialogs;
mod file_menu;
mod grouping;
mod model;
mod pwl;
mod rf;
mod stateye;
mod views;

use self::{
    chart::Chart,
    model::{axis, demo, load_file, load_session, Page, Run},
};
use crate::{
    io::Values,
    measurements,
    session::{self, Comparison, Session, Tab},
    tools::{self, Transform},
};
use eframe::egui::{self, FontData, FontDefinitions, FontFamily, Key, RichText};
use std::{
    path::PathBuf,
    sync::{mpsc, Arc, Weak},
    time::Instant,
};

type ReloadRequest = (Weak<Run>, Tab);

enum Job {
    GroupPlot(grouping::PlotRequest),
    Transform(Weak<Run>, usize, Transform),
    File(PathBuf, bool),
    Session(PathBuf),
    CheckReload(Vec<ReloadRequest>),
    Reload(Vec<ReloadRequest>),
    Save(PathBuf, Session),
    Portable(PathBuf, Vec<(Arc<Run>, crate::io::LegacyView)>, usize),
    Export(PathBuf, Arc<Run>, Vec<usize>, String),
    Svg(PathBuf, Page),
    Measure(Weak<Run>, usize, [f64; 2], Option<f64>),
}
enum Event {
    GroupPlot(u64, Result<Page, String>),
    Added(Vec<Page>, String),
    Restored(
        usize,
        Vec<Page>,
        Option<Comparison>,
        crate::grouping::FileGroups,
        String,
    ),
    Refreshed(Vec<(Weak<Run>, Arc<Run>)>),
    ConfirmReload(Vec<ReloadRequest>, Vec<PathBuf>),
    Derived(Weak<Run>, Page),
    Discarded,
    Message(String),
    Measured(Measurement),
}
struct Measurement {
    run: Weak<Run>,
    index: usize,
    range: [f64; 2],
    threshold: String,
    report: measurements::Report,
}

fn process(job: Job) -> Result<Event, String> {
    match job {
        Job::GroupPlot(request) => request.build(),
        Job::File(path, preview) => {
            let t = Instant::now();
            let pages = load_file(&path)?
                .into_iter()
                .map(|run| {
                    let mut page = Page::new(run);
                    if !preview {
                        page.shown.clear();
                        page.highlight = None;
                    }
                    page
                })
                .collect();
            Ok(Event::Added(
                pages,
                format!("{} · {:.2} s", path.display(), t.elapsed().as_secs_f64()),
            ))
        }
        Job::Session(path) => {
            let (active, pages, comparison, groups) = load_session(&path)?;
            Ok(Event::Restored(
                active,
                pages,
                comparison,
                groups,
                if path
                    .extension()
                    .is_some_and(|s| s.eq_ignore_ascii_case("sx"))
                {
                    "SX 已导入；原版面板按页显示，注释和样式未恢复".into()
                } else {
                    "已打开会话".into()
                },
            ))
        }
        Job::CheckReload(requests) => {
            let mut checked = std::collections::HashMap::new();
            let mut regenerated = vec![];
            let requests = requests
                .into_iter()
                .filter(|(source, tab)| {
                    let (Some(run), Some(path)) = (source.upgrade(), tab.source.as_ref()) else {
                        return false;
                    };
                    let current = checked
                        .entry(path.clone())
                        .or_insert_with(|| crate::browser::FileStamp::read(path));
                    if let Some((old, new)) = run.source_stamp.as_ref().zip(current.as_ref()) {
                        // The RAW and VCD readers take all samples from this one file.
                        // Project and simulator container formats may depend on sidecar files.
                        if old == new
                            && path.extension().is_some_and(|s| {
                                s.eq_ignore_ascii_case("raw") || s.eq_ignore_ascii_case("vcd")
                            })
                        {
                            return false;
                        }
                        if old.regenerated(new) && !regenerated.contains(path) {
                            regenerated.push(path.clone());
                        }
                    }
                    true
                })
                .collect();
            if regenerated.is_empty() {
                process(Job::Reload(requests))
            } else {
                Ok(Event::ConfirmReload(requests, regenerated))
            }
        }
        Job::Reload(requests) => {
            let (old, tabs): (Vec<_>, Vec<_>) = requests
                .into_iter()
                .filter(|(run, _)| run.strong_count() > 0)
                .unzip();
            if tabs.is_empty() {
                return Ok(Event::Discarded);
            }
            let mut stamps = std::collections::HashMap::new();
            for path in tabs.iter().filter_map(|tab| tab.source.as_ref()) {
                stamps
                    .entry(path.clone())
                    .or_insert_with(|| crate::browser::FileStamp::read(path));
            }
            let data = crate::browser::reload(&tabs)?;
            let runs = old
                .into_iter()
                .zip(tabs)
                .zip(data)
                .map(|((old, tab), data)| {
                    let stamp = tab
                        .source
                        .as_ref()
                        .and_then(|p| stamps.get(p))
                        .cloned()
                        .flatten();
                    let grouped = tab.derivation.is_none()
                        && (tab.group_view.is_some() || !tab.group_lanes.is_empty());
                    (
                        old,
                        Run::shared(data, tab.source, tab.derivation, stamp, grouped),
                    )
                })
                .collect();
            Ok(Event::Refreshed(runs))
        }
        Job::Transform(origin, i, op) => {
            let Some(base) = origin.upgrade() else {
                return Ok(Event::Discarded);
            };
            let mut provenance =
                base.derivation
                    .clone()
                    .unwrap_or_else(|| crate::session::Derivation {
                        plot: base.data.name.clone(),
                        steps: vec![],
                    });
            let eye = matches!(op, Transform::Eye(_));
            let output = tools::transform(&base.data, i, op.clone())?;
            provenance.steps.push(crate::session::Step {
                signal: base.data.signals[i].name.clone(),
                op,
            });
            let mut page = Page::new(Run::shared(
                Arc::new(output),
                base.source.clone(),
                Some(provenance),
                base.source_stamp.clone(),
                false,
            ));
            if eye {
                page.shown = (0..page.run.data.signals.len()).collect();
                page.overlay = true;
            }
            Ok(Event::Derived(origin, page))
        }
        Job::Portable(path, pages, active) => {
            let runs = pages
                .iter()
                .map(|(run, view)| (run.data.as_ref(), view.clone()))
                .collect::<Vec<_>>();
            crate::io::write_portable_session(&path, &runs, active)?;
            Ok(Event::Message(format!("已保存 {}", path.display())))
        }
        Job::Save(path, s) => {
            s.write(&path)?;
            Ok(Event::Message(format!("已保存 {}", path.display())))
        }
        Job::Svg(path, page) => {
            if let Some(rf) = &page.rf {
                crate::export::svg_rf(&path, &page.run.data, rf, page.range, page.cursors)?;
            } else {
                crate::export::svg_view_lanes(
                    &path,
                    &page.run.data,
                    &page.shown,
                    page.range,
                    page.cursors,
                    page.overlay,
                    page.log_x,
                    page.radix,
                    &page.group_lanes,
                )?;
            }
            Ok(Event::Message(format!("已导出 {}", path.display())))
        }
        Job::Export(path, run, ids, kind) => {
            if kind == "mat" {
                session::atomic_write(&path, |out| crate::io::write_mat(out, &run.data, &ids))?;
            } else if matches!(kind.as_str(), "raw" | "vcd" | "pwl") {
                crate::io::write_traces(&path, &run.data, &ids, &kind)?;
            } else {
                session::export_csv(&path, &run.data, &ids)?;
            }
            Ok(Event::Message(format!("已导出 {}", path.display())))
        }
        Job::Measure(source, index, range, threshold) => {
            let Some(run) = source.upgrade() else {
                return Ok(Event::Discarded);
            };
            let report = measurements::measure(&run.data.signals[index], range, threshold)?;
            Ok(Event::Measured(Measurement {
                run: source,
                index,
                range,
                threshold: threshold.map(|x| x.to_string()).unwrap_or_default(),
                report,
            }))
        }
    }
}

fn system_fonts(ctx: &egui::Context) {
    let paths = [
        "/System/Library/Fonts/Hiragino Sans GB.ttc",
        "/System/Library/Fonts/STHeiti Light.ttc",
        "C:/Windows/Fonts/msyh.ttc",
        "C:/Windows/Fonts/simsun.ttc",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/google-noto/NotoSansSC-Regular.otf",
        "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
        "/usr/share/fonts/wqy-zenhei/wqy-zenhei.ttc",
    ];
    if let Some(data) = paths.iter().find_map(|p| std::fs::read(p).ok()) {
        let mut fonts = FontDefinitions::default();
        fonts
            .font_data
            .insert("CJK".into(), FontData::from_owned(data).into());
        for f in [FontFamily::Proportional, FontFamily::Monospace] {
            fonts.families.entry(f).or_default().push("CJK".into());
        }
        ctx.set_fonts(fonts);
    }
}

struct App {
    pages: Vec<Page>,
    active: usize,
    startup_demo: Weak<Run>,
    chart: Chart,
    peer_chart: Chart,
    browser_visible: bool,
    toolbar_visible: bool,
    comparison: Option<Comparison>,
    tx: mpsc::Sender<Job>,
    rx: mpsc::Receiver<Result<Event, String>>,
    pending: usize,
    search: String,
    highlighted: std::collections::BTreeSet<usize>,
    anchor: Option<usize>,
    export_dialog: Option<&'static str>,
    scope: Option<usize>,
    browser_tree: browser::BrowserTree,
    file_menu: file_menu::FileMenu,
    grouping: grouping::Grouping,
    filtered: Vec<usize>,
    refresh_filter: bool,
    status: String,
    table: bool,
    eye_editor: Option<String>,
    stat_eye: Option<stateye::Window>,
    rf_editor: Option<session::RfView>,
    pwl: Option<pwl::Window>,
    equation: Option<String>,
    range_editor: Option<[String; 2]>,
    measure: Option<Measurement>,
}

impl App {
    fn new(ctx: &egui::Context, paths: Vec<PathBuf>) -> Self {
        system_fonts(ctx);

        let (tx, jobs) = mpsc::channel();
        let (output, rx) = mpsc::channel();
        let repaint = ctx.clone();
        std::thread::spawn(move || {
            while let Ok(job) = jobs.recv() {
                let result = process(job);
                if output.send(result).is_err() {
                    break;
                }
                repaint.request_repaint();
            }
        });
        let example = demo();
        let mut app = Self {
            startup_demo: Arc::downgrade(&example),
            pages: vec![Page::new(example)],
            active: 0,
            chart: Chart::default(),
            peer_chart: Chart::default(),
            browser_visible: true,
            toolbar_visible: true,
            comparison: None,
            tx,
            rx,
            pending: 0,
            search: String::new(),
            highlighted: [0].into_iter().collect(),
            anchor: Some(0),
            export_dialog: None,
            scope: None,
            browser_tree: Default::default(),
            file_menu: Default::default(),
            grouping: Default::default(),
            filtered: vec![],
            refresh_filter: true,
            status: String::new(),
            table: false,
            eye_editor: None,
            stat_eye: None,
            rf_editor: None,
            pwl: None,
            equation: None,
            range_editor: None,
            measure: None,
        };
        for path in paths {
            app.open_with_preview(path, true);
        }
        app
    }
    fn send(&mut self, job: Job) {
        if self.tx.send(job).is_ok() {
            self.pending += 1;
        } else {
            self.status = "数据读取线程已停止".into();
        }
    }
    fn open(&mut self, path: PathBuf) {
        self.open_with_preview(path, false);
    }
    fn open_with_preview(&mut self, path: PathBuf, preview: bool) {
        if session::is_session(&path) {
            self.send(Job::Session(path));
        } else {
            self.send(Job::File(path, preview));
        }
    }
    fn file_dialog(&mut self) {
        if let Some(paths) = rfd::FileDialog::new()
            .set_title("打开波形或 Rust 会话")
            .pick_files()
        {
            for p in paths {
                self.open(p)
            }
        }
    }
    fn select_page(&mut self, n: usize) {
        if self.comparison.is_some_and(|c| c.tab == n) {
            self.comparison = Some(Comparison {
                tab: self.active,
                linked: self.comparison.unwrap().linked,
            });
            self.peer_chart.reset();
        }
        self.active = n;
        self.file_menu.inspected = None;
        self.highlighted = self.pages[n].highlight.into_iter().collect();
        self.anchor = self.pages[n].highlight;
        self.chart.reset();
        self.scope = None;
        self.search.clear();
        self.refresh_filter = true;
        self.range_editor = None;
        self.eye_editor = None;
        self.rf_editor = None;
        self.stat_eye = None;
        self.equation = None;
    }
    fn save(&mut self) {
        if let Some(path) = rfd::FileDialog::new()
            .add_filter("波形视图", &["wvr"])
            .set_file_name("workspace.wvr")
            .save_file()
        {
            let s = Session {
                version: 1,
                active: self.active,
                comparison: self.comparison,
                tabs: self.pages.iter().map(Page::describe).collect(),
                groups: self.grouping.groups.clone(),
            };
            self.send(Job::Save(path, s));
        }
    }
    fn save_export(&mut self, kind: &str, path: PathBuf) {
        if let Err(e) = session::check_destination(
            &path,
            self.pages.iter().filter_map(|p| p.run.source.as_deref()),
        ) {
            self.status = e;
            return;
        }
        if kind == "wvs" {
            let pages = self
                .pages
                .iter()
                .map(|p| {
                    (
                        p.run.clone(),
                        crate::io::LegacyView {
                            overlay: p.overlay,
                            group_lanes: p.group_lanes.clone(),
                            left: p.range[0],
                            right: p.range[1],
                            cursors: p.cursors,
                            selected: p.shown.clone(),
                            rf: p.rf.clone(),
                            log: p.log_x,
                            radix: Some(p.radix.label().into()),
                        },
                    )
                })
                .collect();
            self.send(Job::Portable(path, pages, self.active));
            return;
        }
        let page = &self.pages[self.active];
        let job = if matches!(kind, "svg" | "png" | "jpg" | "bmp" | "pdf" | "ps") {
            Job::Svg(path, page.clone())
        } else {
            Job::Export(
                path,
                page.run.clone(),
                if kind == "pwl" {
                    page.highlight.into_iter().collect()
                } else {
                    page.shown.clone()
                },
                kind.to_owned(),
            )
        };
        self.send(job);
    }
    fn choose_export(&mut self, kind: &str) {
        if kind != "wvs" && self.pages[self.active].shown.is_empty() {
            self.status = "请选择待导出的信号".into();
            return;
        }
        let name = match kind {
            "svg" => "waveform.svg",
            "png" => "waveform.png",
            "jpg" => "waveform.jpg",
            "bmp" => "waveform.bmp",
            "pdf" => "waveform.pdf",
            "ps" => "waveform.ps",
            "vcd" => "traces.vcd",
            "raw" => "traces.raw",
            "pwl" => "stimulus.pwl",
            "mat" => "samples.mat",
            "wvs" => "workspace.wvs",
            _ => "samples.csv",
        };
        if let Some(path) = rfd::FileDialog::new()
            .set_file_name(name)
            .add_filter(kind, &[kind])
            .save_file()
        {
            self.save_export(kind, path);
        }
    }
    fn reload(&mut self) {
        if let Some(path) = self.pages[self.active].run.source.clone() {
            self.reload_files(Some(&path));
        }
    }
    fn transform(&mut self, op: Transform) {
        let page = &self.pages[self.active];
        if let Some(i) = page.highlight {
            self.send(Job::Transform(Arc::downgrade(&page.run), i, op));
        }
    }
    fn measure(&mut self) {
        let p = &self.pages[self.active];
        if let Some(i) = p.highlight {
            let range = if let [Some(a), Some(b)] = p.cursors {
                [a.min(b), a.max(b)]
            } else {
                p.range
            };
            self.send(Job::Measure(Arc::downgrade(&p.run), i, range, None));
        }
    }
    fn has_run(&self, run: &Weak<Run>) -> bool {
        self.pages
            .iter()
            .any(|p| run.as_ptr() == Arc::as_ptr(&p.run))
    }
    fn release_closed_windows(&mut self) {
        if self.measure.as_ref().is_some_and(|m| !self.has_run(&m.run)) {
            self.measure = None;
        }
        if self
            .pwl
            .as_ref()
            .is_some_and(|w| !self.pages.iter().any(|p| Arc::ptr_eq(&w.base, &p.run)))
        {
            self.pwl = None;
        }
    }
    fn close_active(&mut self) {
        let closing = self.active;
        self.comparison = self.comparison.and_then(|mut c| {
            if c.tab == closing {
                return None;
            }
            if c.tab > closing {
                c.tab -= 1;
            }
            Some(c)
        });
        self.pages.remove(closing);
        if self.pages.is_empty() {
            let example = demo();
            self.startup_demo = Arc::downgrade(&example);
            self.pages.push(Page::new(example));
        }
        if self
            .comparison
            .is_some_and(|c| c.tab == closing.min(self.pages.len() - 1))
        {
            self.comparison = None;
        }
        self.select_page(self.active.min(self.pages.len() - 1));
        self.release_closed_windows();
        if self.comparison.is_none() {
            self.peer_chart.reset();
        }
    }
    fn completed(&mut self) {
        while let Ok(result) = self.rx.try_recv() {
            self.pending = self.pending.saturating_sub(1);
            match result {
                Ok(Event::GroupPlot(token, page)) => self.finish_group_plot(token, page),
                Ok(Event::Added(mut d, message)) => {
                    if !d.is_empty() {
                        let idx = self.pages.len();
                        self.pages.append(&mut d);
                        self.select_page(idx);
                    }
                    self.status = message;
                }
                Ok(Event::Derived(source, mut page)) => {
                    if let Some(base) = self
                        .pages
                        .iter()
                        .find(|p| Arc::as_ptr(&p.run) == source.as_ptr())
                    {
                        page.group_view = base.group_view.clone();
                        self.pages.push(page);
                        self.select_page(self.pages.len() - 1);
                        self.status.clear();
                    }
                }
                Ok(Event::Discarded) => {}
                Ok(Event::Restored(active, pages, comparison, groups, notice)) => {
                    self.measure = None;
                    self.pwl = None;
                    self.comparison = None;
                    self.file_menu = Default::default();
                    self.grouping.restore(groups);
                    self.pages = pages;
                    self.select_page(active);
                    self.comparison = comparison;
                    self.peer_chart.reset();
                    self.status = notice;
                }
                Ok(Event::ConfirmReload(requests, paths)) => {
                    self.file_menu.queue_update(requests, paths);
                }
                Ok(Event::Refreshed(runs)) => self.apply_file_updates(runs),
                Ok(Event::Message(message)) => self.status = message,
                Ok(Event::Measured(result)) => {
                    if self.has_run(&result.run) {
                        self.measure = Some(result)
                    }
                }
                Err(e) => self.status = e,
            }
        }
    }
    fn menu(&mut self, ctx: &egui::Context) {
        let keys = ctx.input(|i| {
            (
                i.modifiers.command && i.key_pressed(Key::O),
                i.modifiers.command && i.key_pressed(Key::S),
                i.modifiers.command && i.key_pressed(Key::R),
                i.modifiers.command && i.key_pressed(Key::Z),
                i.modifiers.shift,
                i.modifiers.command && i.key_pressed(Key::M),
            )
        });
        if keys.0 {
            self.file_dialog();
        }
        if keys.1 {
            self.export_dialog = Some("wvs");
        }
        if keys.2 {
            self.reload();
        }
        if !ctx.wants_keyboard_input()
            || self.chart.has_keyboard_focus(ctx)
            || self.peer_chart.has_keyboard_focus(ctx)
        {
            let (browser, toolbar) = ctx.input(|i| {
                let ctrl = i.modifiers.ctrl
                    && !i.modifiers.alt
                    && !i.modifiers.shift
                    && !i.modifiers.mac_cmd;
                (
                    ctrl && i.key_pressed(Key::H),
                    ctrl && i.key_pressed(Key::F1),
                )
            });
            if browser {
                self.browser_visible = !self.browser_visible;
            }
            if toolbar {
                self.toolbar_visible = !self.toolbar_visible;
            }
            if keys.5 {
                self.measure();
            }
            if keys.3 {
                self.pages[self.active].step_history(!keys.4);
            }
        }
        egui::TopBottomPanel::top("commands").show(ctx, |ui| {
            egui::menu::bar(ui, |ui| {
                ui.menu_button("文件", |ui| {
                    if ui.button("打开波形或会话…").clicked() {
                        ui.close_menu();
                        self.file_dialog();
                    }
                    if ui.button("在 Tcl 控制台打开源文件…").clicked() {
                        ui.close_menu();
                        if let Err(error) = crate::ace::open_console_window(
                            self.pages[self.active].run.source.as_deref(),
                        ) {
                            self.status = error;
                        }
                    }
                    if ui.button("保存自包含工作区…").clicked() {
                        ui.close_menu();
                        self.export_dialog = Some("wvs");
                    }
                    if ui.button("保存视图会话…").clicked() {
                        ui.close_menu();
                        self.save();
                    }
                    if ui
                        .add_enabled(
                            self.pages[self.active].run.source.is_some(),
                            egui::Button::new("重新载入源文件"),
                        )
                        .clicked()
                    {
                        ui.close_menu();
                        self.reload();
                    }
                    ui.menu_button("导出位图或打印文件", |ui| {
                        for (label, kind) in [
                            ("PNG…", "png"),
                            ("JPEG…", "jpg"),
                            ("BMP…", "bmp"),
                            ("PDF…", "pdf"),
                            ("PostScript…", "ps"),
                        ] {
                            if ui.button(label).clicked() {
                                ui.close_menu();
                                self.export_dialog = Some(kind);
                            }
                        }
                    });
                    ui.menu_button("导出仿真信号", |ui| {
                        for (label, kind) in [
                            ("VCD…", "vcd"),
                            ("SPICE RAW…", "raw"),
                            ("所选波形 PWL…", "pwl"),
                        ] {
                            if ui.button(label).clicked() {
                                ui.close_menu();
                                self.export_dialog = Some(kind);
                            }
                        }
                    });
                    if ui.button("PWL 激励编辑器…").clicked() {
                        ui.close_menu();
                        self.open_pwl();
                    }
                    if ui.button("导出波形图 SVG…").clicked() {
                        ui.close_menu();
                        self.export_dialog = Some("svg");
                    }
                    if ui.button("导出 MATLAB 数据…").clicked() {
                        ui.close_menu();
                        self.export_dialog = Some("mat");
                    }
                    if ui.button("导出所绘信号 CSV…").clicked() {
                        ui.close_menu();
                        self.export_dialog = Some("csv");
                    }
                    if ui.button("关闭当前数据集").clicked() {
                        ui.close_menu();
                        self.close_active();
                    }
                });
                ui.menu_button("波形", |ui| {
                    if ui.button("复制当前视图").clicked() {
                        self.pages.push(self.pages[self.active].clone());
                        self.select_page(self.pages.len() - 1);
                        ui.close_menu();
                    }
                    if ui
                        .button(if self.comparison.is_some() {
                            "关闭分屏对比"
                        } else {
                            "分屏对比…"
                        })
                        .clicked()
                    {
                        if self.comparison.is_some() {
                            self.comparison = None;
                        } else {
                            if self.pages.len() == 1 {
                                self.pages.push(self.pages[self.active].clone());
                            }
                            self.comparison = Some(Comparison {
                                tab: if self.active == 0 { 1 } else { self.active - 1 },
                                linked: true,
                            });
                            self.peer_chart.reset();
                        }
                        ui.close_menu();
                    }
                    if ui.button("数据表").clicked() {
                        self.table = true;
                        ui.close_menu();
                    }
                    let page = &mut self.pages[self.active];
                    ui.checkbox(&mut page.fit_rows, "按窗口调整轨道高度")
                        .on_hover_text("Ctrl+T");
                    let mut log = page.log_x;
                    if ui
                        .add_enabled(
                            page.range[0] > 0. || page.run.positive.is_some(),
                            egui::Checkbox::new(&mut log, "对数横轴"),
                        )
                        .changed()
                    {
                        page.set_log(log);
                    }
                    ui.menu_button("总线进制", |ui| {
                        for (label, radix) in [
                            ("二进制", session::Radix::Binary),
                            ("八进制", session::Radix::Octal),
                            ("十六进制", session::Radix::Hex),
                            ("无符号十进制", session::Radix::Unsigned),
                            ("有符号十进制", session::Radix::Signed),
                        ] {
                            if ui.selectable_value(&mut page.radix, radix, label).clicked() {
                                ui.close_menu();
                            }
                        }
                    });
                    if ui.button("设置横轴范围…").clicked() {
                        self.range_editor =
                            Some(self.pages[self.active].range.map(|x| x.to_string()));
                        ui.close_menu();
                    }
                    if ui
                        .button("撤销缩放或平移")
                        .on_hover_text("Ctrl+U")
                        .clicked()
                    {
                        self.pages[self.active].step_history(true);
                        ui.close_menu();
                    }
                    if ui.button("重做缩放或平移").on_hover_text("R").clicked() {
                        self.pages[self.active].step_history(false);
                        ui.close_menu();
                    }
                    for (forward, label, hint) in [
                        (false, "游标移到上一采样", "B"),
                        (true, "游标移到下一采样", "F 或 F9"),
                    ] {
                        if ui.button(label).on_hover_text(hint).clicked() {
                            self.pages[self.active].jump_cursor(self.chart.marker, forward);
                            ui.close_menu();
                        }
                    }
                });
                ui.menu_button("工具", |ui| {
                    if ui.button("区间测量…").clicked() {
                        ui.close_menu();
                        self.measure();
                    }
                    for (label, mode) in [
                        ("极坐标图…", session::RfMode::Polar),
                        ("Smith 图…", session::RfMode::Smith),
                    ] {
                        if ui.button(label).clicked() {
                            ui.close_menu();
                            self.configure_rf(mode);
                        }
                    }
                    if ui.button("表达式计算器…").clicked() {
                        self.equation = Some(String::new());
                        ui.close_menu();
                    }
                    for (label, op) in [
                        ("FFT 频谱", Transform::Fft),
                        ("直方图（64 箱）", Transform::Histogram(64)),
                        ("导数", Transform::Derivative),
                        ("积分", Transform::Integral),
                    ] {
                        if ui.button(label).clicked() {
                            ui.close_menu();
                            self.transform(op);
                        }
                    }
                    if ui.button("统计眼概率图…").clicked() {
                        self.open_stateye(ui.ctx());
                        ui.close_menu();
                    }
                    if ui.button("眼图…").clicked() {
                        let p = &self.pages[self.active];
                        self.eye_editor = Some(((p.range[1] - p.range[0]) / 16.).to_string());
                        ui.close_menu();
                    }
                });
                ui.menu_button("配置", |ui| {
                    ui.checkbox(&mut self.browser_visible, "显示信号浏览器")
                        .on_hover_text("Ctrl+H");
                    ui.checkbox(&mut self.toolbar_visible, "显示工具栏")
                        .on_hover_text("Ctrl+F1");
                });
            });
            if !self.toolbar_visible {
                return;
            }
            ui.separator();
            ui.horizontal_wrapped(|ui| {
                if ui.button("打开…").clicked() {
                    self.file_dialog();
                }
                let p = &mut self.pages[self.active];
                if ui.button("适合窗口").on_hover_text("X").clicked() {
                    p.fit();
                }

                if ui.button("放大").clicked() {
                    p.zoom(0.5, 0.5);
                }
                if ui.button("缩小").clicked() {
                    p.zoom(0.5, 2.);
                }
                ui.add_enabled(p.rf.is_none(), egui::Checkbox::new(&mut p.overlay, "叠加"));
                ui.separator();
                ui.label("游标");
                ui.selectable_value(&mut self.chart.marker, 0, "A");
                ui.selectable_value(&mut self.chart.marker, 1, "B");
                ui.checkbox(&mut self.chart.snap, "吸附");
                if ui.button("清除").clicked() {
                    p.cursors = [None, None];
                }
                ui.separator();
                if ui.button("数据表").clicked() {
                    self.table = true;
                }
                if ui.button("测量").clicked() {
                    self.measure();
                }
            });
        });
    }
}

impl App {
    fn show(&mut self, ctx: &egui::Context) {
        self.completed();
        for f in ctx.input(|i| i.raw.dropped_files.clone()) {
            if let Some(path) = f.path {
                self.open(path);
            }
        }
        if self.pages.is_empty() {
            self.empty_workspace(ctx);
            return;
        }
        self.menu(ctx);
        egui::TopBottomPanel::bottom("readout").show(ctx, |ui| {
            let p = &self.pages[self.active];
            ui.horizontal_wrapped(|ui| {
                for (i, x) in p.cursors.iter().enumerate() {
                    ui.label(format!(
                        "{}  {}",
                        ["A", "B"][i],
                        x.map_or_else(|| "—".into(), |x| axis(x, &p.run.data.unit))
                    ));
                }
                if let [Some(a), Some(b)] = p.cursors {
                    ui.strong(format!("ΔX  {}", axis(b - a, &p.run.data.unit)));
                }
                ui.separator();
                if self.pending > 0 {
                    ui.spinner();
                    ui.label(format!("处理中 ({})", self.pending));
                } else {
                    ui.label(
                        RichText::new(&self.status)
                            .small()
                            .color(ui.visuals().weak_text_color()),
                    );
                }
            });
        });
        if self.browser_visible {
            self.tree(ctx);
        }
        if self.pages.is_empty() {
            return;
        }
        egui::CentralPanel::default()
            .frame(egui::Frame::NONE)
            .show(ctx, |ui| {
                self.choose_sibling_view(ui);
                self.show_charts(ui);
                if let Some((run, ids)) = self
                    .chart
                    .group_drop
                    .take()
                    .or_else(|| self.peer_chart.group_drop.take())
                {
                    if let Some(index) = self
                        .pages
                        .iter()
                        .position(|p| Arc::as_ptr(&p.run) as usize == run)
                    {
                        self.plot_group_signals(index, &ids);
                    }
                }
            });
        self.file_dialogs(ctx);
        self.group_dialog(ctx);
        self.dialogs(ctx);
        self.stateye_window(ctx);
        self.rf_dialog(ctx);
        self.pwl_dialog(ctx);
    }
}

impl eframe::App for App {
    fn update(&mut self, ctx: &egui::Context, _: &mut eframe::Frame) {
        self.show(ctx);
        if let Some(kind) = self.export_dialog.take() {
            self.choose_export(kind);
        }
    }
}

pub fn run(paths: Vec<PathBuf>) -> Result<(), String> {
    let options = eframe::NativeOptions {
        viewport: egui::ViewportBuilder::default()
            .with_inner_size([1140., 720.])
            .with_min_inner_size([660., 390.]),
        ..Default::default()
    };
    eframe::run_native(
        "Waveform Studio · Rust",
        options,
        Box::new(move |cc| Ok(Box::new(App::new(&cc.egui_ctx, paths)))),
    )
    .map_err(|e| e.to_string())
}

#[cfg(test)]
mod tests;
