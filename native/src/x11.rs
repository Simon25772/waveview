//! Server-side Tk frontend. Only the visible pixel geometry crosses into Tk.
//! Waveform storage, reduction, cursor queries and navigation stay in Rust.
use crate::{
    io::{self, Dataset, Signal, Values},
    render::TraceIndex,
    session::{self, Axis, Derivation, Radix, RfMode, RfView, Session, SmithInput, Step, Tab},
    tools::{self, Transform},
};
use std::sync::Arc;
use std::{
    fmt::Write as _,
    io::{BufRead, BufReader, BufWriter, Write},
    path::{Path, PathBuf},
    process::{Command, Stdio},
};

mod browser;
mod grouping;
mod pwl;
mod stateye;

#[derive(Copy, Clone, Eq, PartialEq, Ord, PartialOrd)]
enum Redraw {
    None,
    Cursors,
    Plot,
}

const LEFT: f64 = 128.;
const COLORS: [&str; 8] = [
    "#61d6a7", "#ffc874", "#7ebaff", "#e897c8", "#a3dc82", "#e38c66", "#afa7f7", "#85d1e2",
];

fn text(s: &str) -> String {
    let mut output = String::with_capacity(s.len() + 2);
    output.push('"');
    for c in s.chars() {
        match c {
            '$' | '[' | ']' | '\\' | '"' => {
                output.push('\\');
                output.push(c)
            }
            '\n' => output.push_str("\\n"),
            '\r' => output.push_str("\\r"),
            _ => output.push(c),
        }
    }
    output.push('"');
    output
}

fn decode(field: &str) -> Option<String> {
    if field.len() % 2 != 0 {
        return None;
    }
    let bytes = field
        .as_bytes()
        .chunks_exact(2)
        .map(|v| Some((char::from(v[0]).to_digit(16)? * 16 + char::from(v[1]).to_digit(16)?) as u8))
        .collect::<Option<Vec<_>>>()?;
    String::from_utf8(bytes).ok()
}

#[derive(Clone, Copy, PartialEq)]
struct Viewport {
    range: [f64; 2],
    radius: Option<f64>,
}

struct Plot {
    browser_id: u64,
    source_id: u64,
    file_title: Option<String>,
    group_view: Option<crate::grouping::GroupView>,
    group_lanes: Vec<(usize, usize)>,
    hierarchy: Arc<crate::browser::Hierarchy>,
    scope: usize,
    data: Arc<Dataset>,
    path: Option<PathBuf>,
    stamp: Option<crate::browser::FileStamp>,
    derivation: Option<Derivation>,
    index: Vec<Option<TraceIndex>>,
    shown: Vec<usize>,
    full: [f64; 2],
    range: [f64; 2],
    cursors: [Option<f64>; 2],
    history: Vec<Viewport>,
    redo: Vec<Viewport>,
    rf: Option<RfView>,
    overlay: bool,
    log_x: bool,
    radix: Radix,
}
impl Plot {
    fn new(data: impl Into<Arc<Dataset>>, path: Option<PathBuf>, grouped: bool) -> Self {
        let data = data.into();
        let min = data
            .signals
            .iter()
            .filter_map(|s| s.x.first().copied())
            .fold(f64::INFINITY, f64::min);
        let max = data
            .signals
            .iter()
            .filter_map(|s| s.x.last().copied())
            .fold(f64::NEG_INFINITY, f64::max);
        let full = if !min.is_finite() {
            [0., 1.]
        } else if max > min {
            [min, max]
        } else {
            [min, min + 1.]
        };
        let hierarchy = Arc::new(if grouped {
            crate::browser::Hierarchy::grouped(&data.signals)
        } else {
            crate::browser::Hierarchy::new(&data.signals)
        });
        let stamp = path.as_deref().and_then(crate::browser::FileStamp::read);
        Self::new_view(data, path, stamp, hierarchy, full)
    }

