use super::{text, Plot, Viewer};
use crate::grouping::{FileGroups, GroupMember, GroupView};
use std::{
    collections::{HashMap, HashSet},
    fmt::Write,
    path::PathBuf,
};

impl Viewer {
    pub(super) fn browser_index(&self) -> usize {
        let Some(view) = &self.plots[self.active].group_view else {
            return self.active;
        };
        let belongs = |p: &Plot| {
            view.members
                .iter()
                .any(|m| Some(&m.path) == p.path.as_ref() && m.plot == p.data.name)
        };
        self.plots
            .iter()
            .position(|p| Some(p.browser_id) == self.group_browser && belongs(p))
            .or_else(|| self.plots.iter().position(belongs))
            .unwrap_or(self.active)
    }

    pub(super) fn group_browser_names(&self, browse: usize, out: &mut String) {
        let source = &self.plots[browse];
        let plot = &self.plots[self.active];
        let Some(view) = &plot.group_view else {
            return;
        };
        let Some(member) = view
            .members
            .iter()
            .position(|m| Some(&m.path) == source.path.as_ref() && source.data.name == m.plot)
        else {
            return;
        };
        let mapped: HashMap<_, _> = view
            .signals
            .iter()
            .map(|name| (view.trace_name(member, name), name.as_str()))
            .collect();
        let indices: HashMap<_, _> = plot
            .data
            .signals
            .iter()
            .enumerate()
            .filter_map(|(i, s)| mapped.get(&s.name).map(|&name| (name, i)))
            .collect();
        let mut names = String::new();
        let mut labels = String::new();
        let mut ids = String::new();
        for s in &source.data.signals {
            write!(names, " {}", text(&s.name)).unwrap();
            write!(labels, " {}", text(&source.hierarchy.leaf_name(&s.name))).unwrap();
            write!(
                ids,
                " {}",
                indices.get(s.name.as_str()).map_or(-1, |&i| i as isize)
            )
            .unwrap();
        }
        writeln!(out,"set ::sourceNames [list {names}];set ::signalLabels [list {labels}];set ::groupSignalMap {{{ids}}}").unwrap();
    }

    pub(super) fn grouping_dialog(&self, out: &mut String) {
        let mut ordered: Vec<_> = self
            .plots
            .iter()
            .filter(|p| p.path.is_some() && p.derivation.is_none() && p.group_view.is_none())
            .collect();
        ordered.sort_by_key(|p| p.source_id);
        let mut seen = HashSet::new();
        out.push_str("filegroupdialog [list");
        for p in ordered {
            let path = p.path.as_deref().unwrap();
            if !seen.insert(path) {
                continue;
            }
            let path_text = path.to_string_lossy();
            let group = self.groups.number(path);
            let label =
                group.map_or_else(|| path_text.to_string(), |id| format!("({id}) {path_text}"));
            write!(
                out,
                " [list {} {} {}]",
                p.browser_id,
                text(&label),
                text(&path_text)
            )
            .unwrap();
        }
        out.push_str("] [list");
        let parameters: std::collections::BTreeSet<_> = self
            .plots
            .iter()
            .filter(|p| p.path.is_some() && p.derivation.is_none())
            .flat_map(|p| {
                crate::io::sweep_parameters(&p.data.name)
                    .into_iter()
                    .map(|(name, _)| name)
            })
            .collect();
        for name in parameters {
            write!(out, " {}", text(&name)).unwrap();
        }
        out.push_str("]\n");
    }

