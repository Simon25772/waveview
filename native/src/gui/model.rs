use crate::{
    io::{self, Dataset, Signal, Values},
    render::TraceIndex,
    session::{self, Axis, Radix, Tab},
};
use std::{
    collections::HashMap,
    path::{Path, PathBuf},
    sync::Arc,
};

pub struct Run {
    pub data: Arc<Dataset>,
    pub derivation: Option<session::Derivation>,
    pub indexes: Vec<TraceIndex>,
    pub source: Option<PathBuf>,
    pub source_stamp: Option<crate::browser::FileStamp>,
    pub span: [f64; 2],
    pub positive: Option<[f64; 2]>,
    pub hierarchy: crate::browser::Hierarchy,
    pub logic_widths: Vec<usize>,
    pub names: Vec<String>,
}

impl Run {
    pub fn new(data: Dataset, source: Option<PathBuf>) -> Arc<Self> {
        let stamp = source.as_deref().and_then(crate::browser::FileStamp::read);
        Self::shared(Arc::new(data), source, None, stamp, false)
    }
    pub fn shared(
        data: Arc<Dataset>,
        source: Option<PathBuf>,
        derivation: Option<session::Derivation>,
        source_stamp: Option<crate::browser::FileStamp>,
        grouped: bool,
    ) -> Arc<Self> {
        let mut lo = f64::INFINITY;
        let mut hi = f64::NEG_INFINITY;
        let mut first_positive = f64::INFINITY;
        let hierarchy = if grouped {
            crate::browser::Hierarchy::grouped(&data.signals)
        } else {
            crate::browser::Hierarchy::new(&data.signals)
        };
        let mut logic_widths = Vec::new();
        let mut names = Vec::new();
        for s in &data.signals {
            if let Some(&x) = s.x.first() {
                lo = lo.min(x)
            }
            if let Some(&x) = s.x.get(s.x.partition_point(|t| *t <= 0.)) {
                first_positive = first_positive.min(x);
            }
            if let Some(&x) = s.x.last() {
                hi = hi.max(x)
            }
            logic_widths.push(match &s.y {
                Values::Analog(_) => 0,
                Values::Logic(v) => v.max_width(),
            });
            names.push(s.name.to_lowercase());
        }
        let span = if lo < hi && (hi - lo).is_finite() {
            [lo, hi]
        } else if lo.is_finite() && hi == lo {
            let gap = lo.abs().max(1.) * 1e-6;
            [lo - gap, lo + gap]
        } else {
            [0., 1.]
        };
        let indexes = data.signals.iter().map(TraceIndex::new).collect();
        Arc::new(Self {
            data,
            derivation,
            indexes,
            source_stamp,
            source,
            span,
            positive: (first_positive < hi).then_some([first_positive, hi]),
            hierarchy,
            logic_widths,
            names,
        })
    }
}

#[derive(Clone)]
pub struct Page {
    pub group_view: Option<crate::grouping::GroupView>,
    pub group_lanes: Vec<(usize, usize)>,
    pub run: Arc<Run>,
    pub shown: Vec<usize>,
    pub highlight: Option<usize>,
    pub range: [f64; 2],
    pub cursors: [Option<f64>; 2],
    pub overlay: bool,
    pub fit_rows: bool,
    pub rf: Option<session::RfView>,
    pub log_x: bool,
    pub radix: Radix,
    pub undo: Vec<[f64; 2]>,
    pub redo: Vec<[f64; 2]>,
}

