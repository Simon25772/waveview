use super::{text, Plot, Viewer};
use std::fmt::Write;

impl Viewer {
    fn file_index(&self, raw: &str) -> Result<usize, String> {
        let id = raw.parse::<u64>().map_err(|_| "无效的文件")?;
        self.plots
            .iter()
            .position(|p| p.browser_id == id)
            .ok_or_else(|| "文件已关闭".into())
    }

    pub(super) fn file_action(
        &mut self,
        args: &[String],
        out: &mut String,
    ) -> Result<bool, String> {
        let arg = |i: usize| args.get(i).map(String::as_str).ok_or("缺少文件参数");
        let action = arg(1)?;
        let file = self.file_index(arg(2)?)?;
        match action {
            "grouping" => {
                self.grouping_dialog(out);
                return Ok(false);
            }
            "close" | "close_selected" | "close_all" => {
                let selected = if action == "close_selected" {
                    args[3..]
                        .iter()
                        .map(|id| self.file_index(id))
                        .collect::<Result<Vec<_>, _>>()?
                } else {
                    vec![file]
                };
                let paths: std::collections::HashSet<_> = selected
                    .iter()
                    .filter_map(|&i| self.plots[i].path.as_ref())
                    .collect();
                let mut close: Vec<_> = self
                    .plots
                    .iter()
                    .enumerate()
                    .map(|(i, p)| {
                        action == "close_all"
                            || selected.contains(&i)
                            || p.path.as_ref().is_some_and(|path| paths.contains(path))
                    })
                    .collect();
                let closing: Vec<_> = self
                    .plots
                    .iter()
                    .zip(&close)
                    .filter_map(|(p, close)| if *close { p.path.clone() } else { None })
                    .collect();
                self.close_group_members(&closing, &mut close)?;
                if self
                    .plots
                    .iter()
                    .zip(&close)
                    .all(|(p, remove)| *remove || Some(p.browser_id) == self.startup_demo)
                {
                    close.fill(true);
                }
                self.close_files(&close, out);
            }
            "update" | "update_all" => {
                let old_path = self.plots[file].path.as_ref();
                if action == "update" && old_path.is_none() {
                    return Err("内置数据没有源文件".into());
                }
                let affected_groups: Vec<_> = self
                    .plots
                    .iter()
                    .enumerate()
                    .filter_map(|(i, p)| {
                        let view = p.group_view.as_ref()?;
                        (action == "update_all"
                            || view.members.iter().any(|m| Some(&m.path) == old_path))
                        .then_some(i)
                    })
                    .collect();
                let indices: Vec<_> = self
                    .plots
                    .iter()
                    .enumerate()
                    .filter(|(_, p)| {
                        p.path.is_some() && (action == "update_all" || p.path.as_ref() == old_path)
                    })
                    .map(|(i, _)| i)
                    .collect();
                if args.get(3).map(String::as_str) != Some("confirmed") {
                    let mut changed = Vec::new();
                    for &i in &indices {
                        let p = &self.plots[i];
                        let Some(path) = p.path.as_deref() else {
                            continue;
                        };
                        if !changed.contains(&path)
                            && p.stamp
                                .as_ref()
                                .zip(crate::browser::FileStamp::read(path))
                                .is_some_and(|(old, now)| old.regenerated(&now))
                        {
                            changed.push(path);
                        }
                    }
                    if !changed.is_empty() {
                        let paths = changed
                            .iter()
                            .map(|p| p.display().to_string())
                            .collect::<Vec<_>>()
                            .join("\n");
                        writeln!(
                            out,
                            "confirmfileupdate {action} {} {}",
                            self.plots[file].browser_id,
                            text(&paths)
                        )
                        .unwrap();
                        return Ok(false);
                    }
                }
                let tabs: Vec<_> = indices.iter().map(|&i| self.plots[i].tab()).collect();
                let datasets = crate::browser::reload(&tabs)?;
                let mut removed = Vec::new();
                for (i, ds) in indices.iter().copied().zip(datasets) {
                    self.plots[i].update_data(ds, &mut removed);
                }
                let mut closed = vec![false; self.plots.len()];
                for &i in &affected_groups {
                    let view = self.plots[i].group_view.as_ref().unwrap();
                    match self.group_data(view) {
                        Ok(data) => self.plots[i].update_data(data.into(), &mut removed),
                        Err(reason) => {
                            removed.push(format!("{} · {reason}", self.plots[i].data.name));
                            closed[i] = true;
                        }
                    }
                }
                if self.pwl.as_ref().is_some_and(|draft| {
                    indices.contains(&draft.plot) || affected_groups.contains(&draft.plot)
                }) {
                    self.pwl = None;
                    out.push_str("catch {destroy .pwl}\n");
                }
                if indices.contains(&self.active) || affected_groups.contains(&self.active) {
                    out.push_str("closefilereports\n");
                }
                if closed.iter().any(|&c| c) {
                    self.close_files(&closed, out);
                } else {
                    self.lists(out);
                }
                if !removed.is_empty() {
                    removed.sort();
                    removed.dedup();
                    writeln!(
                        out,
                        "fileinfo {{Update WDF}} {}",
                        text(&format!(
                            "Signals removed from plotted views:\n{}",
                            removed.join("\n")
                        ))
                    )
                    .unwrap();
                }
            }
            "show_titles" => {
                self.show_file_titles = !self.show_file_titles;
                self.file_rows(out);
                return Ok(false);
            }
            "edit_title" => {
                writeln!(
                    out,
                    "editfiletitle {} {}",
                    self.plots[file].browser_id,
                    text(self.plots[file].file_title())
                )
                .unwrap();
                return Ok(false);
            }
            "title" => {
                let path = self.plots[file].path.clone();
                let title = arg(3)?;
                for plot in &mut self.plots {
                    if plot.path == path {
                        plot.file_title = Some(title.into());
                    }
                }
                self.file_rows(out);
                return Ok(false);
            }
            "properties" => {
                let p = &self.plots[file];
                let path = p.path.as_deref().ok_or("内置数据没有源文件")?;
                writeln!(
                    out,
                    "fileinfo {{WDF Properties}} {}",
                    text(&crate::browser::properties(
                        path,
                        &p.data,
                        p.file_title.as_deref(),
                        p.stamp.as_ref()
                    ))
                )
                .unwrap();
                return Ok(false);
            }
            "directories" => {
                let mut plots: Vec<_> = self.plots.iter().collect();
                plots.sort_by_key(|p| p.source_id);
                let rows = self
                    .directories
                    .directory_table(plots.into_iter().filter_map(|p| p.path.as_deref()));
                writeln!(out, "fileinfo {{Directory/File Table}} {}", text(&rows)).unwrap();
                return Ok(false);
            }
            "source" => {
                self.set_file_source(file, out);
                self.lists(out);
            }
            _ => return Err("未知文件操作".into()),
        }
        Ok(true)
    }

