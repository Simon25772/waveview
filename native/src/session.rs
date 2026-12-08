mod display;
mod rf;
use crate::{
    grouping::{FileGroups, GroupMember, GroupView},
    io::{self, Dataset, Values},
    tools::{self, Transform},
};
pub use display::{Axis, Radix};
pub use rf::{smith_grid, RfMode, RfView, SmithInput};
use serde::{Deserialize, Serialize};
use std::{collections::HashMap, sync::Arc};
use std::{
    fs,
    io::{BufWriter, Write},
    path::{Path, PathBuf},
};

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct Derivation {
    pub plot: String,
    pub steps: Vec<Step>,
}
#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct Step {
    pub signal: String,
    pub op: Transform,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct Tab {
    pub source: Option<PathBuf>,
    pub plot: String,
    pub shown: Vec<String>,
    pub range: [f64; 2],
    pub cursors: [Option<f64>; 2],
    pub overlay: bool,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub rf: Option<RfView>,
    #[serde(default)]
    pub log_x: bool,
    #[serde(default)]
    pub radix: Radix,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub derivation: Option<Derivation>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub group_view: Option<GroupView>,
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub group_lanes: Vec<(usize, usize)>,
}

#[derive(Clone, Copy, Debug, Serialize, Deserialize)]
pub struct Comparison {
    pub tab: usize,
    pub linked: bool,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct Session {
    pub version: u32,
    pub active: usize,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub comparison: Option<Comparison>,
    pub tabs: Vec<Tab>,
    #[serde(default, skip_serializing_if = "FileGroups::is_empty")]
    pub groups: FileGroups,
}

pub fn is_session(path: &Path) -> bool {
    path.extension().and_then(|x| x.to_str()).is_some_and(|x| {
        ["wvr", "sx", "wvs"]
            .iter()
            .any(|end| x.eq_ignore_ascii_case(end))
    })
}

/// Open a saved view or an embedded legacy workspace without decoding its source twice.
pub fn open(path: &Path) -> Result<(Session, Vec<Arc<Dataset>>), String> {
    if path
        .extension()
        .is_some_and(|x| x.eq_ignore_ascii_case("wvs"))
    {
        let path = fs::canonicalize(path).map_err(|e| e.to_string())?;
        let legacy = io::read_legacy_session(&path)?;
        let mut tabs = Vec::with_capacity(legacy.datasets.len());
        let mut data = Vec::with_capacity(legacy.datasets.len());
        for (d, view) in named_datasets(legacy.datasets)
            .into_iter()
            .zip(legacy.views)
        {
            let shown = view
                .selected
                .iter()
                .map(|&i| d.signals[i].name.clone())
                .collect();
            if let Some(rf) = &view.rf {
                rf.resolve(&d)?;
            }
            tabs.push(Tab {
                source: Some(path.clone()),
                plot: d.name.clone(),
                shown,
                range: [view.left, view.right],
                cursors: view.cursors,
                overlay: view.overlay,
                rf: view.rf,
                log_x: view.log && view.left > 0.,
                radix: view
                    .radix
                    .as_deref()
                    .map(Radix::from_label)
                    .unwrap_or_default(),
                group_view: None,
                group_lanes: view.group_lanes,
                derivation: None,
            });
            data.push(Arc::new(d));
        }
        return Ok((
            Session {
                version: 1,
                active: legacy.active,
                groups: FileGroups::default(),
                comparison: None,
                tabs,
            },
            data,
        ));
    }
    let mut session = Session::read(path)?;
    let data = session.materialize()?;
    Ok((session, data))
}

/// Several sweeps or saved runs may have the same plot title. Keep their page references unique.
pub fn named_datasets(mut sets: Vec<Dataset>) -> Vec<Dataset> {
    let mut used = std::collections::HashSet::new();
    let original = sets
        .iter()
        .map(|d| d.name.clone())
        .collect::<std::collections::HashSet<_>>();
    let mut next = HashMap::new();
    for d in &mut sets {
        if !used.insert(d.name.clone()) {
            let n = next.entry(d.name.clone()).or_insert(2usize);
            loop {
                let title = format!("{} ({n})", d.name);
                *n += 1;
                if !original.contains(&title) && used.insert(title.clone()) {
                    d.name = title;
                    break;
                }
            }
        }
    }
    sets
}

pub fn check_destination<'a>(
    out: &Path,
    sources: impl Iterator<Item = &'a Path>,
) -> Result<(), String> {
    if let Ok(out) = out.canonicalize() {
        for path in sources {
            if path.canonicalize().is_ok_and(|src| src == out) {
                return Err("请选择新的输出文件，当前路径是已打开的波形源文件".into());
            }
        }
    }
    Ok(())
}

