use super::*;
use std::{
    collections::{HashMap, HashSet},
    path::Path,
};

#[derive(Default)]
pub(super) struct FileMenu {
    pub(super) inspected: Option<usize>,
    pub(super) titles: HashMap<PathBuf, String>,
    pub(super) show_titles: bool,
    dialog: Option<FileDialog>,
    updates: std::collections::VecDeque<FileDialog>,
}

enum FileDialog {
    Title(PathBuf, String),
    CloseOne(PathBuf),
    CloseSelection(Vec<(PathBuf, String, bool)>),
    CloseAll,
    Update(Vec<ReloadRequest>, Vec<PathBuf>),
    Report(&'static str, String),
}

#[derive(Clone, Copy)]
pub(super) enum Action {
    Update,
    UpdateAll,
    Close,
    CloseSelected,
    CloseAll,
    Source,
    Group,
    ShowTitle,
    EditTitle,
    CopyLabel,
    Directory,
    Properties,
}

impl FileMenu {
    pub(super) fn queue_update(&mut self, requests: Vec<ReloadRequest>, paths: Vec<PathBuf>) {
        self.updates.push_back(FileDialog::Update(requests, paths));
    }

    pub(super) fn label(&self, base: &str, run: &Run) -> String {
        match &run.source {
            Some(path) if self.show_titles => {
                format!("{base} <{}>", self.title(path, run))
            }
            _ => base.to_owned(),
        }
    }

    fn title<'a>(&'a self, path: &Path, run: &'a Run) -> &'a str {
        self.titles.get(path).map_or_else(
            || crate::browser::source_title(path, &run.data),
            String::as_str,
        )
    }

    pub(super) fn menu(&self, ui: &mut egui::Ui, multiple: bool) -> Option<Action> {
        use Action::*;
        let mut result = None;
        for (action, label) in [
            (Update, "Update WDF"),
            (UpdateAll, "Update All WDF"),
            (Close, "Close This File"),
            (CloseSelected, "Close Selected Files"),
            (CloseAll, "Close All"),
            (Source, "Set as Source of Plotted Signals"),
            (Group, "File Grouping"),
            (
                ShowTitle,
                if self.show_titles {
                    "Hide Title"
                } else {
                    "Show Title"
                },
            ),
            (EditTitle, "Edit Title"),
            (CopyLabel, "Copy Label"),
            (Directory, "Directory/File Table"),
            (Properties, "WDF Properties"),
        ] {
            if matches!(action, UpdateAll | CloseAll) && !multiple {
                continue;
            }
            if matches!(action, Group | ShowTitle | Directory) {
                ui.separator();
            }
            if ui
                .add(
                    egui::Button::new(label)
                        .selected(matches!(action, ShowTitle) && self.show_titles),
                )
                .clicked()
            {
                result = Some(action);
                ui.close_menu();
            }
        }
        result
    }
}

impl App {
    pub(super) fn file_action(
        &mut self,
        file: usize,
        action: Action,
        label: &str,
        ctx: &egui::Context,
    ) {
        use Action::*;
        let run = &self.pages[file].run;
        let Some(path) = run.source.clone() else {
            return;
        };
        match action {
            Update => self.reload_files(Some(&path)),
            UpdateAll => self.reload_files(None),
            Close => self.file_menu.dialog = Some(FileDialog::CloseOne(path)),
            CloseSelected => {
                let paths = &self.browser_tree.file_order;
                let labels = self
                    .browser_tree
                    .directories
                    .file_labels(paths.iter().map(|p| (Some(p.as_path()), "")));
                let choices = paths
                    .iter()
                    .zip(labels)
                    .filter_map(|(source, base)| {
                        let run = &self
                            .pages
                            .iter()
                            .find(|p| p.run.source.as_ref() == Some(source))?
                            .run;
                        Some((
                            source.clone(),
                            self.file_menu.label(&base, run),
                            source == &path,
                        ))
                    })
                    .collect();
                self.file_menu.dialog = Some(FileDialog::CloseSelection(choices));
            }
            CloseAll => self.file_menu.dialog = Some(FileDialog::CloseAll),
            Source => self.use_file_source(file),
            Group => self.open_group_dialog(),
            ShowTitle => self.file_menu.show_titles = !self.file_menu.show_titles,
            EditTitle => {
                let title = self.file_menu.title(&path, run).to_owned();
                self.file_menu.dialog = Some(FileDialog::Title(path, title));
            }
            CopyLabel => ctx.copy_text(label.to_owned()),
            Directory => {
                self.file_menu.dialog = Some(FileDialog::Report(
                    "Directory/File Table",
                    self.browser_tree
                        .directories
                        .directory_table(self.pages.iter().filter_map(|p| p.run.source.as_deref())),
                ))
            }
            Properties => {
                self.file_menu.dialog = Some(FileDialog::Report(
                    "WDF Properties",
                    crate::browser::properties(
                        &path,
                        &run.data,
                        self.file_menu.titles.get(&path).map(String::as_str),
                        run.source_stamp.as_ref(),
                    ),
                ))
            }
        }
    }

