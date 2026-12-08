use super::{empty, notes::Note, number, Answer, Graph, State, NULL};
impl Graph {
    fn attach_eye(&mut self, s: &State, e: &str, p: &str, show: bool) -> Answer {
        let eye = s.eyes.get(e).ok_or("unknown eye object")?;
        let old = self.panel(p)?.lines.clone();
        for line in old {
            self.delete_line(&line)?;
        }
        let panel = self.panels.get_mut(p).unwrap();
        panel.kind = "eyediag".into();
        panel.eye = Some(e.into());
        panel.width = Some(eye.folded.config.ui);
        if show {
            panel.title = eye
                .report
                .iter()
                .filter(|(k, _)| {
                    matches!(**k, "height_center" | "aper" | "wh" | "wl" | "x1" | "x3")
                })
                .filter_map(|(k, v)| v.first().map(|v| format!("{k}={}", super::general(*v, 5))))
                .collect::<Vec<_>>()
                .join("   ")
        }
        for w in &eye.waves {
            self.add_line(s, p, w)?;
        }
        Ok(p.into())
    }
    pub(super) fn panel_eye(&mut self, s: &mut State, p: &str) -> Answer {
        let panel = self.panel(p)?;
        if panel.kind != "eyediag" || panel.lines.is_empty() {
            return Ok(NULL.into());
        }
        if let Some(e) = &panel.eye {
            return Ok(e.clone());
        }
        let waves = panel
            .lines
            .iter()
            .map(|k| self.lines[k].wave.clone())
            .collect::<Vec<_>>();
        let w = s.wave(&waves[0])?;
        let width = super::scene::period(panel, w);
        let args = ["sx_create_eye", &super::list(waves), &format!("ui={width}")];
        let eye = s.eye_command(&args)?;
        self.panels.get_mut(p).unwrap().eye = Some(eye.clone());
        Ok(eye)
    }
    pub(super) fn eye_view(&mut self, s: &mut State, a: &[&str]) -> Answer {
        match a {
            ["sx_display_eye", e, rest @ ..] => {
                if !s.eyes.contains_key(*e) {
                    return Err("unknown eye".into());
                }
                let mut options = rest;
                let target = if let Some((p, tail)) = rest
                    .split_first()
                    .filter(|(p, _)| !matches!(**p, "RESULT_ON" | "-hide_meas_value"))
                {
                    options = tail;
                    *p
                } else {
                    NULL
                };
                if options
                    .iter()
                    .any(|op| !matches!(*op, "RESULT_ON" | "-hide_meas_value"))
                {
                    return Err("unknown eye display option".into());
                }
                let p = if target == NULL {
                    if self.active.is_empty() {
                        self.add_view();
                    }
                    self.add_panel(&self.active.clone(), "eyediag", None)?
                } else {
                    target.into()
                };
                self.attach_eye(
                    s,
                    e,
                    &p,
                    options.contains(&"RESULT_ON") && !options.contains(&"-hide_meas_value"),
                )
            }
            ["sx_get_eye", p] => {
                let e = self.panel_eye(s, p)?;
                if e == NULL {
                    return Ok(e);
                }
                let snapshot = s.eyes[&e].clone();
                let k = s.handle("eye");
                s.eyes.insert(k.clone(), snapshot);
                Ok(k)
            }
            ["sx_add_eye_hcursor", p, args @ ..] => {
                let e = self.panel_eye(s, p)?;
                let eye = s.eyes.get(&e).ok_or("no eye for panel")?;
                let mut y = 0.5;
                for pair in args.chunks(2) {
                    match pair {
                        ["-type", "vm" | "fuss"] => {}
                        ["-y", v] => y = number(v)?,
                        _ => return Err("unknown eye cursor option".into()),
                    }
                }
                let wave = s.wave(&eye.waves[0])?.name.clone();
                self.put_note(
                    p,
                    Note::Hcursor {
                        x: 0.,
                        y,
                        color: "#ffd284".into(),
                        waves: vec![wave],
                        labels: true,
                        locked: false,
                        signame: false,
                        filename: false,
                    },
                )
            }
            ["sx_set_eye_hcursor_level", id, y] => {
                let y = number(y)?;
                for p in self.panels.values_mut().filter(|p| p.eye.is_some()) {
                    if let Some((_, Note::Hcursor { y: v, .. })) =
                        p.notes.iter_mut().find(|(k, _)| k == id)
                    {
                        *v = y;
                        return empty();
                    }
                }
                Err("unknown eye cursor".into())
            }
            ["sx_get_eye_hcursor_vm", id, key] => {
                let (eye, y) = self
                    .panels
                    .values()
                    .filter_map(|p| {
                        Some((
                            p.eye.as_ref()?,
                            p.notes.iter().find_map(|(k, n)| {
                                if k == id {
                                    match n {
                                        Note::Hcursor { y, .. } => Some(*y),
                                        _ => None,
                                    }
                                } else {
                                    None
                                }
                            })?,
                        ))
                    })
                    .next()
                    .ok_or("unknown eye cursor")?;
                if !s.eyes[eye].report.contains_key("xval_center") {
                    s.eye_command(&["sx_measure_eye", eye, "type=opening", &format!("vref={y}")])?;
                }
                let e = &s.eyes[eye];
                let center = e.report["xval_center"][0];
                let i = match *key {
                    "mh" => 0,
                    "ml" => 1,
                    "oh" => 2,
                    "ol" => 3,
                    _ => return Err("invalid margin".into()),
                };
                Ok(e.folded.margins(center, y)?[i].to_string())
            }
            _ => Err("invalid eye view command".into()),
        }
    }
}