/// Preserve independent sample axes and exact logic states in the application's sample-table format.
pub fn export_csv(path: &Path, data: &Dataset, shown: &[usize]) -> Result<(), String> {
    if shown.is_empty() {
        return Err("请选择待导出的信号".into());
    }
    let quote = |s: &str| format!("\"{}\"", s.replace('"', "\"\""));
    let unit = quote(&data.unit);
    let lo = data
        .signals
        .iter()
        .filter_map(|s| s.x.first().copied())
        .reduce(f64::min)
        .unwrap_or(0.);
    let hi = data
        .signals
        .iter()
        .filter_map(|s| s.x.last().copied())
        .reduce(f64::max)
        .unwrap_or(lo);
    atomic_write(path, |w| {
        writeln!(w, "id,signal,kind,axis,unit,value,start,end")?;
        for (order, &id) in shown.iter().enumerate() {
            let s = data
                .signals
                .get(id)
                .ok_or_else(|| std::io::Error::other("所选信号不存在"))?;
            let name = quote(&s.name);
            let kind = match &s.y {
                Values::Analog(_) => "analog",
                Values::Logic(v) if v.max_width() > 1 => "bus",
                Values::Logic(_) => "digital",
            };
            if s.x.is_empty() {
                writeln!(w, "{order},{name},{kind},,{unit},,{lo},{hi}")?;
            }
            match &s.y {
                Values::Analog(v) => {
                    for (x, y) in s.x.iter().zip(v.iter()) {
                        writeln!(w, "{order},{name},{kind},{x},{unit},{y},{lo},{hi}")?;
                    }
                }
                Values::Logic(v) => {
                    for (x, y) in s.x.iter().zip(v.iter()) {
                        writeln!(w, "{order},{name},{kind},{x},{unit},{y},{lo},{hi}")?;
                    }
                }
            }
        }
        Ok(())
    })
}

fn load_source<'a>(
    cache: &'a mut HashMap<Option<PathBuf>, Vec<Arc<Dataset>>>,
    path: Option<&Path>,
) -> Result<&'a [Arc<Dataset>], String> {
    use std::collections::hash_map::Entry;
    let entry = match cache.entry(path.map(Path::to_owned)) {
        Entry::Occupied(e) => e.into_mut(),
        Entry::Vacant(e) => {
            let datasets = match path {
                Some(p) => io::load(p).map_err(|err| format!("{} · {err}", p.display()))?,
                None => vec![crate::demo::dataset()],
            };
            e.insert(named_datasets(datasets).into_iter().map(Arc::new).collect())
        }
    };
    Ok(entry)
}

impl Session {
    pub fn read(path: &Path) -> Result<Self, String> {
        let path = fs::canonicalize(path).map_err(|e| e.to_string())?;
        if path
            .extension()
            .is_some_and(|x| x.eq_ignore_ascii_case("sx"))
        {
            return sx(&path);
        }
        let file = fs::File::open(&path).map_err(|e| e.to_string())?;
        let mut state: Self =
            serde_json::from_reader(std::io::BufReader::new(file)).map_err(|e| e.to_string())?;
        if state.version != 1
            || state.tabs.is_empty()
            || state.active >= state.tabs.len()
            || state
                .comparison
                .is_some_and(|c| c.tab >= state.tabs.len() || c.tab == state.active)
        {
            return Err("无效的会话或不支持的会话版本".into());
        }
        for t in &mut state.tabs {
            if t.log_x && t.range[0] <= 0.
                || t.range[0] >= t.range[1]
                || !t.range.iter().all(|x| x.is_finite())
                || !t.cursors.iter().flatten().all(|x| x.is_finite())
            {
                return Err("无效的会话坐标".into());
            }
        }
        for source in state.source_paths_mut() {
            if source.is_relative() {
                *source = path.parent().unwrap().join(&*source);
            }
            if let Ok(canonical) = source.canonicalize() {
                *source = canonical;
            }
        }
        state.groups.validate()?;
        Ok(state)
    }

