use super::*;
use crate::grouping::{FileGroups, GroupMember, GroupView};
use std::collections::HashSet;

pub(super) struct GroupDrag(pub usize, pub Vec<usize>);

pub(super) struct PlotRequest {
    id: u64,
    view: GroupView,
    runs: Vec<Weak<Run>>,
    ticket: Weak<()>,
}
impl PlotRequest {
    pub(super) fn build(self) -> Result<Event, String> {
        if self.ticket.strong_count() == 0 {
            return Ok(Event::Discarded);
        }
        let Some(runs) = self
            .runs
            .iter()
            .map(Weak::upgrade)
            .collect::<Option<Vec<_>>>()
        else {
            return Ok(Event::GroupPlot(self.id, Err("比较文件已关闭".into())));
        };
        let page = self
            .view
            .build(&runs.iter().map(|r| r.data.clone()).collect::<Vec<_>>())
            .map(|data| {
                let mut page = Page::new(Run::shared(Arc::new(data), None, None, None, true));
                page.shown = (0..page.run.data.signals.len()).collect();
                page.set_group_view(self.view);
                page.overlay = true;
                page
            });
        Ok(Event::GroupPlot(self.id, page))
    }
}

impl Page {
    /// Map each decoded curve back to its signal row and source file, including sparse groups.
    pub(super) fn set_group_view(&mut self, view: GroupView) {
        self.group_lanes = view.lanes(&self.run.data);
        self.group_view = Some(view);
    }
}

struct Pending {
    id: u64,
    origin: Weak<Run>,
    runs: Vec<Weak<Run>>,
    target: Option<Weak<Run>>,
    view: GroupView,
    activate: bool,
    active_run: Weak<Run>,
    preserve_shown: bool,
    _ticket: Arc<()>,
}

#[derive(Default)]
pub(super) struct Grouping {
    pub(super) groups: FileGroups,
    next_id: u64,
    pending: Vec<Pending>,
    source: Option<Weak<Run>>,
    dialog: Option<GroupDialog>,
    update_plots: bool,
}

struct GroupDialog {
    selected: HashSet<PathBuf>,
    anchor: Option<usize>,
    filter: Option<SweepFilter>,
    error: String,
}

#[derive(Default, Clone, Copy, PartialEq)]
enum Condition {
    #[default]
    Any,
    Exact,
    Range,
}

#[derive(Default, Clone)]
struct SweepCondition {
    mode: Condition,
    value: String,
    min: String,
    max: String,
}
impl SweepCondition {
    fn bounds(&self) -> Result<Option<(f64, f64)>, String> {
        let value = |v: &str| {
            crate::io::engineering(v.trim())
                .ok()
                .filter(|v| v.is_finite())
                .ok_or_else(|| format!("Invalid sweep value: {v}"))
        };
        Ok(match self.mode {
            Condition::Any => None,
            Condition::Exact => {
                let x = value(&self.value)?;
                Some((x, x))
            }
            Condition::Range => {
                let lo = value(&self.min)?;
                let hi = value(&self.max)?;
                if lo > hi {
                    return Err("Min. exceeds Max.".into());
                }
                Some((lo, hi))
            }
        })
    }
}

#[derive(Default)]
struct SweepFilter {
    current: String,
    draft: SweepCondition,
    rules: std::collections::BTreeMap<String, SweepCondition>,
    error: String,
}