impl Page {
    pub fn new(run: Arc<Run>) -> Self {
        let range = run.span;
        let shown: Vec<_> = (0..run.data.signals.len().min(4)).collect();
        let highlight = shown.first().copied();
        Self {
            group_view: None,
            group_lanes: vec![],
            run,
            shown,
            highlight,
            range,
            cursors: [None, None],
            overlay: false,
            fit_rows: false,
            rf: None,
            log_x: false,
            radix: Radix::Binary,
            undo: vec![],
            redo: vec![],
        }
    }
    pub fn describe(&self) -> Tab {
        Tab {
            group_view: self.group_view.clone(),
            group_lanes: if self.group_view.is_some() {
                vec![]
            } else {
                self.group_lanes.clone()
            },
            source: self.run.source.clone(),
            plot: self.run.data.name.clone(),
            shown: self
                .shown
                .iter()
                .map(|&i| self.run.data.signals[i].name.clone())
                .collect(),
            range: self.range,
            cursors: self.cursors,
            overlay: self.overlay,
            rf: self.rf.clone(),
            log_x: self.log_x,
            radix: self.radix,
            derivation: self.run.derivation.clone(),
        }
    }
    pub fn restore(run: Arc<Run>, t: &Tab) -> Self {
        let mut p = Self::new(run);
        if t.group_view.is_none() {
            p.group_lanes = t.group_lanes.clone();
        }
        if let Some(view) = &t.group_view {
            if p.run.derivation.is_some() {
                p.group_view = Some(view.clone());
            } else {
                p.set_group_view(view.clone());
            }
        }
        p.shown.clear();
        let names: HashMap<_, _> = p
            .run
            .data
            .signals
            .iter()
            .enumerate()
            .map(|(i, s)| (s.name.as_str(), i))
            .collect();
        for name in &t.shown {
            if let Some(&i) = names.get(name.as_str()) {
                if !p.shown.contains(&i) {
                    p.shown.push(i)
                }
            }
        }
        p.highlight = p.shown.first().copied();
        p.range = t.range;
        p.overlay = t.overlay;
        p.rf = t.rf.clone();
        p.log_x = t.log_x && t.range[0] > 0.;
        p.radix = t.radix;
        p.cursors = t.cursors;
        p
    }
    pub fn place_traces(&mut self, ids: &[usize], slot: usize) {
        let mut seen = std::collections::HashSet::new();
        let valid: Vec<_> = ids
            .iter()
            .copied()
            .filter(|&i| i < self.run.data.signals.len() && seen.insert(i))
            .collect();
        let slot = slot.min(self.shown.len());
        let before = self.shown[..slot]
            .iter()
            .filter(|i| !seen.contains(i))
            .count();
        self.shown.retain(|i| !seen.contains(i));
        self.shown.splice(before..before, valid);
    }
    pub fn move_trace(&mut self, id: usize, step: isize) {
        if let Some(from) = self.shown.iter().position(|&i| i == id) {
            let to = from.saturating_add_signed(step).min(self.shown.len() - 1);
            self.shown.swap(from, to);
        }
    }
    pub fn remember(&mut self) {
        if self.undo.last() != Some(&self.range) {
            if self.undo.len() >= 128 {
                self.undo.remove(0);
            }
            self.undo.push(self.range);
        }
        self.redo.clear()
    }
    pub fn axis(&self) -> Axis {
        Axis::new(self.range, self.log_x)
    }
    pub fn set_log(&mut self, on: bool) {
        if !on {
            self.log_x = false;
        } else if self.range[0] > 0. {
            self.log_x = true;
        } else if let Some(positive) = self.run.positive {
            self.set_range(positive);
            self.log_x = true;
        }
    }
    pub fn fit(&mut self) {
        let range = if self.log_x {
            self.run.positive.unwrap_or(self.run.span)
        } else {
            self.run.span
        };
        self.set_range(range);
    }
    pub fn set_range(&mut self, r: [f64; 2]) {
        if r[0] < r[1] && (r[1] - r[0]).is_finite() && (!self.log_x || r[0] > 0.) && r != self.range
        {
            self.remember();
            self.range = r;
        }
    }
    pub fn zoom(&mut self, frac: f64, k: f64) {
        let axis = self.axis();
        self.set_range([axis.at(frac * (1. - k)), axis.at(frac + (1. - frac) * k)]);
    }
    pub fn jump_cursor(&mut self, marker: usize, forward: bool) {
        let signal = self
            .highlight
            .filter(|id| self.shown.contains(id))
            .or_else(|| self.shown.first().copied());
        let Some(signal) = signal else { return };
        let start = self.cursors[marker].unwrap_or(self.range[usize::from(!forward)]);
        let Some(x) =
            crate::render::adjacent_sample(&self.run.data.signals[signal].x, start, forward)
        else {
            return;
        };
        self.cursors[marker] = Some(x);
        if x < self.range[0] || x > self.range[1] {
            if x <= 0. {
                self.log_x = false;
            }
            let axis = self.axis();
            let center = axis.fraction(x);
            self.set_range([axis.at(center - 0.5), axis.at(center + 0.5)]);
        }
    }
    pub fn step_history(&mut self, back: bool) {
        let (src, dst) = if back {
            (&mut self.undo, &mut self.redo)
        } else {
            (&mut self.redo, &mut self.undo)
        };
        if let Some(r) = src.pop() {
            dst.push(self.range);
            self.range = r;
            if r[0] <= 0. {
                self.log_x = false;
            }
        }
    }
    pub fn toggle(&mut self, i: usize) {
        if let Some(n) = self.shown.iter().position(|v| *v == i) {
            self.shown.remove(n);
        } else {
            self.shown.push(i)
        }
    }
}