    fn source_paths_mut(&mut self) -> impl Iterator<Item = &mut PathBuf> {
        self.groups
            .paths_mut()
            .chain(self.tabs.iter_mut().flat_map(|tab| {
                tab.source.iter_mut().chain(
                    tab.group_view
                        .iter_mut()
                        .flat_map(|view| view.members.iter_mut().map(|m| &mut m.path)),
                )
            }))
    }

    /// Resolve each root file once, replay derived operations, and translate SX ranges to display units.
    pub fn materialize(&mut self) -> Result<Vec<Arc<Dataset>>, String> {
        let mut sources = HashMap::new();
        let mut datasets = Vec::new();
        for tab in &mut self.tabs {
            let mut data = if let Some(view) = &mut tab.group_view {
                let mut members = Vec::with_capacity(view.members.len());
                for i in 0..view.members.len() {
                    let member = &view.members[i];
                    let plots = load_source(&mut sources, Some(&member.path))?;
                    let dataset = if member.plot.is_empty() {
                        let names: Vec<_> = view
                            .signals
                            .iter()
                            .filter(|name| tab.shown.contains(&view.trace_name(i, name)))
                            .collect();
                        let mut matching = plots.iter().filter(|data| {
                            names
                                .iter()
                                .all(|n| data.signals.iter().any(|s| &s.name == *n))
                        });
                        let first = matching.next();
                        if matching.next().is_some() {
                            return Err(format!(
                                "{} 中有多个扫描段包含指定信号",
                                member.path.display()
                            ));
                        }
                        first
                    } else {
                        plots.iter().find(|d| d.name == member.plot)
                    }
                    .ok_or_else(|| {
                        format!("{} 缺少分组数据集 {}", member.path.display(), member.plot)
                    })?;
                    view.members[i].plot = dataset.name.clone();
                    members.push(dataset.clone());
                }
                Arc::new(view.build(&members)?)
            } else {
                let source = load_source(&mut sources, tab.source.as_deref())?;
                let base_name = tab
                    .derivation
                    .as_ref()
                    .map_or(tab.plot.as_str(), |d| &d.plot);
                // An SX reference identifies source signals by name rather than dataset title.
                let base = if base_name.is_empty() {
                    let candidates: Vec<_> = source
                        .iter()
                        .filter(|d| {
                            tab.shown
                                .iter()
                                .all(|n| d.signals.iter().any(|s| &s.name == n))
                        })
                        .collect();
                    if candidates.len() > 1 {
                        return Err(format!(
                            "SX 面板在多个扫描段匹配 {:?}，无法选定数据集",
                            tab.shown
                        ));
                    }
                    candidates.first().copied()
                } else {
                    if let Some(exact) = source.iter().find(|d| d.name == base_name) {
                        Some(exact)
                    } else {
                        // Earlier releases did not add saved port impedances to custom WVS plot titles.
                        let mut candidates = source.iter().filter(|d| {
                            crate::analysis::rf::unqualified_title(&d.name).as_deref()
                                == Some(base_name)
                        });
                        let found = candidates.next();
                        if candidates.next().is_some() {
                            return Err(format!("旧会话的射频数据集名称不唯一：{base_name}"));
                        }
                        found
                    }
                };
                base.ok_or_else(|| {
                    if base_name.is_empty() {
                        format!(
                            "SX 无法定位 {} 的轨道 {}",
                            tab.source
                                .as_deref()
                                .map(|p| p.display().to_string())
                                .unwrap_or_default(),
                            tab.shown.join(", ")
                        )
                    } else {
                        format!("会话引用的数据集或信号不存在：{base_name}")
                    }
                })?
                .clone()
            };
            if let Some(derived) = &tab.derivation {
                for step in &derived.steps {
                    let index = data
                        .signals
                        .iter()
                        .position(|s| s.name == step.signal)
                        .ok_or_else(|| format!("派生操作缺少信号 {}", step.signal))?;
                    data = Arc::new(tools::transform(&data, index, step.op.clone())?);
                }
            }
            if tab.plot.is_empty() {
                let k = crate::analysis::scale(&data.unit);
                if tab.range[0] >= tab.range[1] {
                    let lo = data
                        .signals
                        .iter()
                        .filter_map(|s| s.x.first().copied())
                        .fold(f64::INFINITY, f64::min);
                    let hi = data
                        .signals
                        .iter()
                        .filter_map(|s| s.x.last().copied())
                        .fold(f64::NEG_INFINITY, f64::max);
                    tab.range = if lo < hi { [lo, hi] } else { [0., 1.] };
                } else {
                    tab.range = tab.range.map(|x| x / k);
                }
                tab.cursors = tab.cursors.map(|x| x.map(|v| v / k));
                tab.plot = data.name.clone();
            }
            if tab
                .shown
                .iter()
                .any(|n| !data.signals.iter().any(|s| &s.name == n))
            {
                return Err(format!("数据集 {} 缺少已保存的曲线", tab.plot));
            }
            if let Some(rf) = &tab.rf {
                rf.resolve(&data)?;
            }
            crate::grouping::normalize_saved_lanes(&mut tab.group_lanes, data.signals.len())?;
            datasets.push(data);
        }
        let visible: std::collections::HashSet<_> = self
            .tabs
            .iter()
            .filter(|t| t.group_view.is_none() && t.derivation.is_none())
            .filter_map(|t| t.source.clone())
            .collect();
        for path in self.groups.paths().filter(|p| !visible.contains(*p)) {
            for data in load_source(&mut sources, Some(path))? {
                let lo = data
                    .signals
                    .iter()
                    .filter_map(|sig| sig.x.first().copied())
                    .fold(f64::INFINITY, f64::min);
                let hi = data
                    .signals
                    .iter()
                    .filter_map(|sig| sig.x.last().copied())
                    .fold(f64::NEG_INFINITY, f64::max);
                self.tabs.push(Tab {
                    source: Some(path.to_owned()),
                    plot: data.name.clone(),
                    shown: vec![],
                    range: if lo < hi { [lo, hi] } else { [0., 1.] },
                    cursors: [None, None],
                    overlay: false,
                    rf: None,
                    log_x: false,
                    radix: Radix::Binary,
                    derivation: None,
                    group_view: None,
                    group_lanes: vec![],
                });
                datasets.push(data.clone());
            }
        }
        Ok(datasets)
    }