impl SweepFilter {
    fn show(
        &mut self,
        ctx: &egui::Context,
        pages: &[Page],
        selected: &mut HashSet<PathBuf>,
    ) -> bool {
        let params: Vec<_> = pages
            .iter()
            .filter_map(|p| {
                p.run
                    .source
                    .as_ref()
                    .map(|path| (path, crate::io::sweep_parameters(&p.run.data.name)))
            })
            .collect();
        let names: std::collections::BTreeSet<_> = params
            .iter()
            .flat_map(|(_, v)| v.iter().map(|(name, _)| name.as_str()))
            .collect();
        let mut close = false;
        let modal = egui::Modal::new(egui::Id::new("group_sweep")).show(ctx, |ui| {
            ui.heading("Select Files");
            ui.set_min_width(290.);
            egui::ScrollArea::vertical()
                .max_height(140.)
                .show(ui, |ui| {
                    for name in &names {
                        if ui.selectable_label(self.current == *name, *name).clicked() {
                            self.current = (*name).to_string();
                            self.draft = self.rules.get(*name).cloned().unwrap_or_default();
                        }
                    }
                });
            if names.is_empty() {
                ui.label("No sweep parameters");
            }
            ui.label("Parameter Condition");
            ui.add_enabled_ui(!self.current.is_empty(), |ui| {
                ui.horizontal(|ui| {
                    for (mode, text) in [
                        (Condition::Any, "Any Value"),
                        (Condition::Exact, "By Value"),
                        (Condition::Range, "By Range"),
                    ] {
                        ui.radio_value(&mut self.draft.mode, mode, text);
                    }
                });
                match self.draft.mode {
                    Condition::Any => {}
                    Condition::Exact => {
                        ui.horizontal(|ui| {
                            ui.label("Value");
                            ui.text_edit_singleline(&mut self.draft.value);
                        });
                    }
                    Condition::Range => {
                        for (title, val) in
                            [("Min.", &mut self.draft.min), ("Max.", &mut self.draft.max)]
                        {
                            ui.horizontal(|ui| {
                                ui.label(title);
                                ui.text_edit_singleline(val);
                            });
                        }
                    }
                }
                if ui.button("Apply Parameter Range Settings").clicked() {
                    match self.draft.bounds() {
                        Ok(_) => {
                            self.rules.insert(self.current.clone(), self.draft.clone());
                            self.error.clear();
                        }
                        Err(e) => self.error = e,
                    }
                }
            });
            if !self.error.is_empty() {
                ui.label(&self.error);
            }
            ui.horizontal(|ui| {
                if ui.button("Select Files").clicked() {
                    selected.clear();
                    let bounds: Vec<_> = self
                        .rules
                        .iter()
                        .filter_map(|(name, c)| {
                            c.bounds().ok().flatten().map(|range| (name, range))
                        })
                        .collect();
                    for (path, fields) in &params {
                        if bounds.iter().all(|(name, (lo, hi))| {
                            fields.iter().any(|(k, v)| k == *name && lo <= v && v <= hi)
                        }) {
                            selected.insert((*path).clone());
                        }
                    }
                    close = true;
                }
                if ui.button("Clear").clicked() {
                    *self = Self::default();
                }
                if ui.button("Cancel").clicked() {
                    close = true;
                }
            });
        });
        close || modal.should_close()
    }
}

impl Grouping {
    pub(super) fn restore(&mut self, groups: FileGroups) {
        self.groups = groups;
        self.pending.clear();
        self.source = None;
        self.dialog = None;
    }
}

impl App {
    pub(super) fn browsing_page(&self) -> usize {
        if let Some(inspected) = self.file_menu.inspected {
            return inspected;
        }
        if self.pages[self.active].run.derivation.is_some() {
            return self.active;
        }
        let Some(view) = self.pages[self.active].group_view.as_ref() else {
            return self.active;
        };
        if let Some(index) = self.grouping.source.as_ref().and_then(|r| {
            self.pages.iter().position(|p| {
                r.as_ptr() == Arc::as_ptr(&p.run)
                    && view
                        .members
                        .iter()
                        .any(|m| p.run.source.as_ref() == Some(&m.path))
            })
        }) {
            return index;
        }
        view.members
            .iter()
            .find_map(|m| {
                self.pages.iter().position(|p| {
                    p.run.source.as_ref() == Some(&m.path) && p.run.data.name == m.plot
                })
            })
            .unwrap_or(self.active)
    }

    pub(super) fn choose_group_member(&mut self, index: usize) -> bool {
        let Some(view) = self.pages[self.active].group_view.as_ref() else {
            return false;
        };
        let run = &self.pages[index].run;
        if view
            .members
            .iter()
            .any(|m| run.source.as_ref() == Some(&m.path) && run.data.name == m.plot)
        {
            self.grouping.source = Some(Arc::downgrade(run));
            true
        } else {
            false
        }
    }

    pub(super) fn open_group_dialog(&mut self) {
        self.grouping.dialog = Some(GroupDialog {
            selected: HashSet::new(),
            anchor: None,
            filter: None,
            error: String::new(),
        });
    }

