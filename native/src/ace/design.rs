//! SPICE design handles and local, hierarchy-aware schematic queries.
mod diagnostics;
mod measure;
mod net;
mod output;
use super::{list, Answer, State, NULL};
use net::{full, norm, scalar, wave_key, Device, Graph, Scope};
use std::{
    collections::BTreeMap,
    path::{Path, PathBuf},
};

pub(super) const COMMANDS: &[&str] = &[
    "sx_open_err_file",
    "wvs_error_report_rows",
    "sx_import_design",
    "sx_current_design",
    "sx_design_dir",
    "sx_design_scope",
    "sx_design_signal",
    "sx_get_instance_definition",
    "sx_get_instance_parameter",
    "sx_get_wave_schematic_name",
    "sx_dump_connections",
    "sx_param_report",
    "sx_report_net_wl",
    "sx_bind_waveform",
    "sx_show_connections",
    "sx_show_parasitic",
    "sx_trace_connection",
    "sx_write_flatten_netlist",
    "sx_extract_PWL_source",
    "sx_convert_stimuli",
    "sx_extract_meas",
    "sx_hspice_measure",
];
pub(super) struct Designs {
    entries: BTreeMap<String, Design>,
    reports: BTreeMap<String, Vec<diagnostics::Row>>,
    active: String,
    dir: PathBuf,
}
impl Default for Designs {
    fn default() -> Self {
        Self {
            entries: BTreeMap::new(),
            reports: BTreeMap::new(),
            active: String::new(),
            dir: std::env::current_dir().unwrap_or_else(|_| PathBuf::from(".")),
        }
    }
}
impl Designs {
    pub(super) fn is_object(&self, id: &str) -> bool {
        self.entries.contains_key(id) || self.reports.contains_key(id)
    }
    fn id(&self, name: &str) -> Option<String> {
        if self.entries.contains_key(name) {
            Some(name.into())
        } else {
            self.entries
                .iter()
                .find(|(_, d)| {
                    d.name.eq_ignore_ascii_case(name)
                        || d.graph
                            .path
                            .file_name()
                            .is_some_and(|f| f.to_string_lossy().eq_ignore_ascii_case(name))
                })
                .map(|(id, _)| id.clone())
        }
    }
}
struct Design {
    name: String,
    graph: Graph,
    scope: String,
    bound: Option<String>,
}
impl Design {
    fn scope_name(&self, label: &str) -> Result<String, String> {
        let n = norm(label);
        let (first, rest) = n.split_once('/').unwrap_or((&n, ""));
        let root = first.is_empty()
            || [
                "top",
                "topcell",
                &self.name,
                self.graph
                    .path
                    .file_stem()
                    .and_then(|p| p.to_str())
                    .unwrap_or(""),
            ]
            .iter()
            .any(|k| first.eq_ignore_ascii_case(k));
        if root && rest.is_empty() {
            return Ok(String::new());
        }
        let n = if root { rest } else { &n };
        let relative = norm(&full(&self.scope, n));
        for choice in [
            if root || label.starts_with('/') {
                n
            } else {
                &relative
            },
            n,
        ] {
            if let Some(k) = self.graph.scopes.keys().find(|k| norm(k) == choice) {
                return Ok(k.clone());
            }
        }
        Err(format!("unknown design scope {label}"))
    }
    fn resolve(&self, name: &str) -> Result<&String, String> {
        let key = wave_key(name).ok_or("expected a voltage or net name")?;
        if let Some(value) = self.graph.scopes[&self.scope].nets.get(&key) {
            return Ok(value);
        }
        self.graph
            .names
            .get(&key)
            .filter(|set| set.len() == 1)
            .and_then(|set| set.first())
            .ok_or_else(|| format!("ambiguous or unknown net {name}"))
    }
    fn dev(&self, q: &str) -> Result<(&str, &Scope, &Device), String> {
        let normal = norm(q);
        let (scope, key) = if let Some((p, k)) = normal.rsplit_once('/') {
            (self.scope_name(p)?, k)
        } else {
            (self.scope.clone(), normal.as_str())
        };
        let (path, scope) = self
            .graph
            .scopes
            .get_key_value(&scope)
            .ok_or("unknown scope")?;
        let mut matches = scope
            .devices
            .iter()
            .filter(|d| d.name.eq_ignore_ascii_case(key));
        let found = matches
            .next()
            .ok_or_else(|| format!("unknown device {q}"))?;
        if matches.next().is_some() {
            return Err(format!("ambiguous device {q}"));
        }
        Ok((path, scope, found))
    }
    fn values(&self, path: &str, scope: &Scope, d: &Device) -> BTreeMap<String, String> {
        let mut params = d.params.clone();
        if let Some(child) = self.graph.scopes.get(&full(path, &d.name)) {
            for (k, v) in &child.env {
                if child.declared.contains(k) || d.params.contains_key(k) {
                    params.insert(k.clone(), v.to_string());
                }
            }
        } else if matches!(d.kind.as_str(), "R" | "L" | "C") {
            if let Some(v) = d.tail.first().filter(|s| !s.contains('=')) {
                params.insert(d.kind.to_lowercase(), v.clone());
            }
        }
        params
            .into_iter()
            .map(|(k, v)| {
                let out = scalar(&v, &scope.env).map(|n| n.to_string()).unwrap_or(v);
                (k, out)
            })
            .collect()
    }
    fn parameter_rows(&self, name: &str, mode: &str) -> Answer {
        let net = self.resolve(name)?;
        let mut rows = vec![];
        for (path, scope) in &self.graph.scopes {
            for d in &scope.devices {
                if d.pins.is_empty()
                    || !d
                        .nodes
                        .iter()
                        .any(|n| scope.nets.get(&n.to_lowercase()) == Some(net))
                {
                    continue;
                }
                let label = full(path, &d.name);
                let vals = self.values(path, scope, d);
                match mode {
                    "wl" if d.kind == "M" => rows.push(list([
                        label,
                        vals.get("w").cloned().unwrap_or_default(),
                        vals.get("l").cloned().unwrap_or_default(),
                        vals.get("m").cloned().unwrap_or_default(),
                    ])),
                    "rc" if matches!(d.kind.as_str(), "R" | "C") => {
                        let a = &scope.nets[&d.nodes[0].to_lowercase()];
                        let b = &scope.nets[&d.nodes[1].to_lowercase()];
                        if let Some(value) = vals
                            .get(&d.kind.to_lowercase())
                            .filter(|s| s.parse::<f64>().is_ok())
                        {
                            rows.push(list([
                                label.as_str(),
                                &d.kind,
                                if a == net { b } else { a },
                                value,
                                &d.at,
                            ]));
                        }
                    }
                    "param" => {
                        for (k, v) in vals {
                            let expr = d
                                .params
                                .get(&k)
                                .or_else(|| d.tail.first())
                                .map_or("", String::as_str);
                            rows.push(list([&label, &k, expr, &v, &d.at]));
                        }
                    }
                    _ => (),
                }
            }
        }
        Ok(list(rows))
    }
}
pub(super) fn dispatch(s: &mut State, args: &[&str]) -> Option<Answer> {
    if let ["sx_close_sim_file", id] = args {
        if s.designs.reports.remove(*id).is_some() {
            return Some(Ok(String::new()));
        }
    }
    if !args.first().is_some_and(|op| COMMANDS.contains(op)) {
        return None;
    }
    Some(run(s, args))
}
fn run(s: &mut State, args: &[&str]) -> Answer {
    match args {
        ["sx_open_err_file", path] => {
            let rows = diagnostics::read(Path::new(path))?;
            let id = s.handle("report");
            s.designs.reports.insert(id.clone(), rows);
            return Ok(id);
        }
        ["wvs_error_report_rows", id] => {
            let rows = s
                .designs
                .reports
                .get(*id)
                .ok_or("unknown diagnostic report")?;
            return Ok(list(rows.iter().map(|r| list(r.iter()))));
        }
        [op @ ("sx_open_err_file" | "wvs_error_report_rows"), ..] => {
            return Err(format!("expected one argument for {op}"));
        }
        ["sx_current_design"] => {
            return Ok(if s.designs.active.is_empty() {
                NULL.into()
            } else {
                s.designs.active.clone()
            })
        }
        ["sx_current_design", name] => {
            s.designs.active = s.designs.id(name).ok_or("unknown design")?;
            return Ok(s.designs.active.clone());
        }
        ["sx_design_dir", dir] => {
            let path = s
                .designs
                .dir
                .join(dir)
                .canonicalize()
                .map_err(|e| e.to_string())?;
            if !path.is_dir() {
                return Err("design directory not found".into());
            }
            s.designs.dir = path;
            return Ok(String::new());
        }
        ["sx_import_design", opts @ ..] => {
            if opts.len() % 2 != 0 {
                return Err("expected -spice FILE and optional -design NAME".into());
            }
            let mut spice = None;
            let mut name = None;
            for o in opts.chunks_exact(2) {
                match o[0] {
                    "-spice" => spice = Some(o[1]),
                    "-design" => name = Some(o[1]),
                    _ => return Err(format!("unknown import option {}", o[0])),
                }
            }
            let graph = Graph::read(&s.designs.dir.join(spice.ok_or("missing -spice FILE")?))?;
            let name = name
                .unwrap_or_else(|| {
                    graph
                        .path
                        .file_stem()
                        .and_then(|s| s.to_str())
                        .unwrap_or("design")
                })
                .to_owned();
            let id = s.designs.id(&name).unwrap_or_else(|| s.handle("design"));
            s.designs.active = id.clone();
            s.designs.entries.insert(
                id.clone(),
                Design {
                    name,
                    graph,
                    scope: String::new(),
                    bound: None,
                },
            );
            return Ok(id);
        }
        ["sx_bind_waveform", design, source] => {
            let Some(id) = s.designs.id(design) else {
                return Ok(format!("Can't find design {design}!"));
            };
            let mut result = String::new();
            let handle = if s.files.contains_key(*source) {
                (*source).to_owned()
            } else {
                let Ok(path) = Path::new(source).canonicalize() else {
                    return Ok(list([NULL, &format!("Can't find waveform file {source}!")]));
                };
                if let Some(h) = s.order.iter().find(|h| s.files[*h].path == path) {
                    h.clone()
                } else {
                    s.open(source)?;
                    let h = s
                        .order
                        .iter()
                        .find(|h| s.files[*h].path == path)
                        .ok_or("file has no waveforms")?
                        .clone();
                    result = h.clone();
                    h
                }
            };
            s.designs.entries.get_mut(&id).unwrap().bound = Some(handle);
            return Ok(result);
        }
        ["sx_hspice_measure", args @ ..] => return measure::run(s, args),
        ["sx_get_wave_schematic_name", _] if s.designs.active.is_empty() => {
            return Ok(String::new())
        }
        _ => (),
    }
    let d = s
        .designs
        .entries
        .get(&s.designs.active)
        .ok_or("no active SPICE design")?;
    match args {
        ["sx_design_scope", name] => {
            let next = d.scope_name(name)?;
            s.designs.entries.get_mut(&s.designs.active).unwrap().scope = next;
            Ok(String::new())
        }
        ["sx_get_instance_definition", n] => Ok(d.dev(n)?.2.kind.clone()),
        ["sx_get_instance_parameter", n, k] => {
            let (p, scope, dev) = d.dev(n)?;
            d.values(p, scope, dev)
                .remove(&k.to_lowercase())
                .ok_or_else(|| format!("{n} has no parameter {k}"))
        }
        ["sx_dump_connections" | "sx_show_connections", n] => Ok(list(
            d.graph
                .links
                .get(d.resolve(n)?)
                .into_iter()
                .flatten()
                .map(|(dev, pin, at)| list([dev, pin, at])),
        )),
        ["sx_trace_connection", n] => Ok(list(&d.graph.aliases[d.resolve(n)?])),
        ["sx_show_parasitic", n] => d.parameter_rows(n, "rc"),
        ["sx_report_net_wl", n] => d.parameter_rows(n, "wl"),
        ["sx_param_report"] => Ok(list(
            d.graph.scopes[&d.scope]
                .env
                .iter()
                .map(|(k, n)| list([k.as_str(), &n.to_string()])),
        )),
        ["sx_param_report", name] => {
            if let Ok((p, scope, dev)) = d.dev(name) {
                Ok(list(
                    d.values(p, scope, dev)
                        .into_iter()
                        .map(|(k, v)| list([k, v])),
                ))
            } else {
                d.parameter_rows(name, "param")
            }
        }
        ["sx_design_signal", n] => {
            let Ok(net) = d.resolve(n) else {
                return Ok(String::new());
            };
            let Some(file) = d
                .bound
                .as_ref()
                .or(s.current.as_ref())
                .and_then(|h| s.files.get(h))
            else {
                return Ok(String::new());
            };
            Ok(list(file.waves.iter().filter(|w| {
                wave_key(&s.waves[*w].name)
                    .and_then(|k| d.graph.names.get(&k))
                    .is_some_and(|v| v.len() == 1 && v.contains(net))
            })))
        }
        ["sx_get_wave_schematic_name", wave] => {
            let found = wave_key(&s.wave(wave)?.name)
                .and_then(|k| d.graph.names.get(&k))
                .and_then(|g| if g.len() == 1 { g.first() } else { None })
                .and_then(|k| d.graph.aliases.get(k));
            Ok(found
                .and_then(|a| {
                    a.iter()
                        .find(|s| s.rsplit_once('/').map_or("", |(p, _)| p) == d.scope)
                        .or(a.first())
                })
                .cloned()
                .unwrap_or_default())
        }
        ["sx_write_flatten_netlist", p] => output::flatten(&d.graph, Path::new(p)),
        ["sx_extract_meas", p] => output::measures(&d.graph, Path::new(p)),
        ["sx_extract_PWL_source", p] => output::stimuli(&d.graph, Path::new(p), None),
        ["sx_convert_stimuli", p, rest @ ..] if rest.len() < 2 => output::stimuli(
            &d.graph,
            Path::new(p),
            Some(rest.first().copied().unwrap_or("200n")),
        ),
        _ => Err("invalid SPICE design command arguments".into()),
    }
}

#[cfg(test)]
mod tests;