    pub fn write(&self, path: &Path) -> Result<(), String> {
        let absolute = std::path::absolute(path).map_err(|e| e.to_string())?;
        let parent = absolute
            .parent()
            .ok_or("请选择目标目录")?
            .canonicalize()
            .map_err(|e| e.to_string())?;
        let mut state = self.clone();
        check_destination(path, state.source_paths_mut().map(|src| src.as_path()))?;
        for src in state.source_paths_mut() {
            let absolute = src
                .canonicalize()
                .map_err(|e| format!("{} · {e}", src.display()))?;
            *src = relative_to(&absolute, &parent).unwrap_or(absolute);
        }
        atomic_write(path, |out| {
            serde_json::to_writer_pretty(out, &state).map_err(std::io::Error::other)
        })
    }
}

pub(crate) fn relative_to(src: &Path, dir: &Path) -> Option<PathBuf> {
    let parts: Vec<_> = src.components().collect();
    let base: Vec<_> = dir.components().collect();
    let shared = parts.iter().zip(&base).take_while(|(a, b)| a == b).count();
    if shared == 0 {
        return None;
    }
    let mut result = PathBuf::new();
    for _ in &base[shared..] {
        result.push("..");
    }
    for p in &parts[shared..] {
        result.push(p.as_os_str());
    }
    Some(result)
}