    pub(super) fn file_dialogs(&mut self, ctx: &egui::Context) {
        let mut open = true;
        while self.file_menu.dialog.is_none() {
            let Some(FileDialog::Update(requests, paths)) = self.file_menu.updates.pop_front()
            else {
                break;
            };
            let pending: Vec<_> = requests
                .into_iter()
                .filter(|(old, _)| self.has_run(old))
                .collect();
            if !pending.is_empty() {
                self.file_menu.dialog = Some(FileDialog::Update(pending, paths));
            }
        }
        match self.file_menu.dialog.as_mut() {
            None => return,
            Some(FileDialog::Report(name, body)) => {
                let mut dismiss = false;
                egui::Window::new(*name)
                    .open(&mut open)
                    .resizable(true)
                    .vscroll(true)
                    .show(ctx, |ui| {
                        ui.monospace(body.as_str());
                        dismiss = ui.button("OK").clicked();
                    });
                open &= !dismiss;
            }
            Some(dialog) => {
                let mut accept = false;
                let mut cancel = false;
                let modal = egui::Modal::new(egui::Id::new("file_action")).show(ctx, |ui| {
                    match &mut *dialog {
                        FileDialog::Title(_, title) => {
                            ui.heading("Edit Title");
                            ui.label("WDF Title");
                            let edit = ui.text_edit_singleline(title);
                            accept = edit.lost_focus() && ui.input(|i| i.key_pressed(Key::Enter));
                        }
                        FileDialog::Update(_, paths) => {
                            for path in paths {
                                ui.label(format!(
                                    "waveform file '{}' regenerated, reload new data ?",
                                    path.display()
                                ));
                            }
                        }
                        FileDialog::CloseOne(_) => {
                            ui.label("Close waveform file ?");
                        }
                        FileDialog::CloseAll => {
                            ui.label("Close all waveform files ?");
                        }
                        FileDialog::CloseSelection(choices) => {
                            ui.heading("Close Selected Files");
                            egui::ScrollArea::vertical()
                                .max_height(280.)
                                .show(ui, |ui| {
                                    for (_, label, selected) in choices {
                                        ui.checkbox(selected, label.as_str());
                                    }
                                });
                        }
                        FileDialog::Report(..) => unreachable!(),
                    }
                    ui.horizontal(|ui| {
                        accept |= ui.button("OK").clicked();
                        cancel = ui.button("Cancel").clicked();
                    });
                });
                if accept {
                    match self.file_menu.dialog.take().unwrap() {
                        FileDialog::Title(path, title) => {
                            self.file_menu.titles.insert(path, title);
                        }
                        FileDialog::CloseOne(path) => {
                            self.close_files(|p| p.run.source.as_ref() == Some(&path))
                        }
                        FileDialog::Update(requests, _) => self.send(Job::Reload(requests)),
                        FileDialog::CloseAll => self.close_files(|_| true),
                        FileDialog::CloseSelection(choices) => {
                            let selected: HashSet<_> = choices
                                .into_iter()
                                .filter(|(_, _, yes)| *yes)
                                .map(|(p, _, _)| p)
                                .collect();
                            if !selected.is_empty() {
                                self.close_files(|p| {
                                    p.run.source.as_ref().is_some_and(|s| selected.contains(s))
                                });
                            }
                        }
                        FileDialog::Report(..) => unreachable!(),
                    }
                }
                open &= !accept && !cancel && !modal.should_close();
            }
        }
        if !open {
            self.file_menu.dialog = None
        }
    }