    pub(super) fn group_dialog(&mut self, ctx: &egui::Context) {
        let Some(mut dialog) = self.grouping.dialog.take() else {
            return;
        };
        let paths = &self.browser_tree.file_order;

        let mut command = None;
        let modal = egui::Modal::new(egui::Id::new("group_files")).show(ctx, |ui| {
            ui.heading("File Grouping");
            ui.set_min_width(330.);
            egui::ScrollArea::vertical()
                .max_height(265.)
                .show(ui, |ui| {
                    for (i, p) in paths.iter().enumerate() {
                        let label = p.display().to_string();
                        let n = self.grouping.groups.number(p);
                        let label = n.map_or(label.clone(), |g| format!("({g}) {label}"));
                        if ui
                            .selectable_label(dialog.selected.contains(p), label)
                            .clicked()
                        {
                            let mods = ui.input(|i| i.modifiers);
                            if mods.shift {
                                if !mods.command && !mods.ctrl {
                                    dialog.selected.clear();
                                }
                                let start = dialog.anchor.unwrap_or(i).min(paths.len() - 1);
                                dialog
                                    .selected
                                    .extend(paths[start.min(i)..=start.max(i)].iter().cloned());
                            } else {
                                if !mods.command && !mods.ctrl {
                                    dialog.selected.clear();
                                }
                                if !dialog.selected.insert(p.to_owned()) {
                                    dialog.selected.remove(p);
                                }
                                dialog.anchor = Some(i);
                            }
                        }
                    }
                });
            ui.checkbox(
                &mut self.grouping.update_plots,
                "Update plots when adding/removing files to/from a group",
            );
            ui.horizontal(|ui| {
                for label in ["Group", "Ungrp", "All", "None", "Select...", "Close"] {
                    if ui.button(label).clicked() {
                        command = Some(label);
                    }
                }
            });
            if !dialog.error.is_empty() {
                ui.label(&dialog.error);
            }
        });
        if let Some(filter) = dialog.filter.as_mut() {
            if filter.show(ctx, &self.pages, &mut dialog.selected) {
                dialog.filter = None;
            }
            self.grouping.dialog = Some(dialog);
            return;
        }
        if command == Some("Close") || modal.should_close() {
            return;
        }
        let selected: Vec<_> = paths
            .iter()
            .filter(|p| dialog.selected.contains(*p))
            .cloned()
            .collect();
        match command {
            Some("All") => dialog.selected = paths.iter().cloned().collect(),
            Some("None") => dialog.selected.clear(),
            Some("Select...") => dialog.filter = Some(SweepFilter::default()),
            Some("Group") => match self.grouping.groups.group(&selected) {
                Ok(_) => {
                    dialog.error.clear();
                    self.grouping_changed(&selected, false);
                }
                Err(e) => dialog.error = e,
            },
            Some("Ungrp") => {
                self.grouping.groups.ungroup(&selected);
                self.grouping_changed(&selected, true);
            }
            _ => {}
        }
        self.grouping.dialog = Some(dialog);
    }

    fn grouping_changed(&mut self, selected: &[PathBuf], removing: bool) {
        self.grouping.pending.clear();
        if !self.grouping.update_plots {
            return;
        }
        let mut covered = HashSet::new();
        let mut jobs = vec![];
        for idx in 0..self.pages.len() {
            if self.pages[idx].run.derivation.is_some() {
                continue;
            }
            let Some(old) = self.pages[idx].group_view.clone() else {
                continue;
            };
            if !old.members.iter().any(|m| selected.contains(&m.path)) {
                continue;
            }
            let origin = old
                .members
                .iter()
                .filter(|m| !removing || !selected.contains(&m.path))
                .find_map(|m| {
                    self.pages.iter().position(|p| {
                        p.run.source.as_ref() == Some(&m.path) && p.run.data.name == m.plot
                    })
                });
            let Some(origin) = origin else {
                let page = &mut self.pages[idx];
                let mut rows = HashSet::new();
                page.shown.retain(|id| rows.insert(page.group_lanes[*id].0));
                page.highlight = page.shown.first().copied();
                if self.active == idx {
                    self.chart.reset();
                }
                continue;
            };
            if let Some(paths) = self.pages[origin]
                .run
                .source
                .as_deref()
                .and_then(|p| self.grouping.groups.members(p))
            {
                covered.extend(paths.iter().cloned());
            }
            jobs.push((origin, old.signals, Some(idx), self.active == idx));
        }
        if !removing {
            let mut order: Vec<_> = (0..self.pages.len()).collect();
            order.sort_by_key(|i| *i != self.active);
            for i in order {
                let p = &self.pages[i];
                let Some(path) = p.run.source.as_ref() else {
                    continue;
                };
                let Some(paths) = self.grouping.groups.members(path) else {
                    continue;
                };
                if !selected.contains(path) || p.shown.is_empty() || covered.contains(path) {
                    continue;
                }
                let names = p
                    .shown
                    .iter()
                    .map(|&id| p.run.data.signals[id].name.clone())
                    .collect();
                jobs.push((i, names, None, self.active == i));
                covered.extend(paths.iter().cloned());
            }
        }
        for (index, names, target, activate) in jobs {
            self.queue_group_plot(index, names, target, activate);
        }
    }