    pub(super) fn select_group_files(
        &self,
        args: &[String],
        out: &mut String,
    ) -> Result<(), String> {
        let clauses = args[1..].chunks_exact(3);
        if !clauses.remainder().is_empty() {
            return Err("无效的参数条件".into());
        }
        let filters = clauses
            .map(|clause| {
                let bound = |s: &str| -> Result<Option<f64>, String> {
                    if s.is_empty() {
                        return Ok(None);
                    }
                    s.parse::<f64>()
                        .ok()
                        .filter(|v| v.is_finite())
                        .map(Some)
                        .ok_or_else(|| "请输入有效的扫参值".into())
                };
                let lower = bound(&clause[1])?;
                let upper = bound(&clause[2])?;
                if lower.zip(upper).is_some_and(|(a, b)| a > b) {
                    return Err("扫参下限大于上限".to_owned());
                }
                Ok((&clause[0], lower, upper))
            })
            .collect::<Result<Vec<_>, String>>()?;
        let mut chosen = HashSet::new();
        if !filters.is_empty() {
            for p in &self.plots {
                let Some(path) = &p.path else {
                    continue;
                };
                if p.derivation.is_some() {
                    continue;
                }
                let params = crate::io::sweep_parameters(&p.data.name);
                if filters.iter().all(|(name, lo, hi)| {
                    params.iter().any(|(parameter, v)| {
                        parameter == *name
                            && lo.is_none_or(|a| *v >= a)
                            && hi.is_none_or(|b| *v <= b)
                    })
                }) {
                    chosen.insert(path);
                }
            }
        }
        out.push_str("groupselection [list");
        for path in chosen {
            write!(out, " {}", text(&path.to_string_lossy())).unwrap();
        }
        out.push_str("]\n");
        Ok(())
    }

    fn recipe(
        &self,
        paths: &[PathBuf],
        reference: &str,
        signals: Vec<String>,
    ) -> Result<GroupView, String> {
        let mut members = Vec::new();
        for path in paths {
            let mut matches = self.plots.iter().filter(|p| {
                p.path.as_ref() == Some(path) && p.derivation.is_none() && p.group_view.is_none()
            });
            let first = matches
                .next()
                .ok_or_else(|| format!("源文件已关闭：{}", path.display()))?;
            let source = if first.data.name == reference {
                first
            } else if let Some(exact) = matches.clone().find(|p| p.data.name == reference) {
                exact
            } else if matches.any(|p| p.data.name != first.data.name) {
                return Err(format!(
                    "{} 中的多个数据集无法匹配 {reference}",
                    path.display()
                ));
            } else {
                first
            };
            let base = path.file_name().unwrap_or_default();
            let label = if paths
                .iter()
                .any(|p| p != path && p.file_name() == Some(base))
            {
                path.to_string_lossy()
            } else {
                base.to_string_lossy()
            };
            members.push(GroupMember {
                path: path.clone(),
                plot: source.data.name.clone(),
                label: label.into_owned(),
            });
        }
        Ok(GroupView { members, signals })
    }

    pub(super) fn group_data(&self, view: &GroupView) -> Result<crate::io::Dataset, String> {
        let data = view
            .members
            .iter()
            .map(|m| {
                self.plots
                    .iter()
                    .find(|p| {
                        p.path.as_ref() == Some(&m.path)
                            && p.data.name == m.plot
                            && p.derivation.is_none()
                    })
                    .map(|p| p.data.clone())
                    .ok_or("分组数据源已关闭")
            })
            .collect::<Result<Vec<_>, _>>()?;
        view.build(&data)
    }

    fn build_comparison(&self, view: GroupView) -> Result<Plot, String> {
        let mut plot = Plot::new(self.group_data(&view)?, None, true);
        plot.shown = (0..plot.data.signals.len()).collect();
        plot.overlay = true;
        plot.group_lanes = view.lanes(&plot.data);
        plot.group_view = Some(view);
        Ok(plot)
    }

    fn replace_group(&mut self, at: usize, mut plot: Plot) {
        let previous = &self.plots[at];
        plot.browser_id = previous.browser_id;
        plot.source_id = previous.source_id;
        if let Some(scale) = crate::analysis::compatible_units(&previous.data.unit, &plot.data.unit)
        {
            if previous.range != previous.full {
                plot.range = previous.range.map(|v| v * scale);
            }
            plot.cursors = previous.cursors.map(|x| x.map(|v| v * scale));
            plot.log_x = previous.log_x && plot.range[0] > 0.;
        }
        plot.radix = previous.radix;
        self.plots[at] = plot;
    }