    pub(super) fn reload_files(&mut self, path: Option<&Path>) {
        let mut unique = HashSet::new();
        let requests: Vec<_> = self
            .pages
            .iter()
            .filter(|p| {
                p.run
                    .source
                    .as_deref()
                    .is_some_and(|s| path.is_none_or(|wanted| wanted == s))
            })
            .filter(|p| unique.insert(Arc::as_ptr(&p.run)))
            .map(|p| (Arc::downgrade(&p.run), p.describe()))
            .collect();
        if !requests.is_empty() {
            self.send(Job::CheckReload(requests));
        }
    }

    pub(super) fn apply_file_updates(&mut self, results: Vec<(Weak<Run>, Arc<Run>)>) {
        let mut applied = false;
        let changed: HashSet<PathBuf> = results
            .iter()
            .filter_map(|(_, run)| run.source.clone())
            .collect();
        let mut missing = std::collections::BTreeSet::new();
        for (old, run) in results {
            let lookup = crate::browser::SignalLookup::new(&run.data);
            for (i, page) in self.pages.iter_mut().enumerate() {
                if old.as_ptr() != Arc::as_ptr(&page.run) {
                    continue;
                }
                let mapped = lookup.map(&page.run.data, &page.shown);
                if mapped.iter().any(Option::is_none) {
                    missing.extend(run.source.iter().cloned());
                }
                if page
                    .rf
                    .as_ref()
                    .is_some_and(|rf| rf.resolve(&run.data).is_err())
                {
                    page.rf = None;
                }
                let highlight = page
                    .highlight
                    .and_then(|id| lookup.find(&page.run.data, id));
                page.shown = mapped.into_iter().flatten().collect();
                page.highlight = highlight;
                page.run = run.clone();
                if i == self.active {
                    self.scope = None;
                    self.anchor = highlight;
                    self.highlighted = highlight.into_iter().collect();
                    self.refresh_filter = true;
                    self.chart.reset();
                }
                if self.comparison.is_some_and(|c| c.tab == i) {
                    self.peer_chart.reset();
                }
                applied = true;
            }
        }
        self.release_closed_windows();
        self.refresh_group_sources(&changed, false);
        if !missing.is_empty() {
            self.status = missing
                .into_iter()
                .map(|p| format!("some signals no longer available in '{}'", p.display()))
                .collect::<Vec<_>>()
                .join("\n");
        } else if applied {
            self.status = "已重新载入".into();
        }
    }

    fn use_file_source(&mut self, file: usize) {
        let target = self.pages[file].run.clone();
        let lookup = crate::browser::SignalLookup::new(&target.data);
        let mut original: Vec<Arc<Run>> = vec![];
        let mut dropped = 0;
        for page in &mut self.pages {
            if page.shown.is_empty() || page.run.source.is_none() || Arc::ptr_eq(&target, &page.run)
            {
                continue;
            }
            let mapped = lookup.map(&page.run.data, &page.shown);
            dropped += mapped.iter().filter(|m| m.is_none()).count();
            page.highlight = page.highlight.and_then(|id| {
                page.shown
                    .iter()
                    .position(|&i| i == id)
                    .and_then(|pos| mapped[pos])
            });
            page.shown = mapped.into_iter().flatten().collect();
            if page.highlight.is_none() {
                page.highlight = page.shown.first().copied();
            }
            if page
                .rf
                .as_ref()
                .is_some_and(|rf| rf.resolve(&target.data).is_err())
            {
                page.rf = None;
            }
            if let Some(scale) = model::compatible(&page.run.data.unit, &target.data.unit) {
                page.range = page.range.map(|v| v * scale);
                page.cursors = page.cursors.map(|x| x.map(|v| v * scale));
            } else {
                page.range = target.span;
                page.cursors = [None, None];
                page.log_x = false;
            }
            page.undo.clear();
            page.redo.clear();
            if !original.iter().any(|r| Arc::ptr_eq(r, &page.run)) {
                original.push(page.run.clone());
            }
            page.run = target.clone();
        }
        // A browser root must remain selectable after all of its plotted traces move to a new source.
        for run in original {
            if !self.pages.iter().any(|p| Arc::ptr_eq(&run, &p.run)) {
                let mut root = Page::new(run);
                root.shown.clear();
                root.highlight = None;
                self.pages.push(root);
            }
        }
        self.chart.reset();
        self.peer_chart.reset();
        self.anchor = self.pages[self.active].highlight;
        self.highlighted = self.anchor.into_iter().collect();
        self.scope = None;
        self.refresh_filter = true;
        self.status = format!("已切换绘图信号的源文件，移除 {dropped} 条未匹配的曲线");
    }