    fn new_view(
        data: Arc<Dataset>,
        path: Option<PathBuf>,
        stamp: Option<crate::browser::FileStamp>,
        hierarchy: Arc<crate::browser::Hierarchy>,
        full: [f64; 2],
    ) -> Self {
        use std::sync::atomic::{AtomicU64, Ordering};
        static NEXT_ID: AtomicU64 = AtomicU64::new(1);
        let len = data.signals.len();
        let id = NEXT_ID.fetch_add(1, Ordering::Relaxed);
        Self {
            browser_id: id,
            source_id: id,
            file_title: None,
            group_view: None,
            group_lanes: vec![],
            hierarchy,
            scope: 0,
            data,
            stamp,
            path,
            derivation: None,
            index: (0..len).map(|_| None).collect(),
            shown: (0..len.min(4)).collect(),
            full,
            range: full,
            cursors: [None, None],
            history: Vec::new(),
            redo: Vec::new(),
            rf: None,
            overlay: false,
            log_x: false,
            radix: Radix::Binary,
        }
    }
    fn left_margin(&self, width: f64) -> f64 {
        if self.group_lanes.is_empty() {
            return LEFT;
        }
        // Reserve a separate column for source-qualified legend labels next to the Y axis.
        let longest = self
            .shown
            .iter()
            .map(|&i| self.data.signals[i].name.chars().take(45).count())
            .max()
            .unwrap_or(0);
        (longest as f64 * 7.5 + 65.).clamp(LEFT, (width * 0.44).max(LEFT))
    }
    fn viewport(&self) -> Viewport {
        Viewport {
            range: self.range,
            radius: self.rf.as_ref().and_then(|rf| rf.radius),
        }
    }
    fn restore_viewport(&mut self, view: Viewport) {
        self.range = view.range;
        if let Some(rf) = &mut self.rf {
            rf.radius = view.radius;
        }
    }
    fn change_viewport(&mut self, new: Viewport) {
        if new.range[0] < new.range[1]
            && new.range.iter().all(|v| v.is_finite())
            && self.viewport() != new
        {
            if self.history.len() == 64 {
                self.history.remove(0);
            }
            self.history.push(self.viewport());
            self.redo.clear();
            self.restore_viewport(new);
        }
    }
    fn change_range(&mut self, range: [f64; 2]) {
        self.change_viewport(Viewport {
            range,
            ..self.viewport()
        });
    }
    fn navigate_history(&mut self, back: bool) {
        let current = self.viewport();
        let (from, to) = if back {
            (&mut self.history, &mut self.redo)
        } else {
            (&mut self.redo, &mut self.history)
        };
        if let Some(previous) = from.pop() {
            to.push(current);
            self.restore_viewport(previous);
        }
    }
    fn tab(&self) -> Tab {
        Tab {
            source: self.path.clone(),
            group_view: self.group_view.clone(),
            group_lanes: if self.group_view.is_some() {
                vec![]
            } else {
                self.group_lanes.clone()
            },
            plot: self.data.name.clone(),
            shown: self
                .shown
                .iter()
                .map(|&i| self.data.signals[i].name.clone())
                .collect(),
            range: self.range,
            cursors: self.cursors,
            overlay: self.overlay,
            rf: self.rf.clone(),
            log_x: self.log_x,
            radix: self.radix,
            derivation: self.derivation.clone(),
        }
    }
}
fn read_value(s: &Signal, x: f64, radix: Radix) -> String {
    let i = s.x.partition_point(|t| *t <= x);
    if i == 0 || x > *s.x.last().unwrap() {
        return "—".into();
    }
    match &s.y {
        Values::Logic(v) => radix.format(&v[i - 1]).into_owned(),
        Values::Analog(v) => {
            let a = i - 1;
            let y = if i == s.x.len() || s.x[a] == x {
                v[a]
            } else {
                v[a] + (v[i] - v[a]) * (x - s.x[a]) / (s.x[i] - s.x[a])
            };
            format!("{y:.5e}")
        }
    }
}
/// Paint sparse logic as exact intervals. Sub-pixel activity is reduced to a transition mark.
#[allow(clippy::too_many_arguments)]
fn draw_logic(
    out: &mut String,
    s: &Signal,
    values: &io::LogicSamples,
    a: f64,
    b: f64,
    width: f64,
    left: f64,
    y: f64,
    h: f64,
    color: &str,
    axis: Axis,
    radix: Radix,
) {
    if s.x.is_empty() || values.is_empty() {
        return;
    }
    let map = |t: f64| left + width * axis.fraction(t).clamp(0., 1.);
    let hi = y + h * 0.18;
    let low = y + h * 0.82;
    let middle = (hi + low) / 2.;
    let last = s.x.partition_point(|&x| x <= b);
    let mut i = s.x.partition_point(|&x| x <= a).saturating_sub(1);
    let mut points = String::new();
    while i < last {
        let x = map(s.x[i]);
        let cutoff = axis.at((x - left + 1.) / width);
        let next = i + 1 + s.x[i + 1..last].partition_point(|&t| t < cutoff);
        let stop = map(s.x.get(next).copied().unwrap_or(b));
        let val = &values[next - 1];
        if next > i + 1 {
            writeln!(out, "stroke {color} {{{x:.1} {hi:.1} {x:.1} {low:.1}}}").unwrap();
        }
        if val == "0" || val == "1" {
            let level = if val == "0" { low } else { hi };
            write!(points, "{x:.1} {level:.1} {stop:.1} {level:.1} ").unwrap();
        } else {
            if !points.is_empty() {
                writeln!(out, "stroke {color} {{{points}}}").unwrap();
                points.clear();
            }
            let k = 2_f64.min((stop - x) / 2.);
            let line = if val == "x" { "#ed8b80" } else { color };
            writeln!(out,"stroke {line} {{{x:.1} {middle:.1} {:.1} {hi:.1} {:.1} {hi:.1} {stop:.1} {middle:.1} {:.1} {low:.1} {:.1} {low:.1} {x:.1} {middle:.1}}}",x+k,stop-k,stop-k,x+k).unwrap();
            if stop - x > 18. && h > 15. {
                let label: String = radix
                    .format(val)
                    .chars()
                    .take(((stop - x) / 8.).min(80.) as usize)
                    .collect();
                writeln!(
                    out,
                    "label {:.1} {middle:.1} {} {line}",
                    x + 3.,
                    text(&label)
                )
                .unwrap();
            }
        }
        i = next;
    }
    if !points.is_empty() {
        writeln!(out, "stroke {color} {{{points}}}").unwrap();
    }
}
fn rf_cursors(
    out: &mut String,
    chart: &crate::export::RfChart,
    unit: &str,
    cursors: [Option<f64>; 2],
) {
    writeln!(out, "$::target delete cursor").unwrap();
    let mut readings = Vec::new();
    for (j, t) in cursors.into_iter().enumerate() {
        if let Some(t) = t {
            let id = if j == 0 { "A" } else { "B" };
            let color = if j == 0 { "#f6d365" } else { "#f9a7b0" };
            for i in 0..chart.len() {
                if let Some((p, readout)) = chart.marker(i, t) {
                    if let Some((x, y)) = p {
                        writeln!(out,"$::target create oval {:.2} {:.2} {:.2} {:.2} -outline {color} -width 2 -tags cursor;$::target create text {:.2} {:.2} -text {id} -fill {color} -tags cursor",x-4.,y-4.,x+4.,y+4.,x+9.,y-6.).unwrap();
                    }
                    readings.push(format!(
                        "{id} {t:.6e} {unit}   {}   {readout}",
                        chart.label(i)
                    ));
                }
            }
        }
    }
    let info = if readings.is_empty() {
        "单击轨迹定位游标，Shift+单击放置 B，滚轮调整半径".into()
    } else {
        readings.join("    ")
    };
    writeln!(out, "showstatus {}", text(&info)).unwrap();
}

struct Viewer {
    plots: Vec<Plot>,
    show_file_titles: bool,
    groups: crate::grouping::FileGroups,
    group_browser: Option<u64>,
    directories: crate::browser::DirectoryIndex,
    startup_demo: Option<u64>,
    active: usize,
    width: f64,
    height: f64,
    comparison: Option<session::Comparison>,
    snap: bool,
    pwl: Option<pwl::Draft>,
}
impl Viewer {
    fn source_paths(&self) -> impl Iterator<Item = &Path> {
        self.plots.iter().flat_map(|p| {
            p.path.iter().map(PathBuf::as_path).chain(
                p.group_view
                    .iter()
                    .flat_map(|v| v.members.iter().map(|m| m.path.as_path())),
            )
        })
    }

