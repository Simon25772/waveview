//! Panel drawing objects and parametric horizontal coordinates.
use super::{empty, list, number, scene::project, Answer, Graph, Panel, State};
use serde::{Deserialize, Serialize};
#[derive(Clone, Serialize, Deserialize)]
#[serde(tag = "kind", rename_all = "lowercase")]
pub(super) enum Note {
    Text {
        text: String,
        x: f64,
        y: f64,
        #[serde(default = "gold")]
        color: String,
        #[serde(default)]
        vertical: bool,
        #[serde(default)]
        anchor: bool,
        #[serde(default)]
        large: bool,
        #[serde(default)]
        border: bool,
        #[serde(default)]
        space: String,
    },
    Hcursor {
        y: f64,
        #[serde(default)]
        x: f64,
        #[serde(default = "gold")]
        color: String,
        #[serde(default)]
        waves: Vec<String>,
        #[serde(default)]
        labels: bool,
        #[serde(default)]
        locked: bool,
        #[serde(default)]
        signame: bool,
        #[serde(default)]
        filename: bool,
    },
}
fn gold() -> String {
    "#ffd284".into()
}
pub(super) const COLORS: [&str; 9] = [
    "#ffffff", "#00ff00", "#ffff00", "#00ffff", "#ff0000", "#ff00ff", "#aaaaff", "#ffa500",
    "#bdbdbd",
];
fn color(v: &str) -> Result<String, String> {
    let named = match v.to_lowercase().as_str() {
        "white" => COLORS[0],
        "green" => COLORS[1],
        "yellow" => COLORS[2],
        "cyan" => COLORS[3],
        "red" => COLORS[4],
        "magenta" => COLORS[5],
        "blue" => "#0000ff",
        "orange" => COLORS[7],
        "black" => "#000000",
        _ if v.starts_with('#')
            && matches!(v.len(), 4 | 7 | 13)
            && v[1..].bytes().all(|b| b.is_ascii_hexdigit()) =>
        {
            v
        }
        _ => return Err(format!("unsupported annotation color {v}")),
    };
    Ok(named.to_lowercase())
}
impl Graph {
    pub(super) fn axis_label(&self, s: &State, p: &Panel, axis: usize) -> String {
        if !p.axes[axis].label.is_empty() {
            return p.axes[axis].label.clone();
        }
        let Some(w) = p
            .lines
            .first()
            .and_then(|l| s.waves.get(&self.lines[l].wave))
        else {
            return String::new();
        };
        if axis == 0 {
            if p.xwave.is_some() {
                return String::new();
            }
            if crate::analysis::compatible_units(&w.unit, "s").is_some() {
                return "time(sec)".into();
            }
            return w.unit.clone();
        }
        if w.name.to_lowercase().starts_with("v(") {
            "V".into()
        } else if w.name.to_lowercase().starts_with("i(") {
            "A".into()
        } else {
            String::new()
        }
    }
    pub(super) fn notes_for(&self, s: &State, p: &Panel, x: [f64; 2], y: [f64; 2]) -> String {
        list(p.notes.iter().map(|(_, n)| match n {
            Note::Text {
                text,
                x: a,
                y: b,
                color,
                vertical,
                anchor,
                large,
                border,
                space,
            } => {
                let screen = space == "screen";
                list([
                    "text".to_string(),
                    text.clone(),
                    if screen {
                        *a
                    } else {
                        project(*a, x, p.axes[0].scale == "log")
                    }
                    .to_string(),
                    if screen {
                        *b
                    } else {
                        1. - project(*b, y, p.axes[1].scale == "log")
                    }
                    .to_string(),
                    color.clone(),
                    u8::from(*vertical).to_string(),
                    u8::from(*anchor).to_string(),
                    u8::from(*large).to_string(),
                    u8::from(*border).to_string(),
                    u8::from(screen).to_string(),
                ])
            }
            Note::Hcursor {
                y: b,
                color,
                waves,
                labels,
                signame,
                filename,
                ..
            } => {
                let mut text = vec![];
                if *labels {
                    for l in &p.lines {
                        let w = &s.waves[&self.lines[l].wave];
                        if !waves.contains(&w.name) {
                            continue;
                        }
                        let mut name = vec![];
                        if *signame {
                            name.push(w.name.clone())
                        }
                        if *filename {
                            name.push(
                                s.files[&w.file]
                                    .path
                                    .file_name()
                                    .unwrap_or_default()
                                    .to_string_lossy()
                                    .into_owned(),
                            )
                        }
                        if let Some(ys) = w.analog() {
                            if let Some(t) = (crate::analysis::eye::EyeInput {
                                x: w.x(),
                                y: ys,
                                time_scale: w.factor(),
                                step: false,
                            })
                            .crossings(*b, true, true)
                            .find(|t| *t >= x[0] && *t <= x[1])
                            {
                                name.push(super::general(t, 6))
                            }
                        }
                        if !name.is_empty() {
                            text.push(name.join(" "))
                        }
                    }
                }
                list([
                    "horizontal".to_owned(),
                    text.join("  "),
                    b.to_string(),
                    (1. - project(*b, y, p.axes[1].scale == "log")).to_string(),
                    color.clone(),
                ])
            }
        }))
    }
    pub(super) fn put_note(&mut self, p: &str, n: Note) -> Answer {
        let id = self.handle("note");
        self.panels
            .get_mut(p)
            .ok_or("unknown panel")?
            .notes
            .push((id.clone(), n));
        Ok(id)
    }
    pub(super) fn annotation_command(&mut self, s: &State, a: &[&str]) -> Answer {
        match a {
            ["sx_xaxis_label", p, rest @ ..] => {
                let model = self.panels.get_mut(*p).ok_or("unknown panel")?;
                match rest {
                    [] => {}
                    [label] => model.alt_xlabel = (*label).into(),
                    _ => return Err("expected one label".into()),
                };
                Ok(model.alt_xlabel.clone())
            }
            ["sx_set_x_variable", p, rest @ ..] => {
                let panel = self.panel(p)?;
                if panel.kind != "linear" {
                    return Err("parametric axes require a linear panel".into());
                }
                let key = match rest {
                    [] | [""] => None,
                    [name] => {
                        let w = if s.waves.contains_key(*name) {
                            (*name).into()
                        } else {
                            panel
                                .lines
                                .iter()
                                .map(|l| s.find(&s.files[&s.waves[&self.lines[l].wave].file], name))
                                .find(|w| w != super::NULL)
                                .ok_or("unknown horizontal signal")?
                        };
                        let wave = s.wave(&w)?;
                        if wave.width > 1
                            || panel.lines.iter().any(|l| {
                                crate::analysis::compatible_units(
                                    &s.waves[&self.lines[l].wave].unit,
                                    &wave.unit,
                                )
                                .is_none()
                            })
                        {
                            return Err("incompatible parametric signal axes".into());
                        }
                        Some(w)
                    }
                    _ => return Err("expected a horizontal signal".into()),
                };
                let model = self.panels.get_mut(*p).unwrap();
                model.xwave = key;
                model.axes[0].visible = None;
                empty()
            }
            ["sx_add_label", p, text, x, y, opts @ ..] => {
                self.panel(p)?;
                let (mut c, mut vertical, mut anchor, mut large, mut border, mut space) =
                    (gold(), false, false, false, true, "data");
                for &opt in opts {
                    match opt.split_once('=') {
                        Some(("color", v)) => c = color(v)?,
                        Some(("orient", v @ ("vert" | "horz"))) => vertical = v == "vert",
                        Some(("anchor", v @ ("on" | "off"))) => anchor = v == "on",
                        Some(("font", v @ ("large" | "small"))) => large = v == "large",
                        Some(("border", v @ ("off" | "on"))) => border = v == "on",
                        Some(("coordinate", "screen")) => space = "screen",
                        _ => return Err(format!("invalid label option {opt}")),
                    }
                }
                self.put_note(
                    p,
                    Note::Text {
                        text: (*text).into(),
                        x: number(x)?,
                        y: number(y)?,
                        color: c,
                        vertical,
                        anchor,
                        large,
                        border,
                        space: space.into(),
                    },
                )
            }
            ["sx_set_label_color", id, c] => {
                let val = color(c)?;
                for p in self.panels.values_mut() {
                    if let Some((_, Note::Text { color, .. })) =
                        p.notes.iter_mut().find(|(k, _)| k == id)
                    {
                        *color = val;
                        return empty();
                    }
                }
                Err("unknown label".into())
            }
            ["sx_clear_label", id] => {
                for p in self.panels.values_mut() {
                    if let Some(at) = p
                        .notes
                        .iter()
                        .position(|(k, n)| k == id && matches!(n, Note::Text { .. }))
                    {
                        p.notes.remove(at);
                        return empty();
                    }
                }
                Err("unknown label".into())
            }
            ["sx_clear_all_labels", v] => {
                let ids = self.view(v)?.panels.clone();
                for p in ids {
                    self.panels
                        .get_mut(&p)
                        .unwrap()
                        .notes
                        .retain(|(_, n)| !matches!(n, Note::Text { .. }));
                }
                empty()
            }
            ["sx_add_h_cursor", p, name, y, opts @ ..] => {
                let panel = self.panel(p)?;
                if opts
                    .iter()
                    .any(|o| !matches!(*o, "label" | "lock" | "signame" | "filename"))
                {
                    return Err("unknown horizontal cursor option".into());
                }
                let waves: Vec<_> = panel
                    .lines
                    .iter()
                    .filter_map(|l| {
                        let k = &self.lines[l].wave;
                        let w = &s.waves[k];
                        (k == name || crate::ace::tcl::glob(name, &w.name)).then(|| w.name.clone())
                    })
                    .collect();
                if waves.is_empty() {
                    return Err("no matching lines".into());
                }
                let x = self.limits(s, panel, 0, false)[0];
                self.put_note(
                    p,
                    Note::Hcursor {
                        x,
                        y: number(y)?,
                        color: gold(),
                        waves,
                        labels: opts.contains(&"label"),
                        locked: opts.contains(&"lock"),
                        signame: opts.contains(&"signame"),
                        filename: opts.contains(&"filename"),
                    },
                )?;
                empty()
            }
            ["sx_set_line_parm", l, "-show_point", v @ ("on" | "off" | "true" | "false")] => {
                self.lines.get_mut(*l).ok_or("unknown line")?.points = matches!(*v, "on" | "true");
                empty()
            }
            ["sx_highlight_line", l] => {
                self.lines.get_mut(*l).ok_or("unknown line")?.highlighted = true;
                empty()
            }
            ["sx_highlight_line", "clear", l] => {
                self.lines.get_mut(*l).ok_or("unknown line")?.highlighted = false;
                empty()
            }
            _ => Err("invalid graphical annotation arguments".into()),
        }
    }
}