pub fn atomic_write(
    path: &Path,
    write: impl FnOnce(&mut BufWriter<fs::File>) -> std::io::Result<()>,
) -> Result<(), String> {
    use std::sync::atomic::{AtomicU64, Ordering};
    static ID: AtomicU64 = AtomicU64::new(0);
    let parent = path.parent().ok_or("请选择输出文件")?;
    let (tmp, file) = loop {
        let name = format!(
            ".waveview-{}-{}.tmp",
            std::process::id(),
            ID.fetch_add(1, Ordering::Relaxed)
        );
        let tmp = parent.join(name);
        match fs::OpenOptions::new()
            .write(true)
            .create_new(true)
            .open(&tmp)
        {
            Ok(file) => break (tmp, file),
            Err(e) if e.kind() == std::io::ErrorKind::AlreadyExists => continue,
            Err(e) => return Err(e.to_string()),
        }
    };
    let result = (|| {
        let mut out = BufWriter::new(file);
        write(&mut out)?;
        out.flush()?;
        drop(out);
        fs::rename(&tmp, path)
    })();
    if result.is_err() {
        let _ = fs::remove_file(&tmp);
    }
    result.map_err(|e| e.to_string())
}

pub(crate) fn words(line: &str) -> Result<Vec<String>, String> {
    let mut iter = line.chars().peekable();
    let mut result = vec![];
    let mut token = String::new();
    let mut quote = None;
    let mut started = false;
    while let Some(c) = iter.next() {
        match c {
            '\'' | '"' if quote == Some(c) => {
                quote = None;
                started = true
            }
            '\'' | '"' if quote.is_none() => {
                quote = Some(c);
                started = true
            }
            '\\' if iter.peek().is_some_and(|&n| {
                n == c || Some(n) == quote || quote.is_none() && n.is_whitespace()
            }) =>
            {
                token.push(iter.next().unwrap());
                started = true;
            }
            c if c.is_whitespace() && quote.is_none() => {
                if started {
                    result.push(std::mem::take(&mut token));
                    started = false;
                }
            }
            c => {
                token.push(c);
                started = true;
            }
        }
    }
    if quote.is_some() {
        return Err("未闭合的引号".into());
    }
    if started {
        result.push(token);
    }
    Ok(result)
}