    fn open(&mut self, path: &Path) -> Result<(), String> {
        if session::is_session(path) {
            let (state, datasets) = session::open(path)?;
            let mut plots = Vec::with_capacity(datasets.len());
            let mut roots = std::collections::HashMap::new();
            for (tab, ds) in state.tabs.into_iter().zip(datasets) {
                let grouped = tab.derivation.is_none()
                    && (tab.group_view.is_some() || !tab.group_lanes.is_empty());
                let mut p = Plot::new(ds, tab.source, grouped);
                p.source_id = *roots.entry(Arc::as_ptr(&p.data)).or_insert(p.source_id);
                p.shown = tab
                    .shown
                    .iter()
                    .filter_map(|name| p.data.signals.iter().position(|s| &s.name == name))
                    .collect();
                p.range = tab.range;
                p.cursors = tab.cursors;
                p.overlay = tab.overlay;
                if let Some(rf) = &tab.rf {
                    rf.resolve(&p.data)?;
                }
                p.rf = tab.rf;
                p.log_x = tab.log_x;
                p.radix = tab.radix;
                p.derivation = tab.derivation;
                p.group_view = tab.group_view;
                p.group_lanes = p
                    .group_view
                    .as_ref()
                    .map_or(tab.group_lanes, |v| v.lanes(&p.data));
                plots.push(p);
            }
            self.pwl = None;
            self.groups = state.groups;
            self.group_browser = None;
            self.plots = plots;
            self.active = state.active;
            self.comparison = state.comparison;
        } else {
            let path = path.canonicalize().map_err(|e| e.to_string())?;
            let more = session::named_datasets(io::load(&path)?);
            if more.is_empty() {
                return Err("文件没有波形数据集".into());
            }
            self.active = self.plots.len();
            self.plots.extend(
                more.into_iter()
                    .map(|d| Plot::new(d, Some(path.clone()), false)),
            );
        }
        Ok(())
    }
    fn add_derived(&mut self, base: usize, index: usize, op: Transform) -> Result<(), String> {
        let p = &self.plots[base];
        if p.group_view.is_some() {
            return Err("请选中源文件后生成派生波形".into());
        }
        let result = tools::transform(&p.data, index, op.clone())?;
        let mut recipe = p.derivation.clone().unwrap_or_else(|| Derivation {
            plot: p.data.name.clone(),
            steps: vec![],
        });
        recipe.steps.push(Step {
            signal: p.data.signals[index].name.clone(),
            op: op.clone(),
        });
        let mut plot = Plot::new(result, p.path.clone(), false);
        if matches!(op, Transform::Eye(_)) {
            plot.shown = (0..plot.data.signals.len()).collect();
            plot.overlay = true;
        }
        plot.derivation = Some(recipe);
        self.active = self.plots.len();
        self.plots.push(plot);
        Ok(())
    }
    pub(super) fn file_rows(&mut self, out: &mut String) {
        if self.plots.is_empty() {
            out.push_str("emptybrowser\n");
            return;
        }
        let browse = self.browser_index();
        let p = &self.plots[browse];
        // Several chart pages may now reference one browser dataset. Keep its
        // original position, and direct gestures on its row to the active page.
        let mut rows = std::collections::BTreeMap::new();
        for (i, plot) in self.plots.iter().enumerate() {
            if plot.group_view.is_none() || i == browse {
                rows.entry(plot.source_id).or_insert(i);
            }
        }
        rows.insert(p.source_id, browse);
        let labels = self.directories.file_labels(rows.values().map(|&i| {
            let p = &self.plots[i];
            (p.path.as_deref(), p.data.name.as_str())
        }));
        let labels: std::collections::HashMap<_, _> = rows.keys().copied().zip(labels).collect();
        let files = self
            .plots
            .iter()
            .map(|plot| {
                let Some(name) = labels.get(&plot.source_id) else {
                    return text(&plot.data.name);
                };
                let name = match plot
                    .path
                    .as_deref()
                    .and_then(|path| self.groups.number(path))
                {
                    Some(n) => format!("({n}) {name}"),
                    None => name.clone(),
                };
                if self.show_file_titles {
                    text(&format!("{name} <{}>", plot.file_title()))
                } else {
                    text(&name)
                }
            })
            .collect::<Vec<_>>()
            .join(" ");
        let displayed_rows = rows
            .values()
            .map(usize::to_string)
            .collect::<Vec<_>>()
            .join(" ");
        let roots = self
            .plots
            .iter()
            .map(|p| p.browser_id.to_string())
            .collect::<Vec<_>>()
            .join(" ");
        let mut seen = std::collections::HashMap::new();
        for &i in rows.values() {
            let p = &self.plots[i];
            if let Some(path) = &p.path {
                seen.entry(path).or_insert(p.browser_id);
            }
        }
        let sources = self
            .plots
            .iter()
            .map(|p| {
                p.path
                    .as_ref()
                    .map(|path| seen[path])
                    .unwrap_or(0)
                    .to_string()
            })
            .collect::<Vec<_>>()
            .join(" ");
        writeln!(out, "setfiletitles {};setfiles [list {files}] {{{roots}}} {{{sources}}} {{{displayed_rows}}} {} {browse}", u8::from(self.show_file_titles), self.active).unwrap();
    }
    fn lists(&mut self, out: &mut String) {
        self.file_rows(out);
        if self.plots.is_empty() {
            return;
        }
        let p = &self.plots[self.active];
        let names = p
            .data
            .signals
            .iter()
            .map(|s| text(&s.name))
            .collect::<Vec<_>>()
            .join(" ");
        let leaves = if p.data.signals.iter().all(|s| !s.name.contains(['.', '/'])) {
            String::new()
        } else {
            p.data
                .signals
                .iter()
                .map(|s| text(&p.hierarchy.leaf_name(&s.name)))
                .collect::<Vec<_>>()
                .join(" ")
        };
        let ids = p
            .shown
            .iter()
            .map(|i| i.to_string())
            .collect::<Vec<_>>()
            .join(" ");
        writeln!(
            out,
            "setnames [list {names}] [list {leaves}] {{{ids}}};set ::overlay {}",
            u8::from(p.overlay)
        )
        .unwrap();
        let browse = self.browser_index();
        if browse != self.active {
            self.group_browser_names(browse, out);
        }
        self.plots[browse].browser_tree(out);
        if let Some(rf) = &p.rf {
            let ids = rf
                .resolve(&p.data)
                .unwrap_or_default()
                .into_iter()
                .map(|(r, i)| format!("{r} {i}"))
                .collect::<Vec<_>>()
                .join(" ");
            writeln!(
                out,
                "setrf {:?} {:?} {} {} {{{ids}}}",
                rf.mode,
                rf.input,
                rf.z0,
                rf.radius.map_or_else(|| "auto".into(), |r| r.to_string())
            )
            .unwrap();
        } else {
            writeln!(out, "setrf Waveform Reflection 50 auto {{}}").unwrap();
        }
        writeln!(
            out,
            "set ::domain [list {} {}];set ::logx {};set ::radix {:?}",
            p.full[0],
            p.full[1],
            u8::from(p.log_x),
            p.radix
        )
        .unwrap();
    }
    fn draw(&mut self, out: &mut String) {
        let w = self.width;
        let h = self.height;
        let plot = &mut self.plots[self.active];
        if let Some(rf) = &plot.rf {
            match crate::export::RfChart::new(&plot.data, rf, plot.range, w, h) {
                Ok(chart) => {
                    writeln!(
                        out,
                        "beginframe {}",
                        text(&format!("{} · {}", plot.data.name, chart.title()))
                    )
                    .unwrap();
                    let line = |out: &mut String, color: &str, pts: Vec<(f64, f64)>| {
                        let mut coords = String::new();
                        for &(x, y) in &pts {
                            write!(coords, "{x:.2} {y:.2} ").unwrap();
                        }
                        if let [(x, y)] = pts.as_slice() {
                            writeln!(out, "rfdot {x:.2} {y:.2} {color}").unwrap();
                        } else {
                            writeln!(out, "stroke {color} {{{coords}}}").unwrap();
                        }
                    };
                    for points in chart.grid() {
                        line(out, "#314956", points);
                    }
                    for ((x, y), tick) in chart.ticks() {
                        writeln!(out, "label {x:.1} {y:.1} {} #adbdc7 center", text(&tick))
                            .unwrap();
                    }
                    writeln!(out, "label 8 12 {} #d5e2e9", text(&chart.title())).unwrap();
                    for i in 0..chart.len() {
                        let color = COLORS[i % COLORS.len()];
                        for points in chart.trace(i) {
                            line(out, color, points);
                        }
                        writeln!(
                            out,
                            "label 8 {} {} {color}",
                            32 + 16 * i,
                            text(&chart.label(i))
                        )
                        .unwrap();
                    }
                    writeln!(out, "endframe").unwrap();
                    rf_cursors(out, &chart, &plot.data.unit, plot.cursors);
                }
                Err(e) => {
                    writeln!(
                        out,
                        "beginframe {};endframe;showstatus {}",
                        text(&plot.data.name),
                        text(&e)
                    )
                    .unwrap();
                }
            }
            return;
        }
        let [a, b] = plot.range;
        let left = plot.left_margin(w);
        let pw = (w - left - 12.).max(2.);
        let top = 16.;
        let bottom = (h - 32.).max(top + 1.);
        let axis = Axis::new([a, b], plot.log_x);
        let mapx = |x: f64| left + axis.fraction(x) * pw;
        writeln!(out, "beginframe {}", text(&plot.data.name)).unwrap();
        let tick_text = |fraction| format!("{:.3e} {}", axis.at(fraction), plot.data.unit);
        // End labels face into the chart. Allow space for a full end label and
        // half its centered neighbour, including the exponent and axis unit.
        let chars = tick_text(0.)
            .chars()
            .count()
            .max(tick_text(1.).chars().count());
        let label_width = (chars as f64 + 1.) * 9.;
        let divisions = (pw / (1.5 * label_width + 10.)).floor().clamp(1., 6.) as usize;
        for tick in 0..=divisions {
            let fraction = tick as f64 / divisions as f64;
            let x = left + pw * fraction;
            writeln!(out, "stroke #233948 {{{x:.1} {top} {x:.1} {bottom}}}").unwrap();
            if tick == 0 && pw < 2. * label_width + 6. {
                continue;
            }
            let anchor = if tick == 0 {
                "w"
            } else if tick == divisions {
                "e"
            } else {
                "center"
            };
            writeln!(
                out,
                "label {x:.1} {:.0} {} #bacad5 {anchor}",
                bottom + 12.,
                text(&tick_text(fraction))
            )
            .unwrap();
        }
        let shown = &plot.shown;
        if shown.is_empty() {
            writeln!(
                out,
                "label {:.0} {:.0} {} #a9bdce center",
                left + pw / 2.,
                (top + bottom) / 2.,
                text("双击信号，或从浏览器拖入波形")
            )
            .unwrap();
        }
        // Compress only the visible panel IDs; hiding a whole signal leaves no empty lane.
        let mut panels = std::collections::HashMap::new();
        let layout: Vec<_> = shown
            .iter()
            .enumerate()
            .map(|(row, &i)| {
                let key = if plot.overlay {
                    plot.group_lanes.get(i).map_or(0, |&(lane, _)| lane)
                } else {
                    row
                };
                let next = panels.len();
                let (lane, count) = panels.entry(key).or_insert((next, 0usize));
                let result = (*lane, *count);
                *count += 1;
                result
            })
            .collect();
        let mut bounds = vec![(f64::INFINITY, f64::NEG_INFINITY); panels.len()];
        for (&i, &(panel, _)) in shown.iter().zip(&layout) {
            let s = &plot.data.signals[i];
            if matches!(&s.y, Values::Logic(_)) {
                continue;
            }
            let idx = plot.index[i].get_or_insert_with(|| TraceIndex::new(s));
            if let Some((lo, hi)) = idx.bounds(s) {
                let bounds = &mut bounds[panel];
                *bounds = (bounds.0.min(lo), bounds.1.max(hi));
            }
        }
        let lane = (bottom - top) / panels.len().max(1) as f64;
        for (row, &i) in shown.iter().enumerate() {
            let s = &plot.data.signals[i];
            let color = COLORS[row % COLORS.len()];
            let (panel, series) = layout[row];
            let y = top + panel as f64 * lane;
            let ty = if plot.overlay {
                y + series as f64 * 18.
            } else {
                y + lane / 2.
            };
            writeln!(out, "label 5 {ty:.1} {} {color}", text(&s.name)).unwrap();
            if let Values::Logic(v) = &s.y {
                draw_logic(out, s, v, a, b, pw, left, y, lane, color, axis, plot.radix);
                continue;
            }
            let idx = plot.index[i].as_ref().unwrap();
            let (mut lo, mut hi) = bounds[panel];
            if lo == hi {
                lo -= 0.5;
                hi += 0.5;
            }
            let mapy = |value: f64| y + lane * (0.9 - 0.8 * (value - lo) / (hi - lo));
            if hi.is_finite() && lo.is_finite() && series == 0 && (lane > 40. || plot.overlay) {
                writeln!(
                    out,
                    "label {:.1} {:.1} {} {} e;label {:.1} {:.1} {} {} e",
                    left - 4.,
                    y + lane * 0.1,
                    text(&format!("{hi:.3e}")),
                    color,
                    left - 4.,
                    y + lane * 0.9,
                    text(&format!("{lo:.3e}")),
                    color
                )
                .unwrap();
            }

            let points = if plot.log_x && a > 0. {
                idx.visible_log(s, a, b, pw as usize)
            } else {
                idx.visible(s, a, b, pw as usize)
            };
            let mut coords = String::new();
            let mut last: Option<(f64, f64)> = None;
            let flush = |coords: &mut String, out: &mut String| {
                if !coords.is_empty() {
                    writeln!(out, "stroke {color} {{{coords}}}").unwrap();
                    coords.clear();
                }
            };
            for point in points {
                if !point.y.is_finite() {
                    flush(&mut coords, out);
                    last = None;
                    continue;
                }
                if let Some((px, py)) = last {
                    let left = px.max(a);
                    let right = point.x.min(b);
                    if right >= left && point.x >= a && px <= b {
                        let interpolate = |x: f64| {
                            if point.x == px {
                                point.y
                            } else {
                                py + (point.y - py) * (x - px) / (point.x - px)
                            }
                        };
                        if coords.is_empty() {
                            write!(coords, "{:.1} {:.1} ", mapx(left), mapy(interpolate(left)))
                                .unwrap();
                        }
                        write!(
                            coords,
                            "{:.1} {:.1} ",
                            mapx(right),
                            mapy(interpolate(right))
                        )
                        .unwrap();
                    }
                }
                last = Some((point.x, point.y));
            }
            flush(&mut coords, out);
        }
        writeln!(out, "endframe").unwrap();
        self.cursors(out);
    }
    fn cursors(&self, out: &mut String) {
        let plot = &self.plots[self.active];
        if let Some(rf) = &plot.rf {
            if let Ok(chart) =
                crate::export::RfChart::new(&plot.data, rf, plot.range, self.width, self.height)
            {
                rf_cursors(out, &chart, &plot.data.unit, plot.cursors);
            }
            return;
        }
        let shown = &plot.shown;
        let [a, b] = plot.range;
        let top = 16.;
        let bottom = (self.height - 32.).max(top + 1.);
        let left = plot.left_margin(self.width);
        let pw = (self.width - left - 12.).max(2.);
        let axis = Axis::new([a, b], plot.log_x);
        let mapx = |x: f64| left + axis.fraction(x) * pw;
        writeln!(out, "$::target delete cursor").unwrap();
        let mut info = Vec::new();
        for (i, marker) in plot.cursors.iter().enumerate() {
            if let Some(x) = marker {
                if *x >= a && *x <= b {
                    let px = mapx(*x);
                    let color = if i == 0 { "#f6d365" } else { "#f9a7b0" };
                    writeln!(out,"$::target create line {px:.1} {top} {px:.1} {bottom} -fill {color} -tags cursor").unwrap();
                }
                let values = shown
                    .iter()
                    .take(3)
                    .map(|&j| {
                        let s = &plot.data.signals[j];
                        format!("{}={}", s.name, read_value(s, *x, plot.radix))
                    })
                    .collect::<Vec<_>>()
                    .join(" ");
                info.push(format!(
                    "{} {:.5e} {}  {values}",
                    if i == 0 { "A" } else { "B" },
                    x,
                    plot.data.unit
                ));
            }
        }
        if let [Some(x), Some(y)] = plot.cursors {
            info.push(format!("Δx {:.5e} {}", y - x, plot.data.unit));
        }
        if info.is_empty() {
            info.push(format!(
                "{} 路信号，显示 {} 路   ·   滚轮缩放，右键拖动平移",
                plot.data.signals.len(),
                shown.len()
            ));
        }
        writeln!(out, "showstatus {}", text(&info.join("    "))).unwrap();
    }
    fn event(
        &mut self,
        args: &[String],
        out: &mut String,
        redraw: &mut Redraw,
    ) -> Result<(), String> {
        let arg = |i: usize| {
            args.get(i)
                .map(String::as_str)
                .ok_or("missing argument".to_owned())
        };
        let num = |i| arg(i)?.parse::<f64>().map_err(|e| e.to_string());
        if self.plots.is_empty() && !matches!(arg(0)?, "ready" | "open" | "browse_file" | "draw") {
            return Err("请先打开一个波形文件".into());
        }
        match arg(0)? {
            "ready" => self.lists(out),
            "group_select" => {
                self.select_group_files(args, out)?;
                return Ok(());
            }
            "group_change" => {
                self.change_group(args, out)?;
            }
            "file_action" => {
                if !self.file_action(args, out)? {
                    return Ok(());
                }
            }
            "console" => {
                crate::ace::open_console_window(self.plots[self.active].path.as_deref())?;
            }
            "open" | "browse_file" => {
                let path = Path::new(arg(1)?);
                let first = self.plots.len();
                self.open(path)?;
                if args[0] == "browse_file" && !session::is_session(path) {
                    for plot in &mut self.plots[first..] {
                        plot.shown.clear();
                    }
                }
                self.lists(out);
            }
            "browse_scope" | "plot_scope" | "plot_signals" => {
                let file: usize = arg(1)?.parse().map_err(|_| "invalid file")?;
                if self.group_gesture(file, args, out)? {
                    *redraw = Redraw::Plot;
                    return Ok(());
                }
                let plot = self.plots.get_mut(file).ok_or("invalid file")?;
                let changed_file = self.active != file;
                if args[0] == "plot_signals" {
                    let added = args[2..]
                        .iter()
                        .map(|s| {
                            s.parse::<usize>()
                                .ok()
                                .filter(|&i| i < plot.data.signals.len())
                                .ok_or("invalid signal")
                        })
                        .collect::<Result<Vec<_>, _>>()?;
                    let mut plotted = plot
                        .shown
                        .iter()
                        .copied()
                        .collect::<std::collections::HashSet<_>>();
                    plot.shown
                        .extend(added.into_iter().filter(|i| plotted.insert(*i)));
                } else {
                    let scope: usize = arg(2)?.parse().map_err(|_| "invalid scope")?;
                    if scope >= plot.hierarchy.scopes.len() {
                        return Err("invalid scope".into());
                    }
                    plot.scope = scope;
                    if args[0] == "plot_scope" {
                        let mut plotted = plot
                            .shown
                            .iter()
                            .copied()
                            .collect::<std::collections::HashSet<_>>();
                        plot.shown.extend(
                            plot.hierarchy
                                .dragged_signals(scope)
                                .filter(|&i| plotted.insert(i)),
                        );
                    }
                }
                self.active = file;
                if changed_file {
                    self.lists(out);
                } else if args[0] == "browse_scope" {
                    plot.browser_members(out);
                    return Ok(());
                } else {
                    let ids = plot
                        .shown
                        .iter()
                        .map(usize::to_string)
                        .collect::<Vec<_>>()
                        .join(" ");
                    writeln!(out, "set ::shown {{{ids}}}; populate").unwrap();
                }
            }
            "run" => {
                let i: usize = arg(1)?.parse().map_err(|_| "invalid run")?;
                if i < self.plots.len() {
                    self.active = i;
                    self.lists(out);
                }
            }
            "stateye" => stateye::render(&self.plots, self.active, args, out)?,
            "rf" => {
                let p = &mut self.plots[self.active];
                if arg(1)? == "Waveform" {
                    p.rf = None;
                } else {
                    let mode = match arg(1)? {
                        "Polar" => RfMode::Polar,
                        "Smith" => RfMode::Smith,
                        _ => return Err("未知 RF 图类型".into()),
                    };
                    let input = match arg(2)? {
                        "Reflection" => SmithInput::Reflection,
                        "Impedance" => SmithInput::Impedance,
                        "Admittance" => SmithInput::Admittance,
                        _ => return Err("请选择反射系数、阻抗或导纳".into()),
                    };
                    let radius = if arg(4)? == "auto" || arg(4)?.is_empty() {
                        None
                    } else {
                        Some(num(4)?)
                    };
                    let mut pairs = Vec::new();
                    let ids = args.get(5..).ok_or("请选择实部和虚部")?;
                    if ids.len() % 2 != 0 {
                        return Err("复数分量不成对".into());
                    }
                    for names in ids.chunks_exact(2) {
                        let component = |v: &str| {
                            v.parse::<usize>()
                                .ok()
                                .and_then(|i| p.data.signals.get(i))
                                .map(|s| s.name.clone())
                                .ok_or("无效的复数分量")
                        };
                        pairs.push((component(&names[0])?, component(&names[1])?));
                    }
                    let view = RfView {
                        mode,
                        input,
                        z0: num(3)?,
                        radius,
                        pairs,
                    };
                    view.resolve(&p.data)?;
                    p.rf = Some(view);
                }
                p.history.clear();
                p.redo.clear();
                self.lists(out);
            }
            "draw" => {
                self.width = num(1)?.max(160.);
                self.height = num(2)?.max(60.);
            }
            "measure" => {
                let p = &self.plots[self.active];
                let index = arg(1)?.parse::<usize>().map_err(|_| "请选择信号")?;
                let range = match p.cursors {
                    [Some(a), Some(b)] if a != b => [a.min(b), a.max(b)],
                    _ => p.range,
                };
                let signal = p.data.signals.get(index).ok_or("请选择信号")?;
                let threshold = args
                    .get(2)
                    .filter(|s| !s.is_empty())
                    .map(|s| s.parse::<f64>().map_err(|_| "阈值必须为数值"))
                    .transpose()?;
                let report = crate::measurements::measure(signal, range, threshold)?;
                let rows = report
                    .rows(&p.data.unit)
                    .into_iter()
                    .map(|(name, val, unit)| {
                        let value = val.map_or_else(|| "—".to_owned(), |v| format!("{v:.6e}"));
                        format!("[list {} {} {}]", text(name), text(&value), text(&unit))
                    })
                    .collect::<Vec<_>>()
                    .join(" ");
                writeln!(
                    out,
                    "measurements {} {} [list {rows}]",
                    text(&signal.name),
                    text(&format!(
                        "{} … {} {}",
                        report.range[0], report.range[1], p.data.unit
                    ))
                )
                .unwrap();
                return Ok(());
            }
            "pwledit" => {
                if !self.pwl_event(args, out)? {
                    return Ok(());
                }
            }
            "transform" => {
                let index = arg(1)?.parse::<usize>().map_err(|_| "请选择信号")?;
                let op = match arg(2)? {
                    "eq" => Transform::Equation(arg(3)?.into()),
                    "fft" => Transform::Fft,
                    "hist" => Transform::Histogram(arg(3)?.parse().map_err(|_| "需要整数分箱数")?),
                    "eye" => Transform::Eye(num(3)?),
                    "deriv" => Transform::Derivative,
                    "integ" => Transform::Integral,
                    _ => return Err("未知分析".into()),
                };
                self.add_derived(self.active, index, op)?;
                self.lists(out);
            }
            "compare" => {
                let raw = arg(1)?;
                self.comparison = if raw == "off" {
                    None
                } else {
                    let i = raw.parse::<usize>().map_err(|_| "无效的数据页")?;
                    if i >= self.plots.len() || i == self.active {
                        return Err("请选取另一页作比较".into());
                    }
                    let linked = arg(2)? == "1";
                    if linked
                        && crate::analysis::compatible_units(
                            &self.plots[self.active].data.unit,
                            &self.plots[i].data.unit,
                        )
                        .is_none()
                    {
                        return Err("横轴单位不兼容，取消同步可分别查看".into());
                    }
                    Some(session::Comparison { tab: i, linked })
                };
            }
            "snap" => {
                self.snap = arg(1)? == "1";
                return Ok(());
            }
            "samples" => {
                let p = &self.plots[self.active];
                let index = arg(1)?.parse::<usize>().map_err(|_| "请选择信号")?;
                let s = p.data.signals.get(index).ok_or("请选择信号")?;
                let start = arg(2)?
                    .parse::<usize>()
                    .map_err(|_| "行号无效")?
                    .min(s.x.len().saturating_sub(1));
                let end = (start + 128).min(s.x.len());
                let rows = (start..end)
                    .map(|i| {
                        let y = match &s.y {
                            Values::Logic(v) => v[i].to_owned(),
                            Values::Analog(v) => v[i].to_string(),
                        };
                        format!("[list {i} {} {}]", s.x[i], text(&y))
                    })
                    .collect::<Vec<_>>()
                    .join(" ");
                writeln!(
                    out,
                    "sampletable {index} {} {} {start} {end} {} [list {rows}]",
                    text(&s.name),
                    text(&p.data.unit),
                    s.x.len()
                )
                .unwrap();
                return Ok(());
            }
            "workspace" => {
                let path = Path::new(arg(1)?);
                session::check_destination(path, self.source_paths())?;
                let runs = self
                    .plots
                    .iter()
                    .map(|p| {
                        (
                            &*p.data,
                            io::LegacyView {
                                left: p.range[0],
                                right: p.range[1],
                                cursors: p.cursors,
                                selected: p.shown.clone(),
                                overlay: p.overlay,
                                group_lanes: p.group_lanes.clone(),
                                rf: p.rf.clone(),
                                log: p.log_x,
                                radix: Some(p.radix.label().into()),
                            },
                        )
                    })
                    .collect::<Vec<_>>();
                return io::write_portable_session(path, &runs, self.active);
            }
            "save" => {
                let path = Path::new(arg(1)?);
                session::check_destination(path, self.source_paths())?;
                Session {
                    version: 1,
                    groups: self.groups.clone(),
                    comparison: self.comparison,
                    active: self.active,
                    tabs: self.plots.iter().map(Plot::tab).collect(),
                }
                .write(path)?;
                return Ok(());
            }
            "mat" | "svg" | "csv" | "raw" | "pwl" | "vcd" => {
                let path = Path::new(arg(1)?);
                session::check_destination(path, self.source_paths())?;
                let p = &self.plots[self.active];
                if matches!(arg(0)?, "raw" | "vcd" | "pwl") {
                    let single = if arg(0)? == "pwl" {
                        Some([arg(2)?.parse::<usize>().map_err(|_| "请选择信号")?])
                    } else {
                        None
                    };
                    let ids = single.as_ref().map_or(p.shown.as_slice(), |v| v.as_slice());
                    return io::write_traces(path, &p.data, ids, arg(0)?);
                }
                if arg(0)? == "mat" {
                    return session::atomic_write(path, |f| io::write_mat(f, &p.data, &p.shown));
                }
                if arg(0)? == "svg" {
                    if let Some(rf) = &p.rf {
                        return crate::export::svg_rf(path, &p.data, rf, p.range, p.cursors);
                    }
                    return crate::export::svg_view_lanes(
                        path,
                        &p.data,
                        &p.shown,
                        p.range,
                        p.cursors,
                        p.overlay,
                        p.log_x,
                        p.radix,
                        &p.group_lanes,
                    );
                }
                return session::export_csv(path, &p.data, &p.shown);
            }
            op => {
                let p = &mut self.plots[self.active];
                let [a, b] = p.range;
                let axis = Axis::new([a, b], p.log_x);
                let left = p.left_margin(self.width);
                let width = (self.width - left - 12.).max(2.);
                let loc = |pixel: f64| axis.at((pixel - left) / width);
                match op {
                    "pickrf" => {
                        let rf = p.rf.as_ref().ok_or("当前视图不是 RF 图")?;
                        let chart = crate::export::RfChart::new(
                            &p.data,
                            rf,
                            p.range,
                            self.width,
                            self.height,
                        )?;
                        p.cursors[usize::from(arg(3)? == "B")] = chart.nearest(num(1)?, num(2)?);
                    }
                    "zoom" if p.rf.is_some() => {
                        let view = p.rf.as_ref().unwrap();
                        let chart = crate::export::RfChart::new(
                            &p.data,
                            view,
                            p.range,
                            self.width,
                            self.height,
                        )?;
                        let radius = chart.radius * num(2)?;
                        if radius.is_finite() && radius > 0. {
                            p.change_viewport(Viewport {
                                range: p.range,
                                radius: Some(radius),
                            });
                            writeln!(out, "set ::rfradius {radius}").unwrap();
                        }
                    }
                    "pan" | "panstep" | "box" | "pick" if p.rf.is_some() => return Ok(()),
                    "toggle" => {
                        let i: usize = arg(1)?.parse().map_err(|_| "invalid signal")?;
                        if i >= p.data.signals.len() {
                            return Err("invalid signal".into());
                        }
                        if let Some(j) = p.shown.iter().position(|&n| n == i) {
                            p.shown.remove(j);
                        } else {
                            p.shown.push(i);
                        }
                        let ids = p
                            .shown
                            .iter()
                            .map(usize::to_string)
                            .collect::<Vec<_>>()
                            .join(" ");
                        writeln!(out, "set ::shown {{{ids}}}; refreshselected {i}").unwrap();
                    }
                    "log" => {
                        let enabled = arg(1)? == "1";
                        if enabled && p.range[0] <= 0. {
                            let first = p
                                .data
                                .signals
                                .iter()
                                .filter_map(|s| s.x.get(s.x.partition_point(|&x| x <= 0.)).copied())
                                .fold(f64::INFINITY, f64::min);
                            if first >= p.range[1] {
                                return Err("对数轴至少需要两个正横坐标".into());
                            }
                            p.change_range([first, p.range[1]]);
                        }
                        p.log_x = enabled;
                    }
                    "radix" => {
                        p.radix = match arg(1)? {
                            "Binary" => Radix::Binary,
                            "Octal" => Radix::Octal,
                            "Hex" => Radix::Hex,
                            "Unsigned" => Radix::Unsigned,
                            "Signed" => Radix::Signed,
                            _ => return Err("无效的进制".into()),
                        }
                    }
                    "move" => {
                        let id = arg(1)?.parse::<usize>().map_err(|_| "无效的信号")?;
                        let j = p
                            .shown
                            .iter()
                            .position(|&i| i == id)
                            .ok_or("该信号尚未显示")?;
                        let dest = if arg(2)? == "up" {
                            j.saturating_sub(1)
                        } else {
                            (j + 1).min(p.shown.len() - 1)
                        };
                        p.shown.swap(j, dest);
                    }
                    "fit" => {
                        p.change_viewport(Viewport {
                            range: p.full,
                            radius: None,
                        });
                        if p.rf.is_some() {
                            writeln!(out, "set ::rfradius auto").unwrap();
                        }
                    }
                    "box" => {
                        let x = loc(num(1)?);
                        let y = loc(num(2)?);
                        p.change_range([x.min(y), x.max(y)]);
                    }
                    "range" => {
                        let range = [num(1)?, num(2)?];
                        p.change_range(range);
                    }
                    "back" | "forward" => {
                        p.navigate_history(op == "back");
                        if let Some(rf) = &p.rf {
                            writeln!(
                                out,
                                "set ::rfradius {}",
                                rf.radius.map_or_else(|| "auto".into(), |v| v.to_string())
                            )
                            .unwrap();
                        }
                    }
                    "stepcursor" => {
                        let forward = arg(1)? == "next";
                        let marker = usize::from(arg(2)? == "B");
                        let selected = arg(3)?
                            .parse::<usize>()
                            .ok()
                            .filter(|i| p.shown.contains(i));
                        let Some(i) = selected.or_else(|| p.shown.first().copied()) else {
                            return Ok(());
                        };
                        let start = p.cursors[marker].unwrap_or(if forward { a } else { b });
                        if let Some(x) =
                            crate::render::adjacent_sample(&p.data.signals[i].x, start, forward)
                        {
                            p.cursors[marker] = Some(x);
                            if x < a || x > b {
                                let center = axis.fraction(x);
                                p.change_range([axis.at(center - 0.5), axis.at(center + 0.5)]);
                            } else {
                                *redraw = (*redraw).max(Redraw::Cursors);
                                return Ok(());
                            }
                        } else {
                            return Ok(());
                        }
                    }
                    "clear" => p.cursors = [None, None],
                    "overlay" => p.overlay = arg(1)? == "1",
                    "zoom" => {
                        let center = (num(1)? - left) / width;
                        let k = num(2)?;
                        p.change_range([
                            axis.at(center * (1. - k)),
                            axis.at(center + (1. - center) * k),
                        ]);
                    }
                    "pan" | "panstep" => {
                        let d = if op == "pan" {
                            num(1)? / width
                        } else {
                            match arg(1)? {
                                "left" => -0.5,
                                "right" => 0.5,
                                _ => return Err("invalid pan direction".into()),
                            }
                        };
                        p.change_range([axis.at(d), axis.at(1. + d)]);
                    }
                    "pick" => {
                        p.cursors[usize::from(arg(2)? == "B")] = Some({
                            let x = loc(num(1)?).clamp(a, b);
                            let grid = if self.snap {
                                p.shown.first().map(|&i| &p.data.signals[i].x)
                            } else {
                                None
                            };
                            grid.and_then(|g| {
                                let k = g.partition_point(|t| *t < x);
                                let lo = g.get(k.saturating_sub(1));
                                let hi = g.get(k);
                                match (lo, hi) {
                                    (Some(&l), Some(&h)) => {
                                        Some(if x - l <= h - x { l } else { h })
                                    }
                                    (Some(&l), _) => Some(l),
                                    (_, Some(&h)) => Some(h),
                                    _ => None,
                                }
                            })
                            .unwrap_or(x)
                        })
                    }
                    _ => return Err(format!("unknown control {op}")),
                }
            }
        }
        let required = if matches!(arg(0)?, "pick" | "pickrf" | "clear") {
            Redraw::Cursors
        } else {
            Redraw::Plot
        };
        *redraw = (*redraw).max(required);
        Ok(())
    }

