//! ACE graphical objects. Script and canvas actions share handles and the same model.
mod advanced;
mod desktop_cmds;
mod eye_view;
mod notes;
mod panel_tools;
mod readout;
pub(super) use readout::engineering;
mod rf;
mod scene;
mod sx;
mod workflow;
use super::{formula::general, list, next_in, number, Answer, State, NULL};
use std::collections::BTreeMap;

pub(super) const COMMANDS: &[&str] = &[
    "sx_expand_bus",
    "sx_config_eye",
    "sx_get_eye_cursor_height",
    "sx_get_eye_cursor_width",
    "sx_export_hist_meas",
    "wvs_chart_eye_mask",
    "sx_add_cursor_pair",
    "sx_cursor_value",
    "sx_get_plot_lines",
    "sx_append_spec_line",
    "sx_set_wv_testbench",
    "sx_set_wv_userinfo",
    "wvs_chart_resolve_wave",
    "wvs_chart_write_image",
    "wvs_chart_scene",
    "wvs_chart_right_axis",
    "wvs_chart_library",
    "wvs_chart_library_version",
    "wvs_chart_version",
    "wvs_chart_points",
    "wvs_chart_select",
    "wvs_chart_autoscale",
    "sx_get_active_wv",
    "sx_add_wv",
    "sx_next_wv",
    "sx_delete_wv",
    "sx_wv_name",
    "sx_set_wv_title",
    "sx_set_wv_mode",
    "sx_clear_wv",
    "sx_wv_dsel",
    "sx_update_wv",
    "sx_current_panel",
    "sx_new_panel",
    "sx_append_panel",
    "sx_pick_panel",
    "sx_select_panel",
    "sx_first_panel",
    "sx_next_panel",
    "sx_get_last_panel",
    "sx_get_sel_panel",
    "sx_get_wv_of_panel",
    "sx_get_panel_type",
    "sx_set_panel_title",
    "sx_delete_panel",
    "sx_get_panel_of_line",
    "sx_append_line",
    "sx_set_line_yview",
    "wvs_chart_plane",
    "wvs_chart_rf_zoom",
    "sx_gmeas_phase_m",
    "sx_gmeas_gain_m",
    "sx_gmeas_nyfreq",
    "sx_gmeas_naturalfreq",
    "sx_gmeas_quality",
    "sx_gmeas_dampratio",
    "sx_first_line",
    "sx_next_line",
    "sx_delete_line",
    "sx_get_wave",
    "sx_get_line_str",
    "sx_get_line_color",
    "sx_set_line_color",
    "sx_set_line_width",
    "sx_set_line_style",
    "sx_set_line_alias",
    "sx_reset_line_alias",
    "sx_get_x_range",
    "sx_get_y_range",
    "sx_get_x_full_range",
    "sx_get_y_full_range",
    "sx_set_x_range",
    "sx_set_x_ranges",
    "sx_set_y_range",
    "sx_set_y_ranges",
    "sx_set_x_full_range",
    "sx_set_y_full_range",
    "sx_add_cursor",
    "sx_set_cursor_value",
    "sx_delete_cursors",
    "sx_add_monitor",
    "sx_delete_monitor",
    "sx_gmeas_lowpass",
    "sx_gmeas_highpass",
    "sx_gmeas_bandpass",
    "sx_gmeas_stopband",
    "sx_gmeas_delay",
    "sx_gmeas_length",
    "sx_gmeas_diff",
    "sx_gmeas_ydiff",
    "sx_gmeas_vs_x",
    "sx_gmeas_vs_parm",
    "sx_query_gmeas",
    "sx_first_gmeas",
    "sx_next_gmeas",
    "sx_gmeas_delete",
    "sx_gmeas_min",
    "sx_gmeas_max",
    "sx_gmeas_average",
    "sx_gmeas_mean",
    "sx_gmeas_stddev",
    "sx_gmeas_rms",
    "sx_gmeas_peak2peak",
    "sx_gmeas_xatmin",
    "sx_gmeas_xatmax",
    "sx_gmeas_acrms",
    "sx_gmeas_baseline",
    "sx_gmeas_topline",
    "sx_gmeas_amplitude",
    "sx_gmeas_yrange",
    "sx_gmeas_mean3stddev",
    "sx_gmeas_mean_3stddev",
    "sx_gmeas_data",
    "sx_gmeas_slope",
    "sx_gmeas_freq",
    "sx_gmeas_width",
    "sx_gmeas_risefall",
    "sx_gmeas_slewrate",
    "sx_xaxis_attribute",
    "sx_yaxis_attribute",
    "sx_set_panel_parm",
    "sx_undo",
    "sx_set_panel_x_type",
    "sx_set_panel_y_type",
    "sx_toggle_right_axis",
    "sx_set_y2axis_label",
    "sx_gmeas_fvst",
    "sx_gmeas_jitter",
    "sx_gmeas_ip2",
    "sx_gmeas_ipn",
    "sx_gmeas_ip3_sfdr",
    "sx_gmeas_dbcp",
    "sx_gmeas_p1db",
    "sx_gmeas_settletime",
    "sx_gmeas_cpk",
    "sx_gmeas_yield",
    "sx_gmeas_dpu",
    "sx_gmeas_overshoot",
    "sx_gmeas_undershoot",
    "sx_gmeas_duty",
    "sx_display_eye",
    "sx_get_eye",
    "sx_add_eye_hcursor",
    "sx_set_eye_hcursor_level",
    "sx_get_eye_hcursor_vm",
    "sx_set_x_variable",
    "sx_add_label",
    "sx_clear_label",
    "sx_clear_all_labels",
    "sx_set_label_color",
    "sx_add_h_cursor",
    "sx_set_line_parm",
    "sx_highlight_line",
    "sx_xaxis_label",
    "sx_signal_add_mode",
    "sx_display_wave",
    "sx_display",
    "sx_save_session",
    "sx_load_session",
    "sx_set_xaxis_label",
    "sx_set_yaxis_label",
];
const PALETTE: [[u8; 3]; 8] = [
    [0, 255, 0],
    [255, 255, 0],
    [0, 255, 255],
    [255, 0, 0],
    [255, 0, 255],
    [170, 170, 255],
    [255, 165, 0],
    [189, 189, 189],
];
#[derive(Default)]
struct View {
    userinfo: String,
    testbench: String,
    name: String,
    title: String,
    mode: String,
    next_color: usize,
    panels: Vec<String>,
    focus: String,
    selected: String,
}
#[derive(Default)]
struct Axis {
    scale: String,
    grid: String,
    label: String,
    full: Option<[f64; 2]>,
    visible: Option<[f64; 2]>,
}
struct Panel {
    rf: Option<crate::session::RfView>,
    complex: Option<String>,
    view: String,
    kind: String,
    pos: [usize; 2],
    title: String,
    lines: Vec<String>,
    axes: [Axis; 2],
    xwave: Option<String>,
    eye: Option<String>,
    alt_xlabel: String,
    notes: Vec<(String, notes::Note)>,
    right_axis: bool,
    right_label: String,
    bins: usize,
    width: Option<f64>,
}
struct Line {
    projection: Option<String>,
    panel: String,
    wave: String,
    color: [u8; 3],
    style: u8,
    thick: bool,
    highlighted: bool,
    points: bool,
}
struct Measure {
    panel: String,
    line: String,
    op: String,
    options: Vec<String>,
}
struct Monitor {
    parent: String,
    op: String,
    zoom: bool,
}
pub(super) struct Graph {
    seq: u64,
    version: u64,
    history: Vec<(String, [Option<[f64; 2]>; 2])>,
    cycle_counts: BTreeMap<(String, String), usize>,
    view_count: usize,
    active: String,
    overlap: bool,
    order: Vec<String>,
    views: BTreeMap<String, View>,
    panels: BTreeMap<String, Panel>,
    lines: BTreeMap<String, Line>,
    markers: BTreeMap<String, (String, f64)>,
    monitors: BTreeMap<String, Monitor>,
    measures: BTreeMap<String, Measure>,
    measure_order: Vec<String>,
    indices: BTreeMap<String, (usize, crate::render::TraceIndex)>,
}
fn empty() -> Answer {
    Ok(String::new())
}
fn id(s: &str) -> String {
    if s.is_empty() {
        NULL.into()
    } else {
        s.into()
    }
}
fn position(raw: &str) -> Result<[usize; 2], String> {
    let (r, c) = raw.split_once(':').ok_or("expected row:column")?;
    let parse = |s: &str| {
        s.parse::<usize>()
            .ok()
            .filter(|v| (1..=4096).contains(v))
            .ok_or("invalid panel position")
    };
    Ok([parse(r)?, parse(c)?])
}
fn rgb(raw: &str) -> Result<[u8; 3], String> {
    let (s, radix) = raw.strip_prefix('#').map_or((raw, 10), |s| (s, 16));
    s.split(':')
        .map(|v| u8::from_str_radix(v, radix).map_err(|_| "invalid RGB component".to_owned()))
        .collect::<Result<Vec<_>, _>>()?
        .try_into()
        .map_err(|_| "expected three RGB components".into())
}
impl Graph {
    pub(super) fn data_reloaded(&mut self, changed: &std::collections::HashSet<String>) {
        self.indices.retain(|wave, _| !changed.contains(wave));
        self.version += 1;
    }
    pub(super) fn new() -> Self {
        let mut g = Self {
            seq: 0,
            version: 0,
            history: vec![],
            view_count: 0,
            cycle_counts: BTreeMap::new(),
            active: String::new(),
            overlap: false,
            order: vec![],
            views: BTreeMap::new(),
            panels: BTreeMap::new(),
            lines: BTreeMap::new(),
            markers: BTreeMap::new(),
            monitors: BTreeMap::new(),
            measures: BTreeMap::new(),
            measure_order: vec![],
            indices: BTreeMap::new(),
        };
        g.add_view();
        g
    }
    fn handle(&mut self, kind: &str) -> String {
        self.seq += 1;
        format!("chart_{kind}_{}", self.seq)
    }
    fn add_view(&mut self) -> String {
        self.view_count += 1;
        let key = self.handle("view");
        self.views.insert(
            key.clone(),
            View {
                name: format!("waveview {}", self.view_count),
                mode: "rowcolumn".into(),
                ..View::default()
            },
        );
        self.order.push(key.clone());
        self.active = key.clone();
        key
    }
    fn view(&self, k: &str) -> Result<&View, String> {
        self.views.get(k).ok_or_else(|| format!("unknown view {k}"))
    }
    fn panel(&self, k: &str) -> Result<&Panel, String> {
        self.panels
            .get(k)
            .ok_or_else(|| format!("unknown panel {k}"))
    }
    pub(super) fn has_line(&self, k: &str) -> bool {
        self.lines.contains_key(k)
    }
    fn line(&self, k: &str) -> Result<&Line, String> {
        self.lines.get(k).ok_or_else(|| format!("unknown line {k}"))
    }
    fn pick(&self, v: &str, pos: [usize; 2]) -> Answer {
        Ok(self
            .view(v)?
            .panels
            .iter()
            .find(|p| self.panels[*p].pos == pos)
            .cloned()
            .unwrap_or_else(|| NULL.into()))
    }
    fn add_panel(&mut self, v: &str, kind: &str, pos: Option<[usize; 2]>) -> Answer {
        if !matches!(
            kind,
            "linear" | "logic" | "histogram" | "eyediag" | "polar" | "smith"
        ) {
            return Err(format!("unsupported panel type {kind}"));
        }
        let panels = &self.view(v)?.panels;
        let pos = pos.unwrap_or_else(|| {
            [
                panels
                    .iter()
                    .map(|p| self.panels[p].pos[0])
                    .max()
                    .unwrap_or(0)
                    + 1,
                1,
            ]
        });
        if self.pick(v, pos)? != NULL {
            return Err("panel position already occupied".into());
        }
        let k = self.handle("panel");
        self.panels.insert(
            k.clone(),
            Panel {
                view: v.into(),
                kind: kind.into(),
                rf: rf::new_view(kind),
                complex: None,
                pos,
                title: String::new(),
                lines: vec![],
                axes: Default::default(),
                xwave: None,
                eye: None,
                alt_xlabel: String::new(),
                notes: vec![],
                right_axis: false,
                right_label: String::new(),
                bins: 32,
                width: None,
            },
        );
        let view = self.views.get_mut(v).unwrap();
        view.panels.push(k.clone());
        view.focus = k.clone();
        Ok(k)
    }
    fn add_line(&mut self, s: &State, p: &str, w: &str) -> Answer {
        let wave = s.wave(w)?;
        let panel = self.panel(p)?;
        if let Some(l) = panel.lines.first() {
            let first = s.wave(&self.lines[l].wave)?;
            if crate::analysis::compatible_units(&first.unit, &wave.unit).is_none() {
                return Err("incompatible signal axes".into());
            }
        }
        if matches!(panel.kind.as_str(), "histogram" | "eyediag") && wave.width > 1 {
            return Err("an analog or single-bit signal is required".into());
        }
        let projection = if rf::parts(s, wave).is_some() {
            panel.complex.clone().or_else(|| Some("mag".into()))
        } else if panel.rf.is_some() {
            return Err("Polar/Smith requires a complex wave".into());
        } else {
            None
        };
        let v = panel.view.clone();
        let view = self.views.get_mut(&v).unwrap();
        let color = PALETTE[view.next_color % PALETTE.len()];
        view.next_color += 1;
        let k = self.handle("line");
        self.lines.insert(
            k.clone(),
            Line {
                panel: p.into(),
                wave: w.into(),
                projection,
                color,
                style: 0,
                thick: false,
                highlighted: false,
                points: false,
            },
        );
        self.panels.get_mut(p).unwrap().lines.push(k.clone());
        Ok(k)
    }
    fn delete_line(&mut self, l: &str) -> Answer {
        let line = self.lines.remove(l).ok_or("unknown line")?;
        self.panels
            .get_mut(&line.panel)
            .unwrap()
            .lines
            .retain(|k| k != l);
        self.measures.retain(|_, v| {
            v.line != l
                && !v
                    .options
                    .windows(2)
                    .any(|p| p[0] == "-refline" && p[1] == l)
        });
        self.measure_order.retain(|m| self.measures.contains_key(m));
        if !self.lines.values().any(|v| v.wave == line.wave) {
            self.indices.remove(&line.wave);
        }
        empty()
    }
    fn delete_panel(&mut self, p: &str) -> Answer {
        for l in self.panel(p)?.lines.clone() {
            self.delete_line(&l)?;
        }
        let panel = self.panels.remove(p).unwrap();
        let view = self.views.get_mut(&panel.view).unwrap();
        view.panels.retain(|k| k != p);
        if view.focus == p {
            view.focus = view.panels.last().cloned().unwrap_or_default()
        }
        if view.selected == p {
            view.selected.clear()
        }
        self.markers.retain(|_, (parent, _)| parent != p);
        self.monitors.retain(|_, m| m.parent != p);
        empty()
    }
    pub(super) fn detach_waves(&mut self, waves: &[String]) {
        let lines: Vec<_> = self
            .lines
            .iter()
            .filter(|(_, l)| waves.contains(&l.wave))
            .map(|(k, _)| k.clone())
            .collect();
        for l in lines {
            let _ = self.delete_line(&l);
        }
        for p in self.panels.values_mut() {
            if p.xwave.as_ref().is_some_and(|w| waves.contains(w)) {
                p.xwave = None;
            }
            if p.lines.is_empty() {
                p.eye = None;
            }
        }
        self.version += 1;
    }
    fn object(&self, k: &str) -> bool {
        self.views.contains_key(k)
            || self.panels.contains_key(k)
            || self.lines.contains_key(k)
            || self.markers.contains_key(k)
            || self.monitors.contains_key(k)
            || self
                .panels
                .values()
                .any(|p| p.notes.iter().any(|(id, _)| id == k))
            || self.measures.contains_key(k)
    }
    pub(super) fn dispatch(&mut self, s: &mut State, a: &[&str]) -> Option<Answer> {
        let cmd = *a.first()?;
        match a {
            ["sx_get_name" | "sx_get_wave_alias", l] if self.lines.contains_key(*l) => {
                return Some(s.wave(&self.lines[*l].wave).map(|w| {
                    if cmd == "sx_get_name" {
                        w.name.clone()
                    } else {
                        w.alias.clone()
                    }
                }));
            }
            ["sx_is_obj", k] if self.object(k) => return Some(Ok("1".into())),
            ["sx_load_signal", name] => {
                // The Rust readers load samples eagerly. Matching zero names for a glob is valid.
                let matched = s.resolve_waves(name);
                return Some(match matched {
                    Ok(_) => Ok("1".into()),
                    Err(_) if name.contains(['*', '?', '[']) => Ok("1".into()),
                    Err(e) => Err(e),
                });
            }
            ["sx_current_wv" | "sx_new_wv" | "sx_first_wv", ..] => {}
            [n, ..] if COMMANDS.contains(n) => {}
            _ => {
                if matches!(
                    cmd,
                    "sx_open_sim_file_read"
                        | "sx_open_wdf"
                        | "sx_close_wdf"
                        | "sx_close_sim_file"
                        | "sx_close_all_wdf"
                        | "sx_append_real"
                        | "sx_append_vector"
                        | "sx_append_data"
                        | "sx_append_complex"
                        | "sx_set_wave_alias"
                        | "sx_create_signal"
                        | "sx_add_wave"
                        | "sx_equation"
                        | "::waveformstudio::equation"
                ) {
                    self.version = self.version.wrapping_add(1);
                }
                return None;
            }
        }
        if !cmd.starts_with("wvs_chart_")
            && !cmd.starts_with("sx_get_")
            && !cmd.starts_with("sx_first_")
            && !cmd.starts_with("sx_next_")
        {
            self.version = self.version.wrapping_add(1);
        }
        Some(self.command(s, a))
    }
    fn command(&mut self, s: &mut State, a: &[&str]) -> Answer {
        let cmd = a[0];
        match a {
            ["sx_expand_bus"
            | "sx_config_eye"
            | "sx_get_eye_cursor_height"
            | "sx_get_eye_cursor_width"
            | "sx_export_hist_meas"
            | "wvs_chart_eye_mask", ..] => self.panel_tools(s, a),
            ["sx_add_cursor_pair"
            | "sx_cursor_value"
            | "sx_get_plot_lines"
            | "sx_append_spec_line"
            | "sx_set_wv_testbench"
            | "sx_set_wv_userinfo"
            | "wvs_chart_resolve_wave"
            | "wvs_chart_write_image", ..] => self.desktop_command(s, a),
            ["sx_display_eye"
            | "sx_get_eye"
            | "sx_add_eye_hcursor"
            | "sx_set_eye_hcursor_level"
            | "sx_get_eye_hcursor_vm", ..] => self.eye_view(s, a),
            ["sx_set_x_variable"
            | "sx_add_label"
            | "sx_clear_label"
            | "sx_clear_all_labels"
            | "sx_set_label_color"
            | "sx_add_h_cursor"
            | "sx_set_line_parm"
            | "sx_highlight_line"
            | "sx_xaxis_label", ..] => self.annotation_command(s, a),
            ["sx_set_panel_x_type" | "sx_set_panel_y_type", p, mode] => {
                self.set_scale(s, p, usize::from(cmd.contains("_y")), mode)
            }
            ["sx_toggle_right_axis", p, val @ ("show" | "hide")] => {
                self.panels.get_mut(*p).ok_or("unknown panel")?.right_axis = *val == "show";
                empty()
            }
            ["sx_set_y2axis_label", p, rest @ ..] => {
                let panel = self.panels.get_mut(*p).ok_or("unknown panel")?;
                if let [label] = rest {
                    panel.right_label = (*label).into()
                } else if !rest.is_empty() {
                    return Err("expected one right axis label".into());
                }
                Ok(panel.right_label.clone())
            }
            ["wvs_chart_right_axis", p] => {
                let model = self.panel(p)?;
                if model.right_axis {
                    let [lo, hi] = self.right_range(s, model);
                    Ok(list([
                        lo.to_string(),
                        hi.to_string(),
                        model.right_label.clone(),
                    ]))
                } else {
                    empty()
                }
            }
            ["sx_undo"] => {
                while let Some((p, b)) = self.history.pop() {
                    if let Some(model) = self.panels.get_mut(&p) {
                        for (ax, bounds) in model.axes.iter_mut().zip(b) {
                            ax.visible = bounds;
                        }
                        break;
                    }
                }
                empty()
            }
            ["wvs_chart_version"] => Ok(self.version.to_string()),
            ["wvs_chart_library_version"] => Ok(format!("{} {}", s.seq, s.order.len())),
            ["wvs_chart_library"] => Ok(list(
                s.order
                    .iter()
                    .flat_map(|f| s.files[f].waves.iter())
                    .map(|w| list([w.as_str(), s.waves[w].name.as_str()])),
            )),
            ["wvs_chart_scene"] => self.scene(s),
            ["wvs_chart_points", l, w] => {
                self.points(s, l, w.parse().map_err(|_| "invalid canvas width")?)
            }
            ["wvs_chart_select", v] => {
                self.view(v)?;
                if self.active != *v {
                    self.active = (*v).into();
                    self.version += 1;
                }
                empty()
            }
            ["wvs_chart_autoscale", p] => {
                let panel = self.panels.get_mut(*p).ok_or("unknown panel")?;
                for a in &mut panel.axes {
                    a.visible = None;
                }
                if let Some(rf) = &mut panel.rf {
                    rf.radius = None;
                }
                self.version += 1;
                empty()
            }
            ["sx_current_wv" | "sx_get_active_wv"] => Ok(id(&self.active)),
            ["sx_current_wv" | "sx_update_wv", v] => {
                self.view(v)?;
                self.active = (*v).into();
                if cmd == "sx_update_wv" {
                    empty()
                } else {
                    Ok((*v).into())
                }
            }
            ["sx_new_wv" | "sx_add_wv"] => Ok(self.add_view()),
            ["sx_first_wv"] => Ok(self.order.first().map_or(NULL, String::as_str).into()),
            ["sx_next_wv", v] => Ok(next_in(&self.order, v).into()),
            ["sx_wv_name", v] => Ok(self.view(v)?.name.clone()),
            ["sx_wv_name", v, n] => {
                self.views.get_mut(*v).ok_or("unknown view")?.name = (*n).into();
                Ok((*n).into())
            }
            ["sx_set_wv_title", v, n] => {
                self.views.get_mut(*v).ok_or("unknown view")?.title = (*n).into();
                empty()
            }
            ["sx_set_wv_mode", v, m]
                if matches!(*m, "row" | "column" | "tile" | "stack" | "rowcolumn") =>
            {
                self.views.get_mut(*v).ok_or("unknown view")?.mode = (*m).into();
                empty()
            }
            ["sx_clear_wv"] => {
                for p in self.view(&self.active)?.panels.clone() {
                    self.delete_panel(&p)?;
                }
                empty()
            }
            ["sx_delete_wv", v] => {
                for p in self.view(v)?.panels.clone() {
                    self.delete_panel(&p)?;
                }
                self.views.remove(*v);
                self.monitors.retain(|_, m| m.parent != *v);
                self.order.retain(|k| k != v);
                if self.active == *v {
                    self.active = self.order.first().cloned().unwrap_or_default();
                }
                empty()
            }
            ["sx_new_panel", args @ ..] => self.panel_args(&self.active.clone(), args),
            ["sx_append_panel", v, args @ ..] => self.panel_args(v, args),
            ["sx_current_panel"] => Ok(self
                .views
                .get(&self.active)
                .map_or_else(|| NULL.into(), |v| id(&v.focus))),
            ["sx_current_panel", p] => {
                let v = self.panel(p)?.view.clone();
                self.views.get_mut(&v).unwrap().focus = (*p).into();
                self.active = v;
                Ok((*p).into())
            }
            ["sx_first_panel" | "sx_get_last_panel", v] => {
                let panels = &self.view(v)?.panels;
                Ok((if cmd == "sx_first_panel" {
                    panels.first()
                } else {
                    panels.last()
                })
                .map_or(NULL, String::as_str)
                .into())
            }
            ["sx_next_panel", p] => Ok(next_in(&self.views[&self.panel(p)?.view].panels, p).into()),
            ["sx_pick_panel" | "sx_select_panel", v, pos] => {
                let p = self.pick(v, position(pos)?)?;
                if p != NULL && cmd == "sx_select_panel" {
                    let view = self.views.get_mut(*v).unwrap();
                    view.focus = p.clone();
                    view.selected = p.clone();
                    self.active = (*v).into();
                }
                Ok(p)
            }
            ["sx_wv_dsel", v] => {
                self.views
                    .get_mut(*v)
                    .ok_or("unknown view")?
                    .selected
                    .clear();
                empty()
            }
            ["sx_get_sel_panel", v] => Ok(id(&self.view(v)?.selected)),
            ["sx_get_wv_of_panel", p] => Ok(self.panel(p)?.view.clone()),
            ["sx_get_panel_type", p] => Ok(self.panel(p)?.kind.clone()),
            ["sx_set_panel_title", p, title] => {
                self.panels.get_mut(*p).ok_or("unknown panel")?.title = (*title).into();
                Ok((*title).into())
            }
            ["sx_delete_panel", p] => self.delete_panel(p),
            ["sx_set_line_yview", l, mode] => self.set_projection(s, l, mode),
            ["wvs_chart_plane", p] => self.plane_grid(s, p),
            ["wvs_chart_rf_zoom", id, factor] => {
                let p = self.panel(id)?;
                if p.rf.is_none() {
                    return Err("expected a Polar/Smith panel".into());
                }
                let factor = number(factor)?;
                let radius = self.plane_radius(s, p) * factor;
                if !radius.is_finite() || radius <= 0.0 {
                    return Err("invalid radius".into());
                }
                self.panels
                    .get_mut(*id)
                    .unwrap()
                    .rf
                    .as_mut()
                    .unwrap()
                    .radius = Some(radius);
                empty()
            }
            ["sx_append_line", p, w] => self.add_line(s, p, w),
            ["sx_first_line", p] => Ok(self
                .panel(p)?
                .lines
                .first()
                .map_or(NULL, String::as_str)
                .into()),
            ["sx_next_line", l] => Ok(next_in(&self.panels[&self.line(l)?.panel].lines, l).into()),
            ["sx_get_panel_of_line", l] => Ok(self.line(l)?.panel.clone()),
            ["sx_get_wave", l] => Ok(self.line(l)?.wave.clone()),
            ["sx_delete_line", l] => self.delete_line(l),
            ["sx_set_line_color", l, c] => {
                self.lines.get_mut(*l).ok_or("unknown line")?.color = rgb(c)?;
                empty()
            }
            ["sx_get_line_color", l, args @ ..] => {
                let [r, g, b] = self.line(l)?.color;
                match args {
                    [] | ["-dec"] => Ok(format!("{r}:{g}:{b}")),
                    ["-hex"] => Ok(format!("#{r:X}:{g:X}:{b:X}")),
                    _ => Err("expected -hex or -dec".into()),
                }
            }
            ["sx_set_line_width", l, w] if matches!(*w, "thin" | "thick") => {
                self.lines.get_mut(*l).ok_or("unknown line")?.thick = *w == "thick";
                empty()
            }
            ["sx_set_line_style", l] => Ok(self.line(l)?.style.to_string()),
            ["sx_set_line_style", l, n] => {
                let val = n
                    .parse::<u8>()
                    .ok()
                    .filter(|n| *n <= 8)
                    .ok_or("invalid line style")?;
                self.lines.get_mut(*l).ok_or("unknown line")?.style = val;
                Ok(val.to_string())
            }
            ["sx_set_line_alias", l, name] => {
                s.waves
                    .get_mut(&self.line(l)?.wave)
                    .ok_or("unknown waveform")?
                    .alias = (*name).into();
                empty()
            }
            ["sx_reset_line_alias", l] => {
                s.waves
                    .get_mut(&self.line(l)?.wave)
                    .ok_or("unknown waveform")?
                    .alias
                    .clear();
                empty()
            }
            ["sx_get_line_str", l] => {
                let w = s.wave(&self.line(l)?.wave)?;
                let name = if w.alias.is_empty() {
                    w.name.clone()
                } else {
                    format!("[{}]", w.alias)
                };
                let base = s
                    .file(&w.file)?
                    .path
                    .file_name()
                    .unwrap_or_default()
                    .to_string_lossy();
                Ok(format!("{name} {base}"))
            }
            ["sx_add_cursor", p, x] => {
                self.panel(p)?;
                let t = number(x)?;
                let k = self.handle("cursor");
                self.markers.insert(k.clone(), ((*p).into(), t));
                Ok(k)
            }
            ["sx_set_cursor_value", k, x] => {
                self.markers.get_mut(*k).ok_or("unknown cursor")?.1 = number(x)?;
                empty()
            }
            ["sx_delete_cursors", k] => {
                if !self.panels.contains_key(*k) && !self.views.contains_key(*k) {
                    return Err("unknown panel or view".into());
                }
                self.markers
                    .retain(|_, (p, _)| p != k && self.panels[p].view != *k);
                empty()
            }
            ["sx_add_monitor", k, args @ ..] => {
                if !self.panels.contains_key(*k) && !self.views.contains_key(*k) {
                    return Err("unknown monitor parent".into());
                }
                let mut op = String::new();
                let mut zoom = false;
                for pair in args.chunks(2) {
                    match pair {
                        ["-atype", "MAX" | "MIN"] => op = pair[1].to_ascii_lowercase(),
                        ["-range", "FULL" | "ZOOM"] => zoom = pair[1] == "ZOOM",
                        _ => return Err("expected -atype MAX|MIN and -range FULL|ZOOM".into()),
                    }
                }
                if op.is_empty() {
                    return Err("missing monitor type".into());
                }
                let m = self.handle("monitor");
                self.monitors.insert(
                    m.clone(),
                    Monitor {
                        parent: (*k).into(),
                        op,
                        zoom,
                    },
                );
                Ok(m)
            }
            ["sx_delete_monitor", m] => {
                self.monitors.remove(*m).ok_or("unknown monitor")?;
                empty()
            }
            ["sx_first_gmeas", v] => {
                self.view(v)?;
                Ok(self
                    .view_measures(v)
                    .first()
                    .map_or(NULL, String::as_str)
                    .into())
            }
            ["sx_next_gmeas", m] => {
                let p = &self
                    .measures
                    .get(*m)
                    .ok_or("unknown graphical measurement")?
                    .panel;
                Ok(next_in(&self.view_measures(&self.panels[p].view), m).into())
            }
            ["sx_gmeas_delete", m] => {
                self.measures
                    .remove(*m)
                    .ok_or("unknown graphical measurement")?;
                self.measure_order.retain(|k| k != m);
                empty()
            }
            ["sx_gmeas_vs_x", m, opts @ ..] => self.measure_plot(s, m, None, opts),
            ["sx_gmeas_vs_parm", m, parm, opts @ ..] => self.measure_plot(s, m, Some(parm), opts),
            ["sx_query_gmeas", m] => {
                self.readout(s, self.measures.get(*m).ok_or("unknown measurement")?)
            }
            [op, l, options @ ..] if op.starts_with("sx_gmeas_") => {
                let panel = self.line(l)?.panel.clone();
                let m = Measure {
                    op: op[9..].into(),
                    panel,
                    line: (*l).into(),
                    options: options.iter().map(|v| v.to_string()).collect(),
                };
                self.readout(s, &m)?;
                let key = self.handle("measure");
                self.measure_order.push(key.clone());
                self.measures.insert(key.clone(), m);
                Ok(key)
            }
            ["sx_signal_add_mode"] => Ok(if self.overlap { "Overlap" } else { "Single" }.into()),
            ["sx_signal_add_mode", m] if matches!(*m, "single" | "overlap") => {
                self.overlap = *m == "overlap";
                empty()
            }
            ["sx_display_wave", v, w] => {
                let p = self.add_panel(
                    v,
                    if s.wave(w)?.width == 0 {
                        "linear"
                    } else {
                        "logic"
                    },
                    None,
                )?;
                self.add_line(s, &p, w)?;
                self.active = (*v).into();
                empty()
            }
            ["sx_display", w] => {
                if self.active.is_empty() {
                    self.add_view();
                }
                let mut lines = vec![];
                for k in s.resolve_waves(w)? {
                    let kind = if s.wave(&k)?.width == 0 {
                        "linear"
                    } else {
                        "logic"
                    };
                    let panel = self.views[&self.active]
                        .panels
                        .last()
                        .filter(|p| self.overlap && self.panels[*p].kind == kind)
                        .cloned();
                    let p = match panel {
                        Some(p) => p,
                        None => self.add_panel(&self.active.clone(), kind, None)?,
                    };
                    lines.push(self.add_line(s, &p, &k)?);
                }
                Ok(list(lines))
            }
            ["sx_save_session", path, opts @ ..] if opts.is_empty() || opts == ["-relpath"] => {
                self.save(s, std::path::Path::new(path), !opts.is_empty())
            }
            ["sx_load_session", path] => self.load(s, std::path::Path::new(path)),
            _ => self.axis_command(s, a),
        }
    }
    fn panel_args(&mut self, v: &str, args: &[&str]) -> Answer {
        match args {
            [] => self.add_panel(v, "linear", None),
            [kind] => self.add_panel(v, kind, None),
            [kind, pos] => self.add_panel(v, kind, Some(position(pos)?)),
            _ => Err("expected panel type and position".into()),
        }
    }
    fn view_measures(&self, v: &str) -> Vec<String> {
        self.measure_order
            .iter()
            .filter(|k| self.panels[&self.measures[*k].panel].view == v)
            .cloned()
            .collect()
    }
    fn axis_command(&mut self, s: &State, args: &[&str]) -> Answer {
        let [cmd, p, rest @ ..] = args else {
            return Err("missing panel handle".into());
        };
        self.panel(p)?;
        if *cmd == "sx_set_panel_parm" {
            let (k, v) = match rest {
                [k, v] => (*k, *v),
                [opt] => opt.split_once('=').ok_or("expected key=value")?,
                _ => return Err("expected panel property".into()),
            };
            let panel = self.panels.get_mut(*p).unwrap();
            match (panel.kind.as_str(), k) {
                ("histogram", "bin_count" | "hist_bin") => {
                    panel.bins = v
                        .parse()
                        .ok()
                        .filter(|v| (1..=65536).contains(v))
                        .ok_or("invalid histogram bin count")?
                }
                ("eyediag", "eye_width") => {
                    let v = number(v)?;
                    if v <= 0. {
                        return Err("eye width must be positive".into());
                    }
                    panel.width = Some(v)
                }
                _ => return Err("unsupported panel parameter".into()),
            }
            return empty();
        }
        let axis = usize::from(cmd.contains("_y"));
        if cmd.contains("axis_label") {
            let ax = &mut self.panels.get_mut(*p).unwrap().axes[axis];
            if let [label] = rest {
                ax.label = (*label).into()
            } else if !rest.is_empty() {
                return Err("expected axis label".into());
            }
            return Ok(self.axis_label(s, self.panel(p)?, axis));
        }
        if cmd.ends_with("axis_attribute") {
            let [attr, values @ ..] = rest else {
                return Err("missing axis attribute".into());
            };
            if *attr == "-scale" {
                if let [mode] = values {
                    self.set_scale(s, p, axis, mode)?;
                } else if !values.is_empty() {
                    return Err("expected one scale".into());
                }
                return Ok(workflow::scale_name(&self.panel(p)?.axes[axis].scale).into());
            }
            if *attr == "-range" {
                if let [a, b] = values {
                    self.set_range(s, p, axis, false, a, b)?;
                }
                return self.range(s, p, axis, false, &[]);
            }
            let ax = &mut self.panels.get_mut(*p).unwrap().axes[axis];
            let (field, default) = match *attr {
                "-grid" => (&mut ax.grid, "on"),
                "-scale" => (&mut ax.scale, "linear"),
                "-label" => (&mut ax.label, ""),
                _ => return Err("invalid axis attribute".into()),
            };
            if let [v] = values {
                if *attr == "-grid" && !matches!(*v, "on" | "off")
                    || *attr == "-scale" && !matches!(*v, "linear" | "log" | "log10")
                {
                    return Err("unsupported axis option".into());
                }
                *field = if *v == "log10" { "log" } else { v }.to_string()
            } else if !values.is_empty() {
                return Err("wrong number of axis values".into());
            }
            return Ok(if field.is_empty() {
                default.into()
            } else {
                field.clone()
            });
        }
        if cmd.contains("_range") {
            let full = cmd.contains("full");
            if cmd.starts_with("sx_set_") {
                let [a, b] = rest else {
                    return Err("expected two limits".into());
                };
                self.set_range(s, p, axis, full, a, b)?;
                return empty();
            }
            if cmd.starts_with("sx_get_") {
                return self.range(s, p, axis, full, rest);
            }
        }
        Err(format!("unsupported graphical command or arguments: {cmd}"))
    }
    fn set_range(
        &mut self,
        s: &State,
        p: &str,
        axis: usize,
        full: bool,
        a: &str,
        b: &str,
    ) -> Answer {
        let bounds = [number(a)?, number(b)?];
        if bounds[0] >= bounds[1] {
            return Err("limits must increase".into());
        }
        let model = self.panel(p)?;
        let previous = self.limits(s, model, axis, false);
        let record = (
            p.to_string(),
            [model.axes[0].visible, model.axes[1].visible],
        );
        if self.history.last() != Some(&record) {
            if self.history.len() >= 128 {
                self.history.remove(0);
            }
            self.history.push(record);
        }
        let ax = &mut self.panels.get_mut(p).unwrap().axes[axis];
        if full {
            if axis == 0 && ax.visible.is_none() && previous[0] < previous[1] {
                ax.visible = Some(previous)
            }
            ax.full = Some(bounds);
            if axis == 1 {
                ax.visible = Some(bounds)
            }
        } else {
            ax.visible = Some(bounds)
        }
        empty()
    }
    fn range(&self, s: &State, p: &str, axis: usize, full: bool, args: &[&str]) -> Answer {
        let [a, b] = self.limits(s, self.panel(p)?, axis, full);
        let p = self.panel(p)?;
        let precision = if workflow::is_db(&p.axes[axis].scale)
            || axis == 1 && p.lines.iter().any(|l| self.lines[l].projection.is_some())
        {
            6
        } else {
            15
        };
        let a = general(a, precision);
        let b = general(b, precision);
        match args {
            [] => Ok(format!("{a} {b}")),
            ["-min"] => Ok(a),
            ["-max"] => Ok(b),
            _ => Err("expected -min or -max".into()),
        }
    }
}
