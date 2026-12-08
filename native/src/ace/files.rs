//! Source lookup, reload, and saved waveform snapshots for the ACE API.
use super::{list, number, Answer, Samples, State, Wave, NULL};
use crate::{
    io::{self, Dataset, Signal, Values},
    session,
};
use std::{
    collections::BTreeMap,
    io::Write,
    path::{Path, PathBuf},
};
mod macros;
mod process;
mod sweeps;
mod transforms;
pub(super) const COMMANDS: &[&str] = &[
    "sx_load_macro",
    "sx_create_bus",
    "sx_add_param",
    "sx_set_data_directory",
    "sx_get_current_result_dir",
    "sx_selected_sim_file",
    "sx_reload",
    "sx_reload_wdf",
    "sx_dump_hier",
    "sx_get_op_parameters",
    "sx_get_op_values",
    "sx_get_op_value",
    "sx_find_trace_in_file",
    "sx_extract_trace",
    "sx_next_trace",
    "sx_get_sweep_condition",
    "sx_get_parm_cond",
    "sx_open_sim_file_write",
    "sx_write_open",
    "sx_write_close",
    "sx_write_add_signal",
    "sx_save_signal",
    "wvs_vendor_backend",
    "wvs_transport_samples",
    "wvs_source_sweep_index",
    "sx_compare_waveform",
    "sx_wf_totimedomain",
    "sx_check_waveform",
    "sx_cputime",
    "sx_mem",
    "sx_export_mfile",
    "sx_export_out",
    "sx_export_vcd",
];
#[derive(Default)]
pub(super) struct Results {
    derived: Option<String>,
    pub(super) members: BTreeMap<String, String>,
    dirs: Vec<PathBuf>,
    macros: macros::Macros,
    declared: BTreeMap<String, Vec<(String, Vec<f64>)>>,
    writers: BTreeMap<String, Writer>,
    vendor: Option<Option<String>>,
}
struct Writer {
    path: PathBuf,
    kind: String,
    vendor: Option<String>,
    data: Dataset,
}
impl Results {
    pub(super) fn expand_equation(&self, body: &str) -> Result<String, String> {
        self.macros.expand(body)
    }
    pub(super) fn remove_wave(&mut self, id: &str) {
        self.declared.remove(id);
    }