    pub(super) fn plot_group_signals(&mut self, index: usize, ids: &[usize]) {
        let run = &self.pages[index].run;
        let Some(path) = run.source.as_ref() else {
            return;
        };
        let Some(group) = self.grouping.groups.members(path) else {
            return;
        };
        let matches = |v: &GroupView| {
            v.members
                .iter()
                .any(|m| m.path == *path && m.plot == run.data.name)
                && v.members.iter().all(|m| group.contains(&m.path))
        };
        let target = std::iter::once(self.active)
            .chain(0..self.pages.len())
            .find(|&i| {
                self.pages[i].run.derivation.is_none()
                    && self.pages[i].group_view.as_ref().is_some_and(&matches)
            });
        let mut names = self
            .grouping
            .pending
            .iter()
            .rev()
            .find(|p| matches(&p.view))
            .map(|p| p.view.signals.clone())
            .or_else(|| target.map(|t| self.pages[t].group_view.as_ref().unwrap().signals.clone()))
            .unwrap_or_default();
        let mut seen: HashSet<&str> = names.iter().map(String::as_str).collect();
        let extra: Vec<_> = ids
            .iter()
            .filter_map(|&id| run.data.signals.get(id))
            .filter(|s| seen.insert(s.name.as_str()))
            .map(|s| s.name.clone())
            .collect();
        names.extend(extra);
        self.grouping.pending.retain(|p| !matches(&p.view));
        self.queue_group_plot(index, names, target, true);
    }

    fn queue_group_plot(
        &mut self,
        index: usize,
        names: Vec<String>,
        target: Option<usize>,
        activate: bool,
    ) {
        let run = &self.pages[index].run;
        let Some(path) = run.source.as_ref() else {
            return;
        };
        let paths = self
            .grouping
            .groups
            .members(path)
            .unwrap_or(std::slice::from_ref(path));
        let mut members = vec![];
        for path in paths {
            let mut candidates =
                self.pages.iter().enumerate().filter(|(_, p)| {
                    p.run.source.as_ref() == Some(path) && p.run.derivation.is_none()
                });
            let exact = candidates
                .clone()
                .find(|(_, p)| p.run.data.name == run.data.name);
            let fallback = || {
                let first = candidates.next()?;
                if candidates.all(|(_, p)| p.run.data.name == first.1.run.data.name) {
                    Some(first)
                } else {
                    None
                }
            };
            let Some((i, p)) = exact.or_else(fallback) else {
                self.status = format!("{} 没有唯一匹配的数据集 {}", path.display(), run.data.name);
                return;
            };
            members.push(GroupMember {
                path: path.clone(),
                plot: p.run.data.name.clone(),
                label: self
                    .browser_tree
                    .label(i)
                    .unwrap_or_else(|| path.to_string_lossy().to_string()),
            });
        }
        if members.is_empty() || names.is_empty() {
            return;
        }
        self.queue_recipe(
            index,
            GroupView {
                members,
                signals: names,
            },
            target,
            activate,
            false,
        );
    }

