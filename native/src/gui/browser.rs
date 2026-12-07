use super::*;

impl App {
    pub(super) fn tree(&mut self, ctx: &egui::Context) {
        egui::SidePanel::left("browser")
            .default_width(242.)
            .min_width(165.)
            .resizable(true)
            .show(ctx, |ui| {
                ui.small("数据集");
                let mut chosen = self.active;
                let short = |p: &Page| match &p.run.source {
                    Some(path)
                        if path
                            .file_name()
                            .is_some_and(|x| x == p.run.data.name.as_str()) =>
                    {
                        p.run.data.name.clone()
                    }
                    Some(path) => format!(
                        "{} · {}",
                        path.file_name().unwrap_or_default().to_string_lossy(),
                        p.run.data.name
                    ),
                    None => p.run.data.name.clone(),
                };
                egui::ComboBox::from_id_salt("datasets")
                    .width(ui.available_width())
                    .selected_text(short(&self.pages[self.active]))
                    .show_ui(ui, |ui| {
                        for (i, p) in self.pages.iter().enumerate() {
                            ui.selectable_value(
                                &mut chosen,
                                i,
                                format!("{} · {}", i + 1, short(p)),
                            );
                        }
                    });
                if chosen != self.active {
                    self.select_page(chosen);
                }
                let p = &mut self.pages[self.active];
                ui.add_space(6.);
                let mut scope = self.scope;
                let label = scope
                    .and_then(|i| p.run.scopes.get(i))
                    .map_or("全部层级", |s| {
                        if s.is_empty() {
                            "顶层"
                        } else {
                            s.as_str()
                        }
                    });
                egui::ComboBox::from_id_salt("scopes")
                    .width(ui.available_width())
                    .selected_text(label)
                    .show_ui(ui, |ui| {
                        ui.selectable_value(&mut scope, None, "全部层级");
                        for (i, s) in p.run.scopes.iter().enumerate() {
                            ui.selectable_value(
                                &mut scope,
                                Some(i),
                                if s.is_empty() { "顶层" } else { s },
                            );
                        }
                    });
                self.refresh_filter |= scope != self.scope;
                self.scope = scope;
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
                    let scope = self.scope.map(|i| p.run.scopes[i].as_str());
                    self.filtered = (0..p.run.data.signals.len())
                        .filter(|&i| {
                            let name = &p.run.data.signals[i].name;
                            scope.is_none_or(|s| {
                                if s.is_empty() {
                                    !name.contains(['.', '/'])
                                } else {
                                    name.strip_prefix(s)
                                        .is_some_and(|suffix| suffix.starts_with(['.', '/']))
                                }
                            }) && (p.run.names[i].contains(&q)
                                || pattern
                                    .as_ref()
                                    .is_some_and(|patt| patt.matches(&p.run.names[i])))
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
                if self.highlighted.len() > 1 && p.rf.is_none() {
                    ui.horizontal(|ui| {
                        if ui.button("绘制高亮").clicked() {
                            let extra = self
                                .highlighted
                                .iter()
                                .copied()
                                .filter(|id| !p.shown.contains(id))
                                .collect::<Vec<_>>();
                            p.shown.extend(extra);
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
                                        .selectable_label(p.highlight == Some(id), &name)
                                        .clicked()
                                    {
                                        p.highlight = Some(id);
                                        self.highlighted.clear();
                                        self.highlighted.insert(id);
                                    }
                                    return;
                                }
                                if ui.checkbox(&mut visible, "").changed() {
                                    p.toggle(id);
                                    p.highlight = Some(id);
                                    self.highlighted.clear();
                                    self.highlighted.insert(id);
                                    self.anchor = Some(id);
                                }
                                let response = ui.add(
                                    egui::Button::new(&name)
                                        .selected(self.highlighted.contains(&id))
                                        .frame(false)
                                        .sense(egui::Sense::click_and_drag()),
                                );
                                if response.drag_started() {
                                    let ids = if self.highlighted.contains(&id) {
                                        self.highlighted.iter().copied().collect()
                                    } else {
                                        vec![id]
                                    };
                                    response
                                        .dnd_set_drag_payload((Arc::as_ptr(&p.run) as usize, ids));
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
                                if response.double_clicked() && !p.shown.contains(&id) {
                                    p.shown.push(id);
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
            });
    }
}