    fn set_file_source(&mut self, file: usize, out: &mut String) {
        let target = self.plots[file].data.clone();
        let path = self.plots[file].path.clone();
        let source_id = self.plots[file].source_id;
        let title = self.plots[file].file_title.clone();
        let recipe = self.plots[file].derivation.clone();
        let stamp = self.plots[file].stamp.clone();
        let hierarchy = self.plots[file].hierarchy.clone();
        let full = self.plots[file].full;
        let lookup = crate::browser::SignalLookup::new(&target);
        let mut old_roots = Vec::new();
        for (i, page) in self.plots.iter_mut().enumerate() {
            if page.shown.is_empty() || page.path.is_none() || page.source_id == source_id {
                continue;
            }
            let mut view = Plot::new_view(
                target.clone(),
                path.clone(),
                stamp.clone(),
                hierarchy.clone(),
                full,
            );
            view.shown = lookup
                .map(&page.data, &page.shown)
                .into_iter()
                .flatten()
                .collect();
            view.source_id = source_id;
            view.file_title = title.clone();
            view.derivation = recipe.clone();
            view.overlay = page.overlay;
            view.radix = page.radix;
            if let Some(factor) = crate::analysis::compatible_units(&page.data.unit, &target.unit) {
                view.range = page.range.map(|x| x * factor);
                view.cursors = page.cursors.map(|cursor| cursor.map(|x| x * factor));
                view.log_x = page.log_x;
            }
            view.rf = page.rf.clone().filter(|rf| rf.resolve(&target).is_ok());
            if self.pwl.as_ref().is_some_and(|draft| draft.plot == i) {
                self.pwl = None;
                out.push_str("catch {destroy .pwl}\n");
            }
            if self.active == i {
                out.push_str("closefilereports\n");
            }
            let mut old = std::mem::replace(page, view);
            old.shown.clear();
            old.rf = None;
            old.index.iter_mut().for_each(|index| *index = None);
            old_roots.push(old);
        }
        for root in old_roots {
            if !self.plots.iter().any(|p| p.source_id == root.source_id) {
                self.plots.push(root);
            }
        }
    }

