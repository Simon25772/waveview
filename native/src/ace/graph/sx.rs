//! Source-referenced Custom WaveView SX exchange for ACE charts.
use super::notes::{Note, COLORS};
use super::{empty, rgb, Answer, Graph, State, NULL};
use crate::session;
use std::{
    collections::BTreeMap,
    fs::File,
    io::{BufRead, BufReader, Write},
    path::{Path, PathBuf},
};
#[derive(serde::Serialize, serde::Deserialize)]
struct SxMeasure {
    line: usize,
    op: String,
    #[serde(default)]
    options: Vec<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    ref_line: Option<usize>,
}
fn quote(s: &str) -> Result<String, String> {
    if s.contains(['\n', '\r', '\0']) {
        return Err("SX names must fit on one line".into());
    }
    Ok(format!(
        "\"{}\"",
        s.replace('\\', "\\\\").replace('"', "\\\"")
    ))
}
impl Graph {
    pub(super) fn save(&self, s: &State, path: &Path, relative: bool) -> Answer {
        session::check_destination(path, s.files.values().map(|f| f.path.as_path()))?;
        let dst = std::path::absolute(path).map_err(|e| e.to_string())?;
        let parent = dst
            .parent()
            .ok_or("session needs a parent directory")?
            .canonicalize()
            .map_err(|e| e.to_string())?;
        let mut sources = vec![];
        for p in self.panels.values() {
            for wave in p
                .lines
                .iter()
                .map(|k| &self.lines[k].wave)
                .chain(p.xwave.iter())
            {
                let f = &s.wave(wave)?.file;
                if !sources.contains(f) {
                    sources.push(f.clone())
                }
            }
        }
        let mut rows = vec!["### Custom WaveView session file ###".to_owned()];
        for (i, id) in sources.iter().enumerate() {
            let f = s.file(id)?;
            let filename = f.path.canonicalize().map_err(|_| {
                format!(
                    "cannot save generated signal without a source file: {}",
                    f.title
                )
            })?;
            let file = if relative {
                session::relative_to(&filename, &parent).unwrap_or(filename)
            } else {
                filename
            };
            rows.push(format!(
                "wdf {i} {} load=used {}",
                quote(&file.to_string_lossy())?,
                quote(&format!("wvs_plot={}", f.title))?
            ));
        }
        rows.push("scalar list".into());
        for (i, v) in self.order.iter().enumerate() {
            let view = &self.views[v];
            let mode = match view.mode.as_str() {
                "row" => "horiz",
                "column" => "vert",
                m => m,
            };
            rows.push(format!(
                "waveview_begin {} {mode} {} {} {} {} wvs_active={}",
                i + 1,
                quote(&format!("name={}", view.name))?,
                quote(&format!("wvtitle={}", view.title))?,
                quote(&format!("userinfo={}", view.userinfo))?,
                quote(&format!("testbench={}", view.testbench))?,
                u8::from(*v == self.active)
            ));
            for (i, k) in view.panels.iter().enumerate() {
                let p = &self.panels[k];
                for (_, note) in &p.notes {
                    if let Note::Text {
                        text,
                        x,
                        y,
                        color,
                        vertical,
                        border,
                        large,
                        space,
                        ..
                    } = note
                    {
                        let screen = space == "screen";
                        let mut native = format!(
                            "  label {:.0} {:.0} {}",
                            if screen { *x } else { 0. },
                            if screen { *y } else { 0. },
                            quote(text)?
                        );
                        if !screen {
                            native.push_str(&format!(" lock={i} lock_lidx=0 xv={x} yv={y}"))
                        }
                        if let Some(c) = COLORS.iter().position(|v| v == color) {
                            native.push_str(&format!(" color={c}"))
                        }
                        if *vertical {
                            native.push_str(" orient=1")
                        }
                        if !*border {
                            native.push_str(" border=no")
                        }
                        native.push_str(if *large { " size=large" } else { " size=small" });
                        rows.push(native);
                    }
                }
                let mut row = format!(
                    "  panel_begin {} pidx={i} ridx={} cidx={} {}",
                    p.kind,
                    p.pos[0] - 1,
                    p.pos[1] - 1,
                    quote(&format!("ptitle={}", p.title))?
                );
                for (j, prefix) in ["x", "y"].into_iter().enumerate() {
                    let a = &p.axes[j];
                    for (name, bounds) in [("", a.visible), ("u", a.full)] {
                        if let Some([lo, hi]) = bounds {
                            row.push_str(&format!(
                                " {name}{prefix}min={lo} {name}{prefix}max={hi}"
                            ));
                        }
                    }
                    row.push_str(&format!(
                        " {} {} {}",
                        quote(&format!("{prefix}label={}", a.label))?,
                        quote(&format!("{prefix}grid={}", a.grid))?,
                        quote(&format!("{prefix}axis={}", a.scale))?
                    ));
                }
                if let Some(view) = &p.rf {
                    let input = match view.input {
                        crate::session::SmithInput::Reflection => "s",
                        crate::session::SmithInput::Impedance => "z",
                        crate::session::SmithInput::Admittance => "y",
                    };
                    if view.mode == crate::session::RfMode::Smith {
                        row.push_str(&format!(" normz={} data={input} plot=z", view.z0));
                    }
                    if let Some(radius) = view.radius {
                        row.push_str(&format!(" wvs_radius={radius}"));
                    }
                }
                if let Some(m) = p
                    .lines
                    .first()
                    .and_then(|k| self.lines[k].projection.as_ref())
                {
                    row.push_str(&format!(" complex={m}"));
                }
                if p.kind == "histogram" {
                    row.push_str(&format!(" hist_bin={}", p.bins))
                }
                if let Some(width) = p.width {
                    row.push_str(&format!(" eye_width={width}"))
                }
                for ((_, (_, val)), name) in self
                    .markers
                    .iter()
                    .filter(|(_, m)| m.0 == *k)
                    .zip(["xcur", "mcur"])
                {
                    row.push_str(&format!(" {name}={val}"))
                }
                if p.right_axis {
                    row.push_str(" axis2=true");
                }
                if !p.right_label.is_empty() {
                    row.push_str(&format!(
                        " {}",
                        quote(&format!("y2label={}", p.right_label))?
                    ));
                }
                if let Some(w) = &p.xwave {
                    let wave = s.wave(w)?;
                    let fi = sources.iter().position(|f| f == &wave.file).unwrap();
                    row.push_str(&format!(" {}", quote(&format!("xvar={fi}|{}", wave.name))?));
                }
                for (_, note) in &p.notes {
                    if let Note::Hcursor {
                        x,
                        y,
                        waves,
                        labels,
                        locked,
                        signame,
                        filename,
                        ..
                    } = note
                    {
                        row.push_str(&format!(" mhcur={y} mhcurx={x}"));
                        if *locked {
                            row.push_str(" cur_lock=jump")
                        }
                        if *labels {
                            row.push_str(" cur_xval=true")
                        }
                        if *signame {
                            row.push_str(" cur_sign=true")
                        }
                        if *filename {
                            row.push_str(" cur_filen=true")
                        }
                        for k in &p.lines {
                            let w = s.wave(&self.lines[k].wave)?;
                            if waves.contains(&w.name) {
                                let fi = sources.iter().position(|f| f == &w.file).unwrap();
                                row.push_str(&format!(
                                    " {}",
                                    quote(&format!("hcw={fi}|{}", w.name))?
                                ));
                            }
                        }
                    }
                }
                rows.push(row);
                if !p.notes.is_empty() {
                    rows.push(format!(
                        "# wvs-drawings {}",
                        serde_json::to_string(&p.notes.iter().map(|(_, n)| n).collect::<Vec<_>>())
                            .map_err(|e| e.to_string())?
                    ))
                }

                for (i, id) in p.lines.iter().enumerate() {
                    let l = &self.lines[id];
                    let w = s.wave(&l.wave)?;
                    let fi = sources.iter().position(|f| *f == w.file).unwrap();
                    let [r, g, b] = l.color;
                    let base = w
                        .name
                        .rsplit_once(" · ")
                        .filter(|_| l.projection.is_some())
                        .map_or(w.name.as_str(), |(n, _)| n);
                    let projection = l
                        .projection
                        .as_ref()
                        .map_or_else(String::new, |m| format!(" wvs_yview={m}"));
                    rows.push(format!("    line src=wdf lidx={i} fidx={fi} {} attr=128:{i}:{}:{}{} user_color={r}:{g}:{b} {}{projection} disp=show",quote(&format!("name={}",base))?,if l.thick{2}else{1},l.style,if l.points{":1"}else{""},quote(&format!("alias={}",w.alias))?));
                }
                let mut measures = vec![];
                for m in self
                    .measure_order
                    .iter()
                    .map(|id| &self.measures[id])
                    .filter(|m| m.panel == *k)
                {
                    let mut options = m.options.clone();
                    let reference = if let Some(i) = options.iter().position(|k| k == "-refline") {
                        let key = options.get(i + 1).ok_or("missing measurement reference")?;
                        let reference = p
                            .lines
                            .iter()
                            .position(|l| l == key)
                            .ok_or("measurement reference outside panel")?;
                        options.drain(i..i + 2);
                        Some(reference)
                    } else {
                        None
                    };
                    measures.push(SxMeasure {
                        op: m.op.clone(),
                        line: p
                            .lines
                            .iter()
                            .position(|l| l == &m.line)
                            .ok_or("missing measured line")?,
                        options,
                        ref_line: reference,
                    });
                }
                if !measures.is_empty() {
                    rows.push(format!(
                        "# wvs-graph-measures {}",
                        serde_json::to_string(&measures).map_err(|e| e.to_string())?
                    ));
                }
                rows.push("  panel_end".into());
            }
            rows.push("waveview_end".into());
        }
        rows.push("browserOpened".into());
        session::atomic_write(path, |out| {
            for row in &rows {
                writeln!(out, "{row}")?;
            }
            Ok(())
        })?;
        empty()
    }
    pub(super) fn load(&mut self, s: &mut State, path: &Path) -> Answer {
        let src = path.canonicalize().map_err(|e| e.to_string())?;
        let dir = src.parent().ok_or("invalid session path")?;
        let file = File::open(&src).map_err(|e| e.to_string())?;
        let old_order = s.order.clone();
        let old_current = s.current.clone();
        let parsed = (|| {
            let mut graph = Graph::new();
            graph.views.clear();
            graph.order.clear();
            graph.active.clear();
            graph.view_count = 0;
            graph.seq = self.seq;
            let mut aliases = BTreeMap::new();
            let mut files: BTreeMap<String, Vec<String>> = BTreeMap::new();
            let mut measures: Vec<SxMeasure> = vec![];
            let mut native_notes: Vec<(usize, Note)> = vec![];
            let mut v = None;
            let mut p = None;
            let mut active = None;
            for line in BufReader::new(file).lines() {
                let line = line.map_err(|e| e.to_string())?;
                if let Some(json) = line.trim().strip_prefix("# wvs-graph-measures ") {
                    if p.is_none() {
                        return Err("measurements outside panel".into());
                    }
                    measures = serde_json::from_str(json).map_err(|e| e.to_string())?;
                    continue;
                }
                if let Some(json) = line.trim().strip_prefix("# wvs-drawings ") {
                    let panel = p.as_ref().ok_or("drawings outside panel")?;
                    let notes: Vec<Note> = serde_json::from_str(json).map_err(|e| e.to_string())?;
                    let ids = notes
                        .into_iter()
                        .map(|n| (graph.handle("note"), n))
                        .collect();
                    graph.panels.get_mut(panel).ok_or("unknown SX panel")?.notes = ids;
                    continue;
                }
                if line.trim().is_empty() || line.trim_start().starts_with('#') {
                    continue;
                }
                let words = session::words(&line)?;
                let args = words.iter().map(String::as_str).collect::<Vec<_>>();
                let attrs = args
                    .iter()
                    .filter_map(|x| x.split_once('='))
                    .collect::<BTreeMap<_, _>>();
                match args.as_slice() {
                    ["wdf", index, name, ..] => {
                        let path = dir.join(PathBuf::from(name));
                        let name = path.to_str().ok_or("source path must be Unicode")?;
                        s.open(name)?;
                        let absolute = path.canonicalize().map_err(|e| e.to_string())?;
                        let ids = s
                            .order
                            .iter()
                            .filter(|k| {
                                s.files[*k].path == absolute
                                    && attrs
                                        .get("wvs_plot")
                                        .is_none_or(|plot| *plot == s.files[*k].title)
                            })
                            .cloned()
                            .collect();
                        files.insert((*index).into(), ids);
                    }
                    ["wavealias", f, name, value] => {
                        for k in files.get(*f).ok_or("unknown SX source")? {
                            let w = s.find(&s.files[k], name);
                            if w != NULL {
                                aliases.insert(w, (*value).into());
                            }
                        }
                    }
                    ["waveview_begin", _, mode, ..] if v.is_none() => {
                        let key = graph.add_view();
                        let view = graph.views.get_mut(&key).unwrap();
                        if let Some(n) = attrs.get("name") {
                            view.name = (*n).into()
                        }
                        view.title = attrs.get("wvtitle").copied().unwrap_or("").into();
                        view.userinfo = attrs.get("userinfo").copied().unwrap_or("").into();
                        view.testbench = attrs.get("testbench").copied().unwrap_or("").into();
                        view.mode = match *mode {
                            "horiz" => "row",
                            "vert" => "column",
                            other => other,
                        }
                        .into();
                        if attrs.get("wvs_active") == Some(&"1") {
                            active = Some(key.clone())
                        }
                        v = Some(key);
                    }
                    ["label", sx, sy, text, ..] if v.is_some() => {
                        let data = attrs.contains_key("xv") && attrs.contains_key("yv");
                        let note = Note::Text {
                            text: (*text).into(),
                            x: super::number(attrs.get("xv").copied().unwrap_or(sx))?,
                            y: super::number(attrs.get("yv").copied().unwrap_or(sy))?,
                            color: attrs
                                .get("color")
                                .and_then(|v| v.parse::<usize>().ok())
                                .and_then(|c| COLORS.get(c))
                                .copied()
                                .unwrap_or("#ffd284")
                                .into(),
                            vertical: attrs.get("orient") == Some(&"1"),
                            anchor: data,
                            large: attrs.get("size") == Some(&"large"),
                            border: attrs.get("border") != Some(&"no"),
                            space: if data { "data" } else { "screen" }.into(),
                        };
                        let index = attrs.get("lock").and_then(|v| v.parse().ok()).unwrap_or(0);
                        native_notes.push((index, note));
                    }
                    ["panel_begin", kind, ..] if p.is_none() => {
                        let row = |key: &str| -> Result<usize, String> {
                            attrs
                                .get(key)
                                .copied()
                                .unwrap_or("0")
                                .parse::<usize>()
                                .ok()
                                .and_then(|v| v.checked_add(1))
                                .filter(|v| *v <= 4096)
                                .ok_or_else(|| "invalid SX panel coordinates".into())
                        };
                        let panel = graph.add_panel(
                            v.as_deref().ok_or("panel outside SX view")?,
                            kind,
                            Some([row("ridx")?, row("cidx")?]),
                        )?;
                        let model = graph.panels.get_mut(&panel).unwrap();
                        if let Some(m) = attrs.get("complex") {
                            if !super::rf::valid_mode(m) {
                                return Err(format!("unsupported complex projection {m}"));
                            }
                            model.complex = Some(m.to_string());
                        }

                        model.right_axis = attrs.get("axis2") == Some(&"true");
                        model.right_label = attrs.get("y2label").copied().unwrap_or("").into();
                        model.title = attrs.get("ptitle").copied().unwrap_or("").into();
                        let val = |k: &str| attrs.get(k).map(|n| super::number(n)).transpose();
                        for (j, prefix) in ["x", "y"].into_iter().enumerate() {
                            let ax = &mut model.axes[j];
                            ax.full = val(&format!("u{prefix}min"))?
                                .zip(val(&format!("u{prefix}max"))?)
                                .map(|(a, b)| [a, b]);
                            ax.visible = val(&format!("{prefix}min"))?
                                .zip(val(&format!("{prefix}max"))?)
                                .map(|(a, b)| [a, b]);
                            ax.label = attrs
                                .get(format!("{prefix}label").as_str())
                                .copied()
                                .unwrap_or("")
                                .into();
                            ax.scale = attrs
                                .get(format!("{prefix}axis").as_str())
                                .copied()
                                .unwrap_or("")
                                .into();
                            ax.grid = attrs
                                .get(format!("{prefix}grid").as_str())
                                .copied()
                                .unwrap_or("")
                                .into();
                        }
                        if let Some(n) = attrs.get("hist_bin") {
                            model.bins = n
                                .parse()
                                .ok()
                                .filter(|v| (1..=65536).contains(v))
                                .ok_or("invalid SX histogram bins")?
                        }
                        if let Some(rf) = &mut model.rf {
                            rf.z0 = val("normz")?.unwrap_or(50.0);
                            rf.radius = val("wvs_radius")?;
                            if rf.z0 <= 0. || rf.radius.is_some_and(|r| r <= 0.) {
                                return Err("invalid RF chart radius or impedance".into());
                            }
                            rf.input = match attrs.get("data").copied().unwrap_or("z") {
                                "s" => crate::session::SmithInput::Reflection,
                                "z" => crate::session::SmithInput::Impedance,
                                "y" => crate::session::SmithInput::Admittance,
                                v => return Err(format!("unknown Smith input {v}")),
                            };
                        }
                        model.width = val("eye_width")?;
                        for name in ["xcur", "mcur"] {
                            if let Some(x) = val(name)? {
                                let id = graph.handle("cursor");
                                graph.markers.insert(id, (panel.clone(), x));
                            }
                        }
                        if let Some(raw) = attrs.get("xvar") {
                            let (f, n) = raw
                                .split_once('|')
                                .ok_or("invalid SX horizontal variable")?;
                            let w = files
                                .get(f)
                                .ok_or("invalid SX horizontal source")?
                                .iter()
                                .map(|f| s.find(&s.files[f], n))
                                .find(|k| k != NULL)
                                .ok_or("unknown SX horizontal signal")?;
                            graph.panels.get_mut(&panel).unwrap().xwave = Some(w);
                        }
                        let idx = graph.views[v.as_ref().unwrap()].panels.len() - 1;
                        for (_, note) in native_notes.iter().filter(|(i, _)| *i == idx) {
                            graph.put_note(&panel, note.clone())?;
                        }
                        if let Some(y) = val("mhcur")? {
                            let waves = words
                                .iter()
                                .filter_map(|w| {
                                    w.strip_prefix("hcw=")?
                                        .split_once('|')
                                        .map(|(_, n)| n.to_string())
                                })
                                .collect();
                            graph.put_note(
                                &panel,
                                Note::Hcursor {
                                    x: val("mhcurx")?.unwrap_or(0.),
                                    y,
                                    color: "#ffd284".into(),
                                    waves,
                                    locked: attrs.get("cur_lock") == Some(&"jump"),
                                    labels: attrs.get("cur_xval") == Some(&"true"),
                                    signame: attrs.get("cur_sign") == Some(&"true"),
                                    filename: attrs.get("cur_filen") == Some(&"true"),
                                },
                            )?;
                        }
                        p = Some(panel);
                    }
                    ["line", ..] => {
                        let panel = p.as_deref().ok_or("line outside SX panel")?;
                        let files = files
                            .get(*attrs.get("fidx").ok_or("line missing fidx")?)
                            .ok_or("unknown SX file")?;
                        let name = attrs.get("name").ok_or("line missing waveform")?;
                        let wave = files
                            .iter()
                            .map(|f| {
                                let w = s.find(&s.files[f], name);
                                if w == NULL {
                                    s.find(&s.files[f], &format!("{name} · Re"))
                                } else {
                                    w
                                }
                            })
                            .find(|k| k != NULL)
                            .ok_or_else(|| format!("unknown SX signal {name}"))?;
                        let id = graph.add_line(s, panel, &wave)?;
                        if let Some(m) = attrs.get("wvs_yview") {
                            graph.set_projection(s, &id, m)?;
                        }
                        let l = graph.lines.get_mut(&id).unwrap();
                        if let Some(c) = attrs.get("user_color") {
                            l.color = rgb(c)?
                        }
                        if let Some(style) = attrs.get("attr") {
                            let fields: Vec<_> = style.split(':').collect();
                            l.points = fields.get(4) == Some(&"1");
                            l.thick = fields.get(2) == Some(&"2");
                            l.style = fields
                                .get(3)
                                .unwrap_or(&"0")
                                .parse()
                                .ok()
                                .filter(|n| *n <= 8)
                                .ok_or("invalid SX line style")?
                        }
                        if let Some(n) = attrs.get("alias") {
                            aliases.insert(wave, (*n).to_string());
                        }
                    }
                    ["panel_end"] if p.is_some() => {
                        let panel = p.take().unwrap();
                        for m in measures.drain(..) {
                            let lines = &graph.panels[&panel].lines;
                            let line = lines.get(m.line).ok_or("invalid measurement line")?.clone();
                            let mut options = m.options;
                            if let Some(i) = m.ref_line {
                                options.push("-refline".into());
                                options.push(
                                    lines.get(i).ok_or("invalid measurement reference")?.clone(),
                                )
                            }
                            let spec = super::Measure {
                                op: m.op,
                                line,
                                panel: panel.clone(),
                                options,
                            };
                            graph.readout(s, &spec)?;
                            let id = graph.handle("measure");
                            graph.measure_order.push(id.clone());
                            graph.measures.insert(id, spec);
                        }
                    }
                    ["waveview_end"] if p.is_none() && v.take().is_some() => {
                        native_notes.clear();
                    }
                    ["panel_end" | "waveview_end" | "waveview_begin" | "panel_begin", ..] => {
                        return Err("invalid SX object nesting".into())
                    }
                    _ => {}
                }
            }
            if v.is_some() || p.is_some() || graph.views.is_empty() {
                return Err("incomplete SX session".into());
            }
            if let Some(key) = active {
                graph.active = key;
            }
            graph.version = self.version + 1;
            Ok((graph, aliases))
        })();
        match parsed {
            Ok((g, aliases)) => {
                for (w, name) in aliases {
                    s.waves.get_mut(&w).unwrap().alias = name;
                }
                *self = g;
                empty()
            }
            Err(e) => {
                for f in s.order.clone() {
                    if !old_order.contains(&f) {
                        s.close(&f)?;
                    }
                }
                s.current = old_current;
                Err(e)
            }
        }
    }
}