    pub(super) fn locate(&self, path: &Path) -> PathBuf {
        if !path.is_absolute() && !path.exists() {
            if let Some(p) = self.dirs.iter().map(|d| d.join(path)).find(|p| p.is_file()) {
                return p;
            }
        }
        path.into()
    }
    pub(super) fn writing(&self, id: &str) -> bool {
        self.writers.contains_key(id)
    }
}
impl State {
    pub(super) fn guard_destination(&self, path: &Path) -> Result<(), String> {
        session::check_destination(path, self.files.values().map(|f| f.path.as_path()))
    }
    fn source_id<'a>(&'a self, id: &'a str) -> Result<&'a str, String> {
        if self.files.contains_key(id) {
            Ok(id)
        } else {
            Ok(&self.wave(id)?.file)
        }
    }
    fn reload_data(&mut self, id: &str) -> Answer {
        let file = self.source_id(id)?.to_owned();
        let path = self.file(&file)?.path.clone();
        let mut fresh = io::load(&path)?;
        let mut pending = Vec::new();
        let matching: Vec<_> = self
            .order
            .iter()
            .filter(|k| self.files[*k].path == path)
            .collect();
        // A mixed report can have unopened sections when sx_analysis_type filtered it.
        for id in matching {
            let f = &self.files[id];
            let index = fresh
                .iter()
                .position(|d| d.name == f.title)
                .ok_or("source analysis or sweep changed")?;
            let d = fresh.swap_remove(index);
            if d.unit != f.unit {
                return Err("source axis unit changed".into());
            }
            let mut signals: BTreeMap<_, _> =
                d.signals.into_iter().map(|s| (s.name.clone(), s)).collect();
            for key in &f.waves {
                let wave = &self.waves[key];
                let Samples::Loaded(old) = &wave.samples else {
                    continue;
                };
                let new = signals
                    .remove(&old.name)
                    .ok_or("source signal names changed")?;
                match (&old.y, &new.y) {
                    (Values::Analog(_), Values::Analog(_)) => (),
                    (Values::Logic(a), Values::Logic(b)) if a.max_width() == b.max_width() => (),
                    _ => return Err("source signal type or width changed".into()),
                }
                pending.push((key.clone(), new));
            }
            if !signals.is_empty() {
                return Err("source signal count changed".into());
            }
        }
        let mut changed = std::collections::HashSet::new();
        for (key, new) in pending {
            let new = std::rc::Rc::new(new);
            for id in std::iter::once(&key).chain(self.results.members.get(&key)) {
                let wave = self.waves.get_mut(id).unwrap();
                wave.samples = Samples::Loaded(new.clone());
                wave.cache.take();
                changed.insert(id.clone());
            }
        }
        for scan in self
            .scans
            .values_mut()
            .filter(|scan| changed.contains(&scan.wave))
        {
            scan.reload(&self.waves[&scan.wave]);
        }
        if let Some(g) = &mut self.graph {
            g.data_reloaded(&changed)
        }
        Ok(file)
    }
    fn saved_signal(w: &Wave, noprefix: bool) -> Result<Vec<Signal>, String> {
        let name = if noprefix {
            w.name.strip_prefix("USER.").unwrap_or(&w.name)
        } else {
            &w.name
        };
        let x = match &w.samples {
            Samples::Loaded(s) => s.x.clone(),
            _ => w.x().to_vec().into(),
        };
        let y = match &w.samples {
            Samples::Loaded(s) => s.y.clone(),
            Samples::Analog(_, y) => Values::analog(y.clone()),
            Samples::Logic(_, y) => Values::Logic(y.clone().into()),
        };
        let base = Signal {
            name: name.into(),
            x: x.clone(),
            y,
        };
        if let Some(im) = &w.imag {
            return Ok(vec![
                Signal {
                    name: format!("{name} · Re"),
                    ..base
                },
                Signal {
                    name: format!("{name} · Im"),
                    x,
                    y: Values::analog(im.clone()),
                },
            ]);
        }
        Ok(vec![base])
    }
    fn finish_writer(&mut self, id: &str) -> Answer {
        let w = self.results.writers.get(id).ok_or("not an active writer")?;
        self.guard_destination(&w.path)?;
        let selection: Vec<_> = (0..w.data.signals.len()).collect();
        if selection.is_empty() {
            return Err("no saved signals".into());
        }
        match w.kind.as_str() {
            "csv" => session::export_csv(&w.path, &w.data, &selection)?,
            "wdf" => {
                let tmp = tempfile::tempdir().map_err(|e| e.to_string())?;
                let raw = tmp.path().join("source.vcd");
                io::write_traces(&raw, &w.data, &selection, "vcd")?;
                let result = crate::wdf_batch::convert(&raw, 0, None, None, w.vendor.as_deref())?;
                session::atomic_write(&w.path, |out| {
                    std::io::copy(&mut std::fs::File::open(&result)?, out).map(|_| ())
                })?;
            }
            "vcd" => io::write_traces(&w.path, &w.data, &selection, "vcd")?,
            _ => return Err("unsupported waveform writer".into()),
        }
        self.results.writers.remove(id);
        Ok(String::new())
    }
    pub(super) fn result_command(&mut self, args: &[&str]) -> Option<Answer> {
        let cmd = *args.first()?;
        if matches!(
            cmd,
            "sx_get_sweep_parameters" | "sx_get_sweep_conditions" | "sx_get_sweep_condition"
        ) {
            if let Some(params) = args.get(1).and_then(|w| self.results.declared.get(*w)) {
                return Some(Ok(if cmd == "sx_get_sweep_parameters" {
                    list(params.iter().map(|p| &p.0))
                } else if cmd == "sx_get_sweep_condition" && args.get(2) != Some(&"0") {
                    String::new()
                } else {
                    let with_name = args.last().is_some_and(|s| {
                        matches!(s.to_ascii_lowercase().as_str(), "withname" | "true" | "1")
                    });
                    let text = params
                        .iter()
                        .map(|p| {
                            if with_name {
                                format!("{}={}", p.0, p.1[0])
                            } else {
                                p.1[0].to_string()
                            }
                        })
                        .collect::<Vec<_>>()
                        .join(" ");
                    if cmd == "sx_get_sweep_conditions" {
                        list([text])
                    } else {
                        text
                    }
                }));
            }
        }
        if !(matches!(
            cmd,
            "sx_get_num_sweeps" | "sx_get_sweep_conditions" | "sx_get_sweep_parameters"
        ) || COMMANDS.contains(&cmd) && !cmd.starts_with("sx_export_")
            || matches!(cmd, "sx_close_sim_file" | "sx_close_wdf")
                && args.get(1).is_some_and(|k| self.results.writing(k)))
        {
            return None;
        }
        Some((|| match args {
            ["sx_load_macro", path] => {
                self.results.macros.load(Path::new(path))?;
                Ok(String::new())
            }
            ["sx_create_bus", name, input] => self.compose_bus(name, input),
            ["sx_add_param", w, name, items] => {
                let wave = self.wave(w)?;
                if matches!(wave.samples, Samples::Loaded(_)) || name.is_empty() {
                    return Err(
                        "select a script-created waveform and name the sweep parameter".into(),
                    );
                }
                let values = items
                    .split_whitespace()
                    .map(number)
                    .collect::<Result<Vec<_>, _>>()?;
                if values.is_empty() {
                    return Err("empty sweep values".into());
                }
                let declared = self.results.declared.entry((*w).into()).or_default();
                if let Some(param) = declared.iter_mut().find(|p| p.0 == *name) {
                    param.1 = values
                } else {
                    declared.push(((*name).into(), values))
                }
                Ok(String::new())
            }

            ["sx_set_data_directory", paths @ ..] if !paths.is_empty() => {
                let dirs = paths
                    .iter()
                    .map(|p| Path::new(p).canonicalize().map_err(|e| e.to_string()))
                    .collect::<Result<Vec<_>, _>>()?;
                if dirs.iter().any(|p| !p.is_dir()) {
                    return Err("invalid data directory".into());
                }
                self.results.dirs = dirs;
                Ok(String::new())
            }
            ["sx_get_current_result_dir"] => self
                .current
                .as_ref()
                .and_then(|f| self.files.get(f))
                .filter(|f| f.path.is_file())
                .and_then(|f| f.path.parent())
                .or_else(|| self.results.dirs.first().map(PathBuf::as_path))
                .map(|p| p.to_string_lossy().into_owned())
                .ok_or("no active result directory".into()),
            ["sx_selected_sim_file"] => Ok(if self.graph.is_some() {
                self.current.as_deref().unwrap_or(NULL)
            } else {
                NULL
            }
            .into()),
            ["sx_reload"] => {
                if let Some(f) = self.current.clone() {
                    self.reload_data(&f)?;
                }
                Ok(String::new())
            }
            ["sx_reload_wdf", id] => self.reload_data(id),
            ["sx_dump_hier", id, rest @ ..] if rest.len() <= 1 => {
                let f = self.file(self.source_id(id)?)?;
                let mut scopes = Vec::new();
                for key in &f.waves {
                    let mut n = self.waves[key].name.split(" · ").next().unwrap_or("");
                    if (n.starts_with("v(") || n.starts_with("i(")) && n.ends_with(')') {
                        n = &n[2..n.len() - 1]
                    }
                    let words = n
                        .split(['.', '/'])
                        .filter(|s| !s.is_empty())
                        .collect::<Vec<_>>();
                    for j in 1..words.len() {
                        let s = words[..j].join("/");
                        if !scopes.contains(&s) {
                            scopes.push(s)
                        }
                    }
                }
                if let Some(p) = rest.first() {
                    let p = Path::new(p);
                    self.guard_destination(p)?;
                    session::atomic_write(p, |w| {
                        for s in &scopes {
                            writeln!(w, "{s}")?;
                        }
                        Ok(())
                    })?;
                    Ok(String::new())
                } else {
                    Ok(list(scopes))
                }
            }
            ["sx_get_op_parameters" | "sx_get_op_values" | "sx_get_op_value", id, instance, opt @ ..] =>
            {
                let f = self.file(self.source_id(id)?)?;
                let mut cols = Vec::new();
                if f.unit == "sample" && f.title.starts_with("Spectre OP") {
                    for k in &f.waves {
                        let w = &self.waves[k];
                        if let Some((name, field)) = w.name.rsplit_once('.') {
                            if name.eq_ignore_ascii_case(instance) && !w.x().is_empty() {
                                cols.push((field, w.val(0)));
                            }
                        }
                    }
                }
                match (cmd, opt) {
                    ("sx_get_op_parameters", []) => Ok(list(cols.iter().map(|p| p.0))),
                    ("sx_get_op_values", []) => Ok(list(cols.iter().map(|p| &p.1))),
                    ("sx_get_op_value", [p]) => Ok(cols
                        .into_iter()
                        .find(|e| e.0.eq_ignore_ascii_case(p))
                        .map(|e| e.1)
                        .unwrap_or_default()),
                    _ => Err("invalid operating-point query".into()),
                }
            }
            ["wvs_vendor_backend"] => Ok(match &self.results.vendor {
                None => "off".into(),
                Some(None) => "local".into(),
                Some(Some(h)) => list(["ssh", h]),
            }),
            ["wvs_vendor_backend", opt @ ("local" | "off")] => {
                self.results.vendor = (*opt == "local").then_some(None);
                Ok(String::new())
            }
            ["wvs_vendor_backend", "ssh", host]
                if !host.starts_with('-')
                    && host
                        .chars()
                        .all(|c| c.is_ascii_alphanumeric() || "@._-".contains(c)) =>
            {
                self.results.vendor = Some(Some((*host).into()));
                Ok(String::new())
            }
            ["sx_open_sim_file_write" | "sx_write_open", p] => {
                let p = Path::new(p);
                self.guard_destination(p)?;
                let kind = if cmd == "sx_write_open" {
                    "wdf".into()
                } else {
                    p.extension()
                        .and_then(|v| v.to_str())
                        .unwrap_or("")
                        .to_ascii_lowercase()
                };
                if !matches!(kind.as_str(), "wdf" | "csv" | "vcd") {
                    return Err("supported output formats: CSV, VCD and licensed WDF".into());
                }
                let vendor = if kind == "wdf" {
                    self.results
                        .vendor
                        .clone()
                        .ok_or("select a licensed converter with wvs_vendor_backend")?
                } else {
                    None
                };
                let key = self.handle("writer");
                self.results.writers.insert(
                    key.clone(),
                    Writer {
                        path: p.into(),
                        kind,
                        vendor,
                        data: Dataset {
                            name: "Saved waveforms".into(),
                            unit: String::new(),
                            signals: vec![],
                        },
                    },
                );
                Ok(key)
            }
            ["sx_save_signal" | "sx_write_add_signal", dst, src, opts @ ..]
                if opts.is_empty() || *opts == ["-noprefix"] =>
            {
                let key = self.resolve_waves(src)?.remove(0);
                let wave = self.wave(&key)?;
                let unit = wave.unit.clone();
                let signals = Self::saved_signal(wave, !opts.is_empty())?;
                let w = self.results.writers.get_mut(*dst).ok_or("unknown writer")?;
                if !w.data.signals.is_empty() && w.data.unit != unit {
                    return Err("writer needs one axis unit".into());
                }
                if signals.len() > 1 && w.kind != "csv" {
                    return Err("complex signals require a CSV writer".into());
                }
                w.data.unit = unit;
                w.data.signals.extend(signals);
                Ok(if cmd == "sx_save_signal" { "1" } else { "" }.into())
            }
            ["sx_write_close" | "sx_close_wdf" | "sx_close_sim_file", id] => self.finish_writer(id),
            ["wvs_transport_samples", w] => self.wave(w)?.pairs(&["-out", "xy"], 17),
            ["wvs_source_sweep_index", w] => {
                let f = self.source_id(w)?;
                Ok(self
                    .sweep_members(f)
                    .iter()
                    .position(|k| k.as_str() == f)
                    .unwrap_or(0)
                    .to_string())
            }
            ["sx_wf_totimedomain", w, "-range", range, "-interval", step]
            | ["sx_wf_totimedomain", w, "-interval", step, "-range", range] => {
                self.time_domain(w, range, step)
            }
            ["sx_compare_waveform", a, b, opt @ ..] => self.difference_wave(a, b, opt),
            ["sx_check_waveform", rule, report] => {
                let out = Path::new(report);
                self.guard_destination(out)?;
                crate::compare::run(Path::new(rule), Some(out), false)?;
                Ok(String::new())
            }
            ["sx_cputime"] => process::cpu(self.started.elapsed()),
            ["sx_mem"] => process::memory(),
            _ => self.sweep_query(args),
        })())
    }
}