    fn repaint(&mut self, out: &mut String, redraw: Redraw) {
        if redraw == Redraw::None {
            return;
        }
        if self.plots.is_empty() {
            out.push_str("closecompare\nset ::target .pane.chart\nbeginframe {打开波形文件}\nendframe\n.pane.chart delete cursor\nshowstatus {请打开波形文件}\nincr ::frameCount\n");
            return;
        }
        let cursor_only = redraw == Redraw::Cursors;
        let primary = self.active;
        if let Some(compare) = self
            .comparison
            .filter(|c| c.tab != primary && c.tab < self.plots.len())
        {
            if compare.linked {
                let p = &self.plots[primary];
                if let Some(k) = crate::analysis::compatible_units(
                    &p.data.unit,
                    &self.plots[compare.tab].data.unit,
                ) {
                    let range = p.range.map(|x| x * k);
                    let cursors = p.cursors.map(|x| x.map(|v| v * k));
                    self.plots[compare.tab].range = range;
                    self.plots[compare.tab].cursors = cursors;
                }
            }
            writeln!(out, "comparecanvas {:.0} {:.0}", self.width, self.height).unwrap();
            self.active = compare.tab;
            if cursor_only {
                self.cursors(out)
            } else {
                self.draw(out)
            }
            self.active = primary;
        } else {
            writeln!(out, "closecompare").unwrap();
        }
        writeln!(out, "set ::target .pane.chart").unwrap();
        if cursor_only {
            self.cursors(out)
        } else {
            self.draw(out)
        }
        writeln!(out, "incr ::frameCount").unwrap();
    }
}