pub fn demo() -> Arc<Run> {
    Run::new(crate::demo::dataset(), None)
}

pub fn load_file(p: &Path) -> Result<Vec<Arc<Run>>, String> {
    let path = std::fs::canonicalize(p).map_err(|e| format!("{} · {e}", p.display()))?;
    let stamp = crate::browser::FileStamp::read(&path);
    let datasets = io::load(&path).map_err(|e| format!("{} · {e}", p.display()))?;
    if datasets.is_empty() {
        return Err(format!("{} 没有波形", p.display()));
    }
    Ok(session::named_datasets(datasets)
        .into_iter()
        .map(|d| Run::shared(Arc::new(d), Some(path.clone()), None, stamp.clone(), false))
        .collect())
}

pub fn load_session(
    p: &Path,
) -> Result<
    (
        usize,
        Vec<Page>,
        Option<session::Comparison>,
        crate::grouping::FileGroups,
    ),
    String,
> {
    let started = std::time::SystemTime::now();
    let (state, data) = session::open(p)?;
    let mut indexed = HashMap::new();
    let mut pages = vec![];
    for (d, tab) in data.into_iter().zip(&state.tabs) {
        let grouped =
            tab.derivation.is_none() && (tab.group_view.is_some() || !tab.group_lanes.is_empty());
        let key = (Arc::as_ptr(&d) as usize, grouped);
        let run = indexed
            .entry(key)
            .or_insert_with(|| {
                let stamp = tab.source.as_deref().and_then(|path| {
                    // A session exposes its referenced source paths only after materialization.
                    let stamp = crate::browser::FileStamp::read(path)?;
                    (std::fs::metadata(path).ok()?.modified().ok()? < started).then_some(stamp)
                });
                Run::shared(
                    d,
                    tab.source.clone(),
                    tab.derivation.clone(),
                    stamp,
                    grouped,
                )
            })
            .clone();
        pages.push(Page::restore(run, tab));
    }
    Ok((state.active, pages, state.comparison, state.groups))
}

pub fn sample(s: &Signal, x: f64, radix: Radix) -> String {
    if s.x.is_empty() || x < s.x[0] || matches!(s.y, Values::Analog(_)) && x > *s.x.last().unwrap()
    {
        return "—".into();
    }
    let j = s.x.partition_point(|&t| t <= x).saturating_sub(1);
    match &s.y {
        Values::Logic(v) => v
            .get(j)
            .map(|word| radix.format(word).into_owned())
            .unwrap_or_else(|| "—".into()),
        Values::Analog(v) => {
            let a = v[j];
            if j + 1 < v.len() && s.x[j] != x {
                return fmt(a + (v[j + 1] - a) * ((x - s.x[j]) / (s.x[j + 1] - s.x[j])));
            }
            fmt(a)
        }
    }
}
pub fn fmt(x: f64) -> String {
    if !x.is_finite() {
        return "—".into();
    }
    if x == 0. {
        return "0".into();
    }
    let e = (x.abs().log10() / 3.).floor() as i32;
    let unit = match e {
        -5 => "f",
        -4 => "p",
        -3 => "n",
        -2 => "µ",
        -1 => "m",
        0 => "",
        1 => "k",
        2 => "M",
        3 => "G",
        4 => "T",
        _ => return format!("{x:.4e}"),
    };
    let text = format!("{:.4}", x / 10f64.powi(e * 3));
    format!("{}{unit}", text.trim_end_matches('0').trim_end_matches('.'))
}

pub fn compatible(a: &str, b: &str) -> Option<f64> {
    crate::analysis::compatible_units(a, b)
}

pub fn axis(x: f64, unit: &str) -> String {
    let base = match unit {
        "s" | "ks" | "ms" | "us" | "µs" | "μs" | "ns" | "ps" | "fs" | "as" => "s",
        "Hz" | "kHz" | "MHz" | "GHz" | "THz" => "Hz",
        _ => {
            return if unit.is_empty() {
                fmt(x)
            } else {
                format!("{} {unit}", fmt(x))
            }
        }
    };
    format!("{}{base}", fmt(x * crate::analysis::scale(unit)))
}
