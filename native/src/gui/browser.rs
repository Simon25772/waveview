use super::*;
use std::{
    collections::{HashMap, HashSet},
    sync::Weak,
};

#[derive(Default)]
pub(super) struct BrowserTree {
    runs: Vec<Weak<Run>>,
    labels: Vec<String>,
    pub(super) directories: crate::browser::DirectoryIndex,
    pub(super) file_order: Vec<PathBuf>,
    groups: Vec<Vec<usize>>,
    expanded: HashSet<(usize, usize)>,
    rows: Vec<(usize, usize, usize)>,
    active: Option<usize>,
    last_signal_click: Option<(usize, f64)>,
    dirty: bool,
}

impl BrowserTree {
    pub(super) fn label(&self, file: usize) -> Option<String> {
        self.labels.get(file).filter(|s| !s.is_empty()).cloned()
    }
    fn update(&mut self, pages: &[Page], active: usize) {
        if self.runs.len() != pages.len()
            || self
                .runs
                .iter()
                .zip(pages)
                .any(|(old, page)| old.as_ptr() != Arc::as_ptr(&page.run))
        {
            self.expanded.retain(|&(file, _)| {
                self.runs
                    .get(file)
                    .zip(pages.get(file))
                    .is_some_and(|(old, page)| old.as_ptr() == Arc::as_ptr(&page.run))
            });
            self.runs = pages.iter().map(|p| Arc::downgrade(&p.run)).collect();
            self.groups.clear();
            let mut group_ids = HashMap::new();
            let mut paths = HashSet::new();
            for (file, page) in pages.iter().enumerate() {
                let run = &page.run;
                if let Some(path) = &run.source {
                    paths.insert(path);
                    if !self.file_order.contains(path) {
                        self.file_order.push(path.clone());
                    }
                }
                let key = (
                    run.source.as_ref(),
                    run.data.name.as_str(),
                    run.source.is_none().then(|| Arc::as_ptr(run)),
                );
                let id = *group_ids.entry(key).or_insert_with(|| {
                    self.groups.push(vec![]);
                    self.groups.len() - 1
                });
                self.groups[id].push(file);
            }
            self.file_order.retain(|path| paths.contains(path));
            self.groups.sort_by_key(|g| {
                pages[g[0]]
                    .run
                    .source
                    .as_ref()
                    .and_then(|p| self.file_order.iter().position(|path| path == p))
                    .map_or(0, |i| i + 1)
            });
            let labels = self.directories.file_labels(self.groups.iter().map(|g| {
                let run = &pages[g[0]].run;
                (run.source.as_deref(), run.data.name.as_str())
            }));
            self.labels = vec![String::new(); pages.len()];
            for (group, label) in self.groups.iter().zip(labels) {
                for &file in group {
                    self.labels[file] = label.clone();
                }
            }
            self.active = None;
            self.dirty = true;
        }
        if self.active != Some(active) {
            self.active = Some(active);
            self.last_signal_click = None;
            self.expanded.insert((active, 0));
            self.dirty = true;
        }
        if self.dirty {
            self.rows.clear();
            for group in &self.groups {
                let file = if group.contains(&active) {
                    active
                } else {
                    group[0]
                };
                let tree = &pages[file].run.hierarchy;
                let mut stack = vec![(0, 0)];
                while let Some((scope, depth)) = stack.pop() {
                    self.rows.push((file, scope, depth));
                    if self.expanded.contains(&(file, scope)) {
                        stack.extend(
                            tree.scopes[scope]
                                .children
                                .iter()
                                .rev()
                                .map(|&id| (id, depth + 1)),
                        );
                    }
                }
            }
            self.dirty = false;
        }
    }
}