    fn comparison_for(&self, members: &[GroupMember]) -> Option<usize> {
        self.plots
            .iter()
            .position(|p| p.group_view.as_ref().is_some_and(|v| v.members == members))
    }

    pub(super) fn group_gesture(
        &mut self,
        file: usize,
        args: &[String],
        out: &mut String,
    ) -> Result<bool, String> {
        let p = self.plots.get(file).ok_or("无效的文件")?;
        let Some(path) = p.path.as_deref() else {
            return Ok(false);
        };
        let Some(paths) = self.groups.members(path) else {
            return Ok(false);
        };
        if p.derivation.is_some() {
            return Ok(false);
        }
        if args[0] == "browse_scope" {
            let scope = args
                .get(2)
                .and_then(|n| n.parse::<usize>().ok())
                .filter(|&i| i < p.hierarchy.scopes.len())
                .ok_or("无效层级")?;
            let Some(current) = &self.plots[self.active].group_view else {
                return Ok(false);
            };
            if !current
                .members
                .iter()
                .any(|m| m.path == path && m.plot == p.data.name)
            {
                return Ok(false);
            }
            self.group_browser = Some(p.browser_id);
            self.plots[file].scope = scope;
            self.lists(out);
            return Ok(true);
        }
        let ids: Vec<usize> = if args[0] == "plot_scope" {
            let scope = args
                .get(2)
                .and_then(|n| n.parse::<usize>().ok())
                .filter(|&i| i < p.hierarchy.scopes.len())
                .ok_or("无效层级")?;
            p.hierarchy.dragged_signals(scope).collect()
        } else {
            args[2..]
                .iter()
                .map(|n| {
                    n.parse::<usize>()
                        .ok()
                        .filter(|&i| i < p.data.signals.len())
                        .ok_or("无效信号")
                })
                .collect::<Result<_, _>>()?
        };
        if ids.is_empty() {
            return Ok(true);
        }
        let mut view = self.recipe(paths, &p.data.name, vec![])?;
        let old = self.comparison_for(&view.members);
        if let Some(i) = old {
            view.signals = self.plots[i].group_view.as_ref().unwrap().signals.clone();
        }
        let mut seen: HashSet<String> = view.signals.iter().cloned().collect();
        let mut requested = HashSet::new();
        for i in ids {
            let name = &p.data.signals[i].name;
            if seen.insert(name.clone()) {
                view.signals.push(name.clone());
            }
            requested.insert(name.clone());
        }
        self.group_browser = Some(p.browser_id);
        if let Some(i) = old {
            if self.plots[i].group_view.as_ref() != Some(&view) {
                let plot = self.build_comparison(view)?;
                self.replace_group(i, plot);
            } else {
                let page = &mut self.plots[i];
                let shown: HashSet<_> = page.shown.iter().copied().collect();
                page.shown
                    .extend(
                        page.group_lanes
                            .iter()
                            .enumerate()
                            .filter_map(|(id, &(lane, _))| {
                                (!shown.contains(&id) && requested.contains(&view.signals[lane]))
                                    .then_some(id)
                            }),
                    );
            }
            self.active = i;
        } else {
            let plot = self.build_comparison(view)?;
            self.active = self.plots.len();
            self.plots.push(plot);
        }
        self.lists(out);
        Ok(true)
    }

    pub(super) fn close_group_members(
        &mut self,
        paths: &[PathBuf],
        close: &mut [bool],
    ) -> Result<(), String> {
        let mut changed = Vec::new();
        for (i, p) in self.plots.iter().enumerate() {
            let Some(old) = &p.group_view else {
                continue;
            };
            if close[i] || !old.members.iter().any(|m| paths.contains(&m.path)) {
                continue;
            }
            let mut view = old.clone();
            view.members.retain(|m| !paths.contains(&m.path));
            if view.members.len() < 2 {
                close[i] = true;
            } else {
                match self.build_comparison(view) {
                    Ok(plot) => changed.push((i, plot)),
                    Err(_) => close[i] = true,
                }
            }
        }
        for (i, p) in changed {
            self.replace_group(i, p);
        }
        self.groups.ungroup(paths);
        Ok(())
    }