    fn queue_recipe(
        &mut self,
        index: usize,
        view: GroupView,
        target: Option<usize>,
        activate: bool,
        preserve_shown: bool,
    ) {
        let run = &self.pages[index].run;
        let runs: Option<Vec<_>> = view
            .members
            .iter()
            .map(|m| {
                self.pages
                    .iter()
                    .find(|p| p.run.source.as_ref() == Some(&m.path) && p.run.data.name == m.plot)
                    .map(|p| Arc::downgrade(&p.run))
            })
            .collect();
        let Some(runs) = runs else {
            return;
        };
        let id = self.grouping.next_id;
        self.grouping.next_id += 1;
        let ticket = Arc::new(());
        self.grouping.pending.push(Pending {
            _ticket: ticket.clone(),
            id,
            origin: Arc::downgrade(run),
            runs: runs.clone(),
            target: target.map(|i| Arc::downgrade(&self.pages[i].run)),
            view: view.clone(),
            activate,
            active_run: Arc::downgrade(&self.pages[self.active].run),
            preserve_shown,
        });
        self.send(Job::GroupPlot(PlotRequest {
            id,
            view,
            runs,
            ticket: Arc::downgrade(&ticket),
        }));
    }

    pub(super) fn refresh_group_sources(&mut self, changed: &HashSet<PathBuf>, closing: bool) {
        if changed.is_empty() {
            return;
        }
        self.grouping
            .pending
            .retain(|r| !r.view.members.iter().any(|m| changed.contains(&m.path)));
        let mut rebuild = Vec::new();
        for (i, page) in self.pages.iter().enumerate() {
            if page.run.derivation.is_some() {
                continue;
            }
            let Some(view) = &page.group_view else {
                continue;
            };
            if !view.members.iter().any(|m| changed.contains(&m.path)) {
                continue;
            }
            let mut view = view.clone();
            if closing {
                view.members.retain(|m| !changed.contains(&m.path));
            }
            if let Some(origin) = view.members.iter().find_map(|m| {
                self.pages.iter().position(|p| {
                    p.run.source.as_ref() == Some(&m.path) && p.run.data.name == m.plot
                })
            }) {
                rebuild.push((i, origin, view));
            }
        }
        for (idx, origin, view) in rebuild {
            self.queue_recipe(origin, view, Some(idx), false, true);
        }
    }

    pub(super) fn finish_group_plot(&mut self, id: u64, result: Result<Page, String>) {
        let Some(pos) = self.grouping.pending.iter().position(|p| p.id == id) else {
            return;
        };
        let request = self.grouping.pending.remove(pos);
        if !request.runs.iter().all(|r| self.has_run(r)) {
            return;
        }
        let mut page = match result {
            Ok(p) => p,
            Err(err) => {
                self.status = err;
                return;
            }
        };
        let activate = request.activate
            && self
                .pages
                .get(self.active)
                .is_some_and(|p| Arc::as_ptr(&p.run) == request.active_run.as_ptr());
        let index = if let Some(target) = request.target {
            let Some(i) = self
                .pages
                .iter()
                .position(|p| Arc::as_ptr(&p.run) == target.as_ptr())
            else {
                return;
            };
            let prior = &self.pages[i];
            if request.preserve_shown {
                let lookup = crate::browser::SignalLookup::new(&page.run.data);
                page.shown = lookup
                    .map(&prior.run.data, &prior.shown)
                    .into_iter()
                    .flatten()
                    .collect();
                page.highlight = prior
                    .highlight
                    .and_then(|id| lookup.find(&prior.run.data, id))
                    .or_else(|| page.shown.first().copied());
                page.overlay = prior.overlay;
            }
            page.radix = prior.radix;
            if let Some(scale) = model::compatible(&prior.run.data.unit, &page.run.data.unit) {
                if prior.range != prior.run.span {
                    page.range = prior.range.map(|v| v * scale);
                }
                page.cursors = prior.cursors.map(|x| x.map(|v| v * scale));
            }

            page.log_x = prior.log_x && page.range[0] > 0.;
            self.pages[i] = page;
            i
        } else {
            self.pages.push(page);
            self.pages.len() - 1
        };
        if activate {
            let scope = self.scope;
            self.select_page(index);
            self.grouping.source = Some(request.origin);
            self.scope = scope;
            self.refresh_filter = true;
        } else if self.active == index {
            self.chart.reset();
        }
        if self.comparison.is_some_and(|c| c.tab == index) {
            self.peer_chart.reset();
        }
    }
}