fn sx(path: &Path) -> Result<Session, String> {
    use std::io::BufRead;
    let reader = std::io::BufReader::new(fs::File::open(path).map_err(|e| e.to_string())?);
    let mut sources: HashMap<String, PathBuf> = HashMap::new();
    let mut file_groups = FileGroups::default();
    let mut tabs = vec![];
    let mut panel: Option<(String, HashMap<String, String>, Vec<(String, Vec<String>)>)> = None;
    for (i, line) in reader.lines().enumerate() {
        let line = line.map_err(|e| e.to_string())?;
        let text = line.trim().trim_start_matches('\u{feff}');
        if text.is_empty() || text.starts_with('#') {
            continue;
        }
        let args = words(text).map_err(|e| format!("SX 第 {} 行：{e}", i + 1))?;
        let Some(cmd) = args.first() else { continue };
        let attrs: HashMap<String, String> = args[1..]
            .iter()
            .filter_map(|s| s.split_once('='))
            .map(|(k, v)| (k.into(), v.into()))
            .collect();
        match cmd.as_str() {
            "wdf" if args.len() >= 3 => {
                let source = path.parent().unwrap().join(&args[2]);
                let source = source.canonicalize().unwrap_or(source);
                if let Some(id) = attrs.get("gidx").and_then(|s| s.parse::<usize>().ok()) {
                    file_groups.import_member(id, &source);
                }
                sources.insert(args[1].clone(), source);
            }
            "panel_begin" => {
                if panel.is_some() {
                    return Err("SX 嵌套面板".into());
                }
                if !matches!(
                    args.get(1).map(String::as_str),
                    Some("linear" | "logic" | "polar" | "smith")
                ) {
                    return Err(format!("暂不支持 SX 面板类型 {:?}", args.get(1)));
                }
                panel = Some((args[1].clone(), attrs, vec![]));
            }
            "line" if attrs.get("disp").is_none_or(|s| s != "hide") => {
                let (_, _, groups) = panel.as_mut().ok_or("SX 曲线缺少面板")?;
                if attrs.get("src").is_some_and(|s| s != "wdf") {
                    return Err("此 SX 曲线包含受限的数据源".into());
                }
                let id = attrs.get("fidx").ok_or("SX 曲线缺少源文件编号")?;
                let name = attrs.get("name").ok_or("SX 曲线缺少名称")?.to_string();
                if let Some((_, names)) = groups.iter_mut().find(|(k, _)| k == id) {
                    names.push(name);
                } else {
                    groups.push((id.clone(), vec![name]));
                }
            }
            "panel_end" => {
                let (kind, attrs, groups) = panel.take().ok_or("SX 缺少面板起点")?;
                let val = |k: &str| {
                    attrs
                        .get(k)
                        .and_then(|v| v.parse::<f64>().ok())
                        .filter(|x| x.is_finite())
                };
                let range = val("uxmin")
                    .or_else(|| val("xmin"))
                    .zip(val("uxmax").or_else(|| val("xmax")))
                    .map(|(a, b)| [a, b])
                    .unwrap_or([0., 0.]);
                let cursors = [val("xcur"), val("mcur")];
                let group_of = |id: &str| sources.get(id).and_then(|p| file_groups.number(p));
                let number = groups.first().and_then(|(key, _)| group_of(key));
                if groups.len() > 1
                    && matches!(kind.as_str(), "linear" | "logic")
                    && !attrs.contains_key("complex")
                    && number.is_some()
                    && groups.iter().all(|(id, _)| group_of(id) == number)
                {
                    let mut view = GroupView {
                        members: vec![],
                        signals: vec![],
                    };
                    let mut shown = vec![];
                    for (i, (id, names)) in groups.iter().enumerate() {
                        let p = &sources[id];
                        let base = p.file_name().unwrap_or(p.as_os_str()).to_string_lossy();
                        view.members.push(GroupMember {
                            path: p.clone(),
                            plot: String::new(),
                            label: format!("F{id}:{base}"),
                        });
                        for name in names {
                            shown.push(view.trace_name(i, name));
                            if !view.signals.contains(name) {
                                view.signals.push(name.clone());
                            }
                        }
                    }
                    tabs.push(Tab {
                        source: None,
                        plot: String::new(),
                        shown,
                        range,
                        cursors,
                        overlay: true,
                        rf: None,
                        log_x: attrs.get("logx").is_some_and(|v| v == "true" || v == "1"),
                        radix: Radix::Binary,
                        derivation: None,
                        group_view: Some(view),
                        group_lanes: vec![],
                    });
                    continue;
                }
                if groups.len() > 1 {
                    return Err("SX 同一面板包含多个源文件，无法准确恢复跨源叠加".into());
                }
                for (key, mut shown) in groups {
                    let mut rf = None;
                    if kind == "polar" || kind == "smith" {
                        let number = |key: &str| {
                            attrs
                                .get(key)
                                .map(|v| {
                                    v.parse::<f64>()
                                        .ok()
                                        .filter(|n| n.is_finite() && *n > 0.)
                                        .ok_or_else(|| format!("无效的 SX 面板参数 {key}"))
                                })
                                .transpose()
                        };
                        let mode = if kind == "polar" {
                            RfMode::Polar
                        } else {
                            RfMode::Smith
                        };
                        let input = match attrs.get("data").map(String::as_str).unwrap_or("z") {
                            "z" => SmithInput::Impedance,
                            "y" => SmithInput::Admittance,
                            "s" => SmithInput::Reflection,
                            other => return Err(format!("不支持 SX Smith 输入 {other}")),
                        };
                        if mode == RfMode::Smith && attrs.get("plot").is_some_and(|s| s != "z") {
                            return Err("暂不支持该 SX Smith 网格类型".into());
                        }
                        let pairs: Vec<_> = shown
                            .iter()
                            .map(|n| (format!("{n} · Re"), format!("{n} · Im")))
                            .collect();
                        shown = pairs
                            .iter()
                            .flat_map(|(a, b)| [a.clone(), b.clone()])
                            .collect();
                        rf = Some(RfView {
                            mode,
                            input,
                            z0: number("normz")?.unwrap_or(50.),
                            radius: number("wvs_radius")?,
                            pairs,
                        });
                    } else if let Some(projection) = attrs.get("complex") {
                        let suffix = match projection.as_str() {
                            "mag" => "幅值",
                            "real" => "Re",
                            "imag" => "Im",
                            "phase" => "相位 °",
                            "db" | "db20" => "dB",
                            p => return Err(format!("不支持的 SX 复数投影 {p}")),
                        };
                        for name in &mut shown {
                            *name = format!("{name} · {suffix}");
                        }
                    }

                    let source = sources
                        .get(&key)
                        .ok_or_else(|| format!("SX 未声明源文件 {key}"))?;
                    tabs.push(Tab {
                        source: Some(source.clone()),
                        plot: String::new(),
                        overlay: shown.len() > 1,
                        rf,
                        log_x: attrs.get("logx").is_some_and(|v| v == "true" || v == "1"),
                        radix: Radix::Binary,
                        shown,
                        range,
                        cursors,
                        group_view: None,
                        group_lanes: vec![],
                        derivation: None,
                    });
                }
            }
            _ => {}
        }
    }
    if panel.is_some() {
        return Err("SX 面板未结束".into());
    }
    file_groups.validate()?;
    if tabs.is_empty() && file_groups.is_empty() {
        return Err("SX 中没有可显示的曲线".into());
    }
    Ok(Session {
        groups: file_groups,
        version: 1,
        active: 0,
        comparison: None,
        tabs,
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    fn fixture(name: &str) -> PathBuf {
        Path::new(env!("CARGO_MANIFEST_DIR"))
            .join("../tests/reference")
            .join(name)
    }
    #[test]
    fn read_sx_restore_views_replay_and_relocate() {
        let dir = tempfile::tempdir().unwrap();
        let path = |s: &str| dir.path().join(s);
        fs::copy(fixture("ramp.raw"), path("ramp.raw")).unwrap();
        fs::copy(fixture("layout.sx"), path("layout.sx")).unwrap();
        let (mut state, sets) = open(&path("layout.sx")).unwrap();
        assert_eq!(sets.len(), 2);
        assert!(Arc::ptr_eq(&sets[0], &sets[1]));
        assert_eq!(state.tabs[0].shown, ["v(in)"]);
        assert_eq!(state.tabs[1].shown, ["v(out)"]);
        assert_eq!(state.tabs[0].cursors, [Some(1e-9), Some(2e-9)]);
        assert_eq!(state.tabs[0].range, [5e-10, 2.5e-9]);
        let derived = tools::transform(&sets[0], 0, Transform::Derivative).unwrap();
        state.tabs.push(Tab {
            source: Some(path("ramp.raw")),
            plot: derived.name.clone(),
            shown: vec![derived.signals[0].name.clone()],
            range: state.tabs[0].range,
            cursors: [None, None],
            overlay: true,
            rf: None,
            log_x: false,
            radix: Radix::Binary,
            group_view: None,
            group_lanes: vec![],
            derivation: Some(Derivation {
                plot: sets[0].name.clone(),
                steps: vec![Step {
                    signal: sets[0].signals[0].name.clone(),
                    op: Transform::Derivative,
                }],
            }),
        });
        state.active = 2;
        state.comparison = Some(Comparison {
            tab: 1,
            linked: true,
        });
        assert!(state.write(&path("ramp.raw")).is_err());
        state.write(&path("project.wvr")).unwrap();
        let json: serde_json::Value =
            serde_json::from_reader(fs::File::open(path("project.wvr")).unwrap()).unwrap();
        assert_eq!(json["tabs"][0]["source"], "ramp.raw");
        let duplicate = tempfile::tempdir().unwrap();
        for name in ["project.wvr", "ramp.raw"] {
            fs::copy(path(name), duplicate.path().join(name)).unwrap();
        }
        let (restored, data) = open(&duplicate.path().join("project.wvr")).unwrap();
        assert_eq!(restored.active, 2);
        assert_eq!(restored.comparison.unwrap().tab, 1);
        assert!(restored.comparison.unwrap().linked);
        assert!(restored.tabs[2].overlay);
        assert_eq!(data[2].name, derived.name);
        let (Values::Analog(before), Values::Analog(after)) =
            (&derived.signals[0].y, &data[2].signals[0].y)
        else {
            panic!()
        };
        assert_eq!(before, after);
        fs::remove_file(duplicate.path().join("ramp.raw")).unwrap();
        assert!(open(&duplicate.path().join("project.wvr")).is_err());
    }
    #[test]
    fn restores_embedded_workspace_with_duplicate_plot_titles() {
        use serde_json::json;
        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("runs.wvs");
        let run = |y: f64| json!({"name":"same","unit":"ns","start":0.,"end":1.,"view":{"left":0.1,"right":0.9,"cursors":[null,0.75],"selected":[1,0]},"axes":[[0.,1.]],"traces":[["a","analog",0,[y,4.]],["b","bus",0,["xz","01"]]]});
        fs::write(
            &path,
            serde_json::to_vec(&json!({"version":1,"active":1,"runs":[run(3.),run(7.)]})).unwrap(),
        )
        .unwrap();
        let (state, d) = open(&path).unwrap();
        assert_eq!(state.active, 1);
        assert_eq!(state.tabs[1].shown, ["b", "a"]);
        assert_eq!(state.tabs[1].range, [0.1, 0.9]);
        assert_eq!(state.tabs[1].cursors, [None, Some(0.75)]);
        assert_ne!(d[0].name, d[1].name);
        let view = dir.path().join("saved.wvr");
        state.write(&view).unwrap();
        let (_, r) = open(&view).unwrap();
        let Values::Analog(y) = &r[1].signals[0].y else {
            panic!()
        };
        assert_eq!(y[0], 7.);
        let csv = dir.path().join("samples.csv");
        export_csv(&csv, &r[1], &[1, 0]).unwrap();
        let after = io::load(&csv).unwrap();
        let Values::Logic(v) = &after[0].signals[0].y else {
            panic!()
        };
        assert_eq!(v.get(0), Some("xz"));
        assert_eq!(after[0].unit, "ns");
    }
    #[test]
    fn old_wvr_resolves_unique_unqualified_rf_title() {
        let dir = tempfile::tempdir().unwrap();
        let source = dir.path().join("archive.wvs");
        let saved = dir.path().join("old.wvr");
        let run = |z: f64| {
            serde_json::json!({"name":"experiment","unit":"Hz","start":1.0,"end":2.0,
                "axes":[[1.,2.]],"traces":[["p","analog",0,[0.,1.]]],"port_impedances":[z,z],
                "view":{"left":1.0,"right":2.0,"selected":[0],"cursors":[null,null]}})
        };
        let write = |runs: Vec<serde_json::Value>| {
            fs::write(
                &source,
                serde_json::to_vec(&serde_json::json!({"version":1,"active":0,"runs":runs}))
                    .unwrap(),
            )
            .unwrap()
        };
        write(vec![run(75.0)]);
        let (mut state, _) = open(&source).unwrap();
        state.tabs[0].plot = "experiment".into();
        state.write(&saved).unwrap();
        let (_, data) = open(&saved).unwrap();
        assert_eq!(
            crate::analysis::rf::references(&data[0].name),
            Some([75.; 2])
        );
        write(vec![run(75.), run(25.)]);
        assert!(open(&saved).unwrap_err().contains("不唯一"));
    }
}