    fn close_files(&mut self, close: &[bool], out: &mut String) {
        let mut remaining: usize = 0;
        let positions: Vec<_> = close
            .iter()
            .map(|remove| {
                if *remove {
                    None
                } else {
                    remaining += 1;
                    Some(remaining - 1)
                }
            })
            .collect();
        let old_active = self.active;
        self.active = positions[old_active].unwrap_or_else(|| {
            positions[old_active..]
                .iter()
                .flatten()
                .next()
                .copied()
                .unwrap_or(remaining.saturating_sub(1))
        });
        self.comparison = self.comparison.and_then(|mut c| {
            c.tab = positions[c.tab]?;
            (c.tab != self.active).then_some(c)
        });
        if let Some(draft) = &mut self.pwl {
            if let Some(index) = positions[draft.plot] {
                draft.plot = index;
            } else {
                self.pwl = None;
                out.push_str("catch {destroy .pwl}\n");
            }
        }
        if positions[old_active].is_none() {
            out.push_str("closefilereports\n");
        }
        out.push_str("catch {destroy .comparechoice}\n");
        let mut keep = positions.iter();
        self.plots.retain(|_| keep.next().unwrap().is_some());
        self.lists(out);
    }
}

impl Plot {
    pub(super) fn file_title(&self) -> &str {
        self.file_title.as_deref().unwrap_or_else(|| {
            self.path
                .as_deref()
                .map(|p| crate::browser::source_title(p, &self.data))
                .unwrap_or(&self.data.name)
        })
    }

    fn update_data(&mut self, data: std::sync::Arc<crate::io::Dataset>, removed: &mut Vec<String>) {
        let was_full = self.range == self.full;
        let grouped = self.derivation.is_none()
            && (self.group_view.is_some() || !self.group_lanes.is_empty());
        let mut new = Plot::new(data, self.path.clone(), grouped);
        let mapped = crate::browser::SignalLookup::new(&new.data).map(&self.data, &self.shown);
        removed.extend(
            self.shown
                .iter()
                .zip(&mapped)
                .filter(|(_, id)| id.is_none())
                .map(|(&i, _)| self.data.signals[i].name.clone()),
        );
        new.shown = mapped.into_iter().flatten().collect();
        new.browser_id = self.browser_id;
        new.source_id = self.source_id;
        new.file_title = self.file_title.take();
        new.derivation = self.derivation.take();
        new.group_view = self.group_view.take();
        new.group_lanes = new.group_view.as_ref().map_or_else(
            || {
                // Embedded workspaces store panel membership alongside their signal list.
                let lookup = crate::browser::SignalLookup::new(&self.data);
                let ids = (0..new.data.signals.len()).collect::<Vec<_>>();
                if self.group_lanes.is_empty() {
                    return vec![];
                }
                lookup
                    .map(&new.data, &ids)
                    .into_iter()
                    .map(|old| old.and_then(|i| self.group_lanes.get(i).copied()))
                    .collect::<Option<Vec<_>>>()
                    .unwrap_or_default()
            },
            |v| v.lanes(&new.data),
        );
        new.rf = self.rf.take().filter(|rf| rf.resolve(&new.data).is_ok());
        new.cursors = self.cursors;
        if !was_full {
            new.range = self.range;
        }
        if new
            .hierarchy
            .scopes
            .get(self.scope)
            .is_some_and(|s| s.label == self.hierarchy.scopes[self.scope].label)
        {
            new.scope = self.scope;
        }
        new.log_x = self.log_x && new.range[0] > 0.;
        new.radix = self.radix;
        new.overlay = self.overlay;
        *self = new;
    }

    pub(super) fn browser_members(&self, out: &mut String) {
        write!(out, "browsermembers {} {{", self.scope).unwrap();
        for id in &self.hierarchy.scopes[self.scope].signals {
            write!(out, " {id}").unwrap();
        }
        out.push_str("}\n");
    }

    pub(super) fn browser_tree(&self, out: &mut String) {
        out.push_str("browsertree [list");
        for scope in &self.hierarchy.scopes {
            write!(
                out,
                " [list {} {} {}]",
                scope.parent,
                scope.end,
                text(&scope.label)
            )
            .unwrap();
        }
        out.push_str("]\n");
        self.browser_members(out);
    }
}