    fn close_files(&mut self, close: impl Fn(&Page) -> bool) {
        let removed: HashSet<PathBuf> = self
            .pages
            .iter()
            .filter(|p| close(p))
            .filter_map(|p| p.run.source.clone())
            .collect();
        self.grouping
            .groups
            .ungroup(&removed.iter().cloned().collect::<Vec<_>>());
        let mut remap = Vec::with_capacity(self.pages.len());
        let mut next = 0;
        self.pages.retain(|p| {
            let no_sources = p.group_view.as_ref().is_some_and(|v| {
                v.members.iter().all(|m| removed.contains(&m.path))
                    || p.run.derivation.is_some()
                        && v.members.iter().any(|m| removed.contains(&m.path))
            });
            let keep = !close(p) && !no_sources;
            remap.push(keep.then_some(next));
            next += usize::from(keep);
            keep
        });
        if self
            .pages
            .iter()
            .all(|p| Arc::as_ptr(&p.run) == self.startup_demo.as_ptr())
        {
            self.pages.clear();
            remap.fill(None);
        }
        self.comparison = self.comparison.and_then(|mut c| {
            c.tab = remap[c.tab]?;
            Some(c)
        });
        self.browser_tree.file_order.retain(|path| {
            self.pages
                .iter()
                .any(|p| p.run.source.as_ref() == Some(path))
        });
        self.file_menu.inspected = None;
        self.file_menu.dialog = None;
        self.file_menu.titles.retain(|path, _| {
            self.pages
                .iter()
                .any(|p| p.run.source.as_ref() == Some(path))
        });
        if !self.pages.is_empty() {
            if let Some(active) = remap[self.active] {
                self.active = active;
                self.refresh_filter = true;
            } else {
                let next = remap[self.active..]
                    .iter()
                    .flatten()
                    .next()
                    .copied()
                    .unwrap_or(self.pages.len() - 1);
                if self.comparison.is_some_and(|c| c.tab == next) {
                    self.comparison = None
                }
                self.select_page(next);
            }
        } else {
            self.active = 0;
            self.scope = None;
            self.highlighted.clear();
            self.anchor = None;
            self.filtered.clear();
            self.refresh_filter = true;
            self.chart.reset();
            self.table = false;
            self.rf_editor = None;
            self.eye_editor = None;
            self.equation = None;
            self.range_editor = None;
            self.stat_eye = None;
        }
        if self.comparison.is_none() {
            self.peer_chart.reset();
        }
        self.refresh_group_sources(&removed, true);
        self.release_closed_windows();
        self.status.clear();
    }

    pub(super) fn empty_workspace(&mut self, ctx: &egui::Context) {
        if ctx.input(|i| i.modifiers.command && i.key_pressed(Key::O)) {
            self.file_dialog();
        }
        egui::TopBottomPanel::top("empty_menu").show(ctx, |ui| {
            egui::menu::bar(ui, |ui| {
                ui.menu_button("文件", |ui| {
                    if ui.button("打开波形或会话…").clicked() {
                        ui.close_menu();
                        self.file_dialog();
                    }
                });
            })
        });
        egui::SidePanel::left("browser")
            .default_width(242.)
            .show(ctx, |ui| {
                ui.strong("文件与层级");
                ui.separator();
                ui.strong("信号列表");
            });
        egui::CentralPanel::default().show(ctx, |ui| {
            if ui.button("打开…").clicked() {
                self.file_dialog();
            }
            if self.pending > 0 {
                ui.spinner();
            }
            ui.label(&self.status);
        });
    }
}