    pub(super) fn change_group(&mut self, args: &[String], out: &mut String) -> Result<(), String> {
        let apply = args.get(2).is_some_and(|s| s == "1");
        let paths = args
            .get(3..)
            .ok_or("请选择文件")?
            .iter()
            .map(|id| {
                self.plots
                    .iter()
                    .find(|p| p.browser_id.to_string() == *id)
                    .and_then(|p| p.path.clone())
                    .ok_or("文件已关闭")
            })
            .collect::<Result<Vec<_>, _>>()?;
        if paths.is_empty() {
            return Err("请选择文件".into());
        }
        let mut groups = self.groups.clone();
        match args.get(1).map(String::as_str) {
            Some("group") => {
                groups.group(&paths)?;
            }
            Some("ungroup") => groups.ungroup(&paths),
            _ => return Err("未知文件分组动作".into()),
        }
        if apply {
            self.update_group_views(&groups, &paths, args[1] == "ungroup")?;
        }
        self.groups = groups;
        self.lists(out);
        self.grouping_dialog(out);
        Ok(())
    }

    fn update_group_views(
        &mut self,
        groups: &FileGroups,
        paths: &[PathBuf],
        ungroup: bool,
    ) -> Result<(), String> {
        // Resolve all datasets before replacing any existing view.
        let mut changes = Vec::new();
        let mut covered = HashSet::new();
        for (i, p) in self.plots.iter().enumerate() {
            let Some(view) = &p.group_view else {
                continue;
            };
            if !view.members.iter().any(|m| paths.contains(&m.path)) {
                continue;
            }
            if ungroup && view.members.iter().all(|m| paths.contains(&m.path)) {
                let mut keep = HashSet::new();
                let mut plot = self.build_comparison(view.clone())?;
                plot.shown = p
                    .shown
                    .iter()
                    .copied()
                    .filter(|&id| {
                        plot.group_lanes
                            .get(id)
                            .is_some_and(|&(lane, _)| keep.insert(lane))
                    })
                    .collect();
                changes.push((i, plot));
                continue;
            }
            let Some(anchor) = view
                .members
                .iter()
                .find(|m| !ungroup || !paths.contains(&m.path))
                .or_else(|| view.members.first())
            else {
                continue;
            };
            let members = groups
                .members(&anchor.path)
                .unwrap_or(std::slice::from_ref(&anchor.path));
            let recipe = self.recipe(members, &anchor.plot, view.signals.clone())?;
            let plot = self.build_comparison(recipe)?;
            covered.extend(members.iter().cloned());
            changes.push((i, plot));
        }
        let mut new_views = Vec::new();
        for path in paths {
            if covered.contains(path) {
                continue;
            }
            let Some(members) = groups.members(path) else {
                continue;
            };
            let mut names = Vec::new();
            let mut seen = HashSet::new();
            let mut reference = None;
            for p in &self.plots {
                if p.path.as_ref().is_some_and(|p| members.contains(p))
                    && p.derivation.is_none()
                    && !p.shown.is_empty()
                {
                    reference.get_or_insert(&p.data.name);
                    for &id in &p.shown {
                        let s = &p.data.signals[id].name;
                        if seen.insert(s) {
                            names.push(s.clone());
                        }
                    }
                }
            }
            if let Some(reference) = reference {
                new_views.push(self.build_comparison(self.recipe(members, reference, names)?)?);
            }
            covered.extend(members.iter().cloned());
        }
        for (i, p) in changes {
            self.replace_group(i, p);
        }
        for p in new_views {
            self.active = self.plots.len();
            self.plots.push(p);
        }
        Ok(())
    }
}