impl App {
    fn hierarchy_view(&mut self, ui: &mut egui::Ui) {
        let inspected = self.browsing_page();
        self.browser_tree.update(&self.pages, inspected);
        let mut chosen = None;
        let mut inspect = None;
        let mut action = None;
        ui.strong("文件与层级");
        egui::ScrollArea::vertical()
            .id_salt("file_hierarchy")
            .max_height((ui.available_height() * 0.34).clamp(62., 220.))
            .show_rows(ui, 21., self.browser_tree.rows.len(), |ui, rows| {
                for row in rows {
                    let (file, scope, depth) = self.browser_tree.rows[row];
                    let page = &self.pages[file];
                    let node = &page.run.hierarchy.scopes[scope];
                    ui.horizontal(|ui| {
                        ui.add_space((depth.min(12) * 12) as f32);
                        let key = (file, scope);
                        if node.children.is_empty() {
                            ui.add_space(16.);
                        } else {
                            let open = self.browser_tree.expanded.contains(&key);
                            if ui.small_button(if open { "▾" } else { "▸" }).clicked() {
                                if open {
                                    self.browser_tree.expanded.remove(&key);
                                } else {
                                    self.browser_tree.expanded.insert(key);
                                }
                                self.browser_tree.dirty = true;
                            }
                        }
                        let label = if scope == 0 {
                            let base = self
                                .file_menu
                                .label(&self.browser_tree.labels[file], &page.run);
                            page.run
                                .source
                                .as_deref()
                                .and_then(|p| self.grouping.groups.number(p))
                                .map_or_else(|| base.clone(), |n| format!("({n}) {base}"))
                        } else {
                            node.label.clone()
                        };
                        let selected_scope = if self.file_menu.inspected.is_some() {
                            0
                        } else {
                            self.scope.unwrap_or(0)
                        };
                        let response = ui.add(
                            egui::Button::new(&label)
                                .selected(file == inspected && scope == selected_scope)
                                .frame(false)
                                .sense(egui::Sense::click_and_drag()),
                        );
                        let is_file = page.run.source.is_some();
                        if is_file && response.secondary_clicked() {
                            if scope == 0 {
                                inspect = Some(file);
                            } else {
                                chosen = Some((file, scope));
                            }
                        } else if response.clicked() || response.drag_started() {
                            chosen = Some((file, scope));
                        }
                        if is_file {
                            response.context_menu(|ui| {
                                if let Some(command) = self
                                    .file_menu
                                    .menu(ui, self.browser_tree.file_order.len() > 1)
                                {
                                    action = Some((file, command, label.clone()));
                                }
                            });
                        }
                        if response.drag_started() {
                            let ids: Vec<usize> =
                                page.run.hierarchy.dragged_signals(scope).collect();
                            if page
                                .run
                                .source
                                .as_deref()
                                .is_some_and(|p| self.grouping.groups.number(p).is_some())
                            {
                                response.dnd_set_drag_payload(super::grouping::GroupDrag(
                                    Arc::as_ptr(&page.run) as usize,
                                    ids,
                                ));
                            } else {
                                response
                                    .dnd_set_drag_payload((Arc::as_ptr(&page.run) as usize, ids));
                            }
                        }
                    });
                }
            });
        if let Some(file) = inspect {
            self.file_menu.inspected = Some(file);
            self.refresh_filter = true;
        }
        if let Some((file, command, label)) = action {
            self.file_action(file, command, &label, ui.ctx());
            return;
        }
        if let Some((file, scope)) = chosen {
            let was_inspecting = self.file_menu.inspected.take().is_some();
            let prior = inspected;
            if file != self.active && !self.choose_group_member(file) {
                self.select_page(file);
            }
            if prior != file {
                self.browser_tree.last_signal_click = None;
                self.highlighted.clear();
                self.anchor = None;
            }
            self.refresh_filter |= was_inspecting || prior != file;
            let next = (scope != 0).then_some(scope);
            if next != self.scope {
                self.scope = next;
                self.browser_tree.last_signal_click = None;
                self.refresh_filter = true;
                self.highlighted.clear();
                self.anchor = None;
            }
        }
    }
    pub(super) fn choose_sibling_view(&mut self, ui: &mut egui::Ui) {
        self.browser_tree.update(&self.pages, self.browsing_page());
        let Some(group) = self
            .browser_tree
            .groups
            .iter()
            .find(|g| g.len() > 1 && g.contains(&self.active))
        else {
            return;
        };
        let mut selected = self.active;
        ui.horizontal_wrapped(|ui| {
            for (pos, &file) in group.iter().enumerate() {
                ui.selectable_value(&mut selected, file, format!("视图 {}", pos + 1));
            }
        });
        if selected != self.active {
            self.select_page(selected);
        }
    }
    pub(super) fn tree(&mut self, ctx: &egui::Context) {
        egui::SidePanel::left("browser")
            .default_width(242.)
            .min_width(165.)
            .resizable(true)
            .show(ctx, |ui| {
                self.hierarchy_view(ui);
                if self.pages.is_empty() {
                    return;
                }
                ui.separator();
                ui.strong("信号列表");
                let browser_page = self.browsing_page();
                let browser_scope = if self.file_menu.inspected.is_some() {
                    0
                } else {
                    self.scope.unwrap_or(0)
                };
                let grouped = self.pages[browser_page]
                    .run
                    .source
                    .as_deref()
                    .is_some_and(|p| self.grouping.groups.number(p).is_some());
                let mut group_add = vec![];
                let p = &mut self.pages[browser_page];
                self.refresh_filter |= ui
                    .add(
                        egui::TextEdit::singleline(&mut self.search)
                            .hint_text("搜索信号或通配符")
                            .desired_width(f32::INFINITY),
                    )
                    .changed();
                if self.refresh_filter {
                    let q = self.search.trim().to_lowercase();
                    let pattern = if q.contains(['*', '?', '[']) {
                        glob::Pattern::new(&q).ok()
                    } else {
                        None
                    };
                    self.filtered = p.run.hierarchy.scopes[browser_scope]
                        .signals
                        .iter()
                        .copied()
                        .filter(|&i| {
                            p.run.names[i].contains(&q)
                                || pattern
                                    .as_ref()
                                    .is_some_and(|patt| patt.matches(&p.run.names[i]))
                        })
                        .collect();
                    self.refresh_filter = false;
                }
                if ui.ui_contains_pointer()
                    && !ctx.wants_keyboard_input()
                    && ui.input(|i| i.modifiers.command && i.key_pressed(Key::A))
                {
                    self.highlighted = self.filtered.iter().copied().collect();
                    p.highlight = self.filtered.first().copied();
                }
                if self.file_menu.inspected.is_none()
                    && self.highlighted.len() > 1
                    && p.rf.is_none()
                {
                    ui.horizontal(|ui| {
                        if ui.button("绘制高亮").clicked() {
                            let extra = self
                                .highlighted
                                .iter()
                                .copied()
                                .filter(|id| !p.shown.contains(id))
                                .collect::<Vec<_>>();
                            if grouped {
                                group_add.extend(self.highlighted.iter().copied());
                            } else {
                                p.shown.extend(extra);
                            }
                        }
                        if ui.button("隐藏高亮").clicked() {
                            p.shown.retain(|id| !self.highlighted.contains(id));
                        }
                        ui.small(format!("{} 项", self.highlighted.len()));
                    });
                }
                ui.small(format!(
                    "{} 个信号 · 已绘制 {}",
                    self.filtered.len(),
                    p.shown.len()
                ));
                ui.separator();
                egui::ScrollArea::vertical()
                    .id_salt("signal_browser")
                    .show_rows(ui, 22., self.filtered.len(), |ui, rows| {
                        for r in rows {
                            let id = self.filtered[r];
                            let name = p.run.data.signals[id].name.clone();
                            ui.horizontal(|ui| {
                                let mut visible = p.shown.contains(&id);
                                if p.rf.is_some() {
                                    if ui
                                        .selectable_label(
                                            p.highlight == Some(id),
                                            crate::browser::leaf_name(&name).as_ref(),
                                        )
                                        .clicked()
                                    {
                                        p.highlight = Some(id);
                                        self.highlighted.clear();
                                        self.highlighted.insert(id);
                                    }
                                    return;
                                }
                                if ui.checkbox(&mut visible, "").changed() {
                                    if grouped && visible {
                                        group_add.push(id);
                                    } else {
                                        p.toggle(id);
                                    }
                                    p.highlight = Some(id);
                                    self.highlighted.clear();
                                    self.highlighted.insert(id);
                                    self.anchor = Some(id);
                                }
                                let response = ui.add(
                                    egui::Button::new(crate::browser::leaf_name(&name).as_ref())
                                        .selected(self.highlighted.contains(&id))
                                        .frame(false)
                                        .sense(egui::Sense::click_and_drag()),
                                );
                                let response = response.on_hover_text(&name);
                                if response.drag_started() {
                                    let ids = if self.highlighted.contains(&id) {
                                        self.highlighted.iter().copied().collect()
                                    } else {
                                        vec![id]
                                    };
                                    if grouped {
                                        response.dnd_set_drag_payload(super::grouping::GroupDrag(
                                            Arc::as_ptr(&p.run) as usize,
                                            ids,
                                        ));
                                    } else {
                                        response.dnd_set_drag_payload((
                                            Arc::as_ptr(&p.run) as usize,
                                            ids,
                                        ));
                                    }
                                }
                                if response.clicked() {
                                    let modifiers = ui.input(|input| input.modifiers);
                                    if modifiers.shift {
                                        let anchor = self
                                            .anchor
                                            .and_then(|n| {
                                                self.filtered.iter().position(|&i| i == n)
                                            })
                                            .unwrap_or(r);
                                        if !modifiers.command {
                                            self.highlighted.clear();
                                        }
                                        self.highlighted
                                            .extend(&self.filtered[anchor.min(r)..=anchor.max(r)]);
                                    } else if modifiers.command {
                                        if !self.highlighted.insert(id) {
                                            self.highlighted.remove(&id);
                                        }
                                        self.anchor = Some(id);
                                    } else {
                                        self.highlighted.clear();
                                        self.highlighted.insert(id);
                                        self.anchor = Some(id);
                                    }
                                    p.highlight = if self.highlighted.contains(&id) {
                                        Some(id)
                                    } else {
                                        self.highlighted.first().copied()
                                    };
                                }
                                if response.clicked_by(egui::PointerButton::Primary) {
                                    let now = ui.input(|i| i.time);
                                    let delay =
                                        ctx.options(|o| o.input_options.max_double_click_delay);
                                    let previous = self.browser_tree.last_signal_click.take();
                                    if previous
                                        .is_some_and(|(last, at)| last == id && now - at <= delay)
                                    {
                                        if grouped {
                                            group_add.push(id);
                                        } else if !p.shown.contains(&id) {
                                            p.shown.push(id);
                                        }
                                    } else {
                                        self.browser_tree.last_signal_click = Some((id, now));
                                    }
                                }
                                response.context_menu(|ui| {
                                    if ui.button("仅显示此信号").clicked() {
                                        p.shown = vec![id];
                                        p.highlight = Some(id);
                                        ui.close_menu();
                                    }
                                    if ui.button("添加 / 移除").clicked() {
                                        p.toggle(id);
                                        ui.close_menu();
                                    }
                                    if ui.button("复制名称").clicked() {
                                        ui.ctx().copy_text(name.clone());
                                        ui.close_menu();
                                    }
                                });
                            });
                        }
                    });
                if !group_add.is_empty() {
                    self.plot_group_signals(browser_page, &group_add);
                }
            });
    }
}