pub fn run(paths: Vec<PathBuf>) -> Result<(), String> {
    let mut viewer = Viewer {
        plots: vec![],
        show_file_titles: false,
        groups: Default::default(),
        group_browser: None,
        directories: Default::default(),
        startup_demo: None,
        active: 0,
        width: 800.,
        height: 600.,
        comparison: None,
        snap: false,
        pwl: None,
    };
    for path in paths {
        viewer.open(&path)?;
    }
    if viewer.plots.is_empty() {
        viewer
            .plots
            .push(Plot::new(crate::demo::dataset(), None, false));
        viewer.startup_demo = Some(viewer.plots[0].browser_id);
    }
    let mut script = tempfile::Builder::new()
        .suffix(".tcl")
        .tempfile()
        .map_err(|e| e.to_string())?;
    script
        .write_all(include_bytes!("x11/browser.tcl"))
        .and_then(|_| script.write_all(include_bytes!("x11.tcl")))
        .map_err(|e| e.to_string())?;
    script.flush().map_err(|e| e.to_string())?;
    let wish = std::env::var_os("WAVEVIEW_WISH").unwrap_or_else(|| "wish".into());
    let mut child = Command::new(&wish)
        .arg(script.path())
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .spawn()
        .map_err(|e| format!("无法启动 Tk ({wish:?}): {e}"))?;
    let mut input = BufWriter::new(child.stdin.take().unwrap());
    let mut response = String::new();
    for line in BufReader::new(child.stdout.take().unwrap()).lines() {
        let line = line.map_err(|e| e.to_string())?;
        response.clear();
        let mut redraw = Redraw::None;
        let mut error = None;
        for message in line.split(';') {
            let Some(args) = message.split('\t').map(decode).collect::<Option<Vec<_>>>() else {
                error = Some("Invalid X11 control message".into());
                continue;
            };
            if let Err(err) = viewer.event(&args, &mut response, &mut redraw) {
                error = Some(err);
            }
        }
        viewer.repaint(&mut response, redraw);
        if let Some(err) = error {
            writeln!(response, "set ::status {}", text(&err)).unwrap();
        }
        // Every request batch, including exports and rejected controls, releases the Tk sender.
        response.push_str("requestdone\n");
        if input
            .write_all(response.as_bytes())
            .and_then(|_| input.flush())
            .is_err()
        {
            break;
        }
    }
    drop(input);
    let status = child.wait().map_err(|e| e.to_string())?;
    if status.success() {
        Ok(())
    } else {
        Err(format!("图形会话退出 ({status})"))
    }
}
