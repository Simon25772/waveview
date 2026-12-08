use crate::ace::formula::{evaluate, Value};
use std::{
    collections::{BTreeMap, BTreeSet},
    fs,
    path::{Path, PathBuf},
};
pub(super) type Env = BTreeMap<String, f64>;
pub(super) type Params = BTreeMap<String, String>;
#[derive(Clone)]
pub(super) struct Device {
    pub name: String,
    pub kind: String,
    pub nodes: Vec<String>,
    pub pins: Vec<String>,
    pub tail: Vec<String>,
    pub params: Params,
    pub at: String,
}
#[derive(Clone, Default)]
struct Cell {
    ports: Vec<String>,
    params: Params,
    devices: Vec<Device>,
    measures: Vec<String>,
}
#[derive(Default)]
pub(super) struct Scope {
    pub nets: BTreeMap<String, String>,
    pub env: Env,
    pub declared: BTreeSet<String>,
    pub devices: Vec<Device>,
    pub measures: Vec<String>,
}
#[derive(Default)]
pub(super) struct Graph {
    pub path: PathBuf,
    pub sources: BTreeSet<PathBuf>,
    pub scopes: BTreeMap<String, Scope>,
    pub aliases: BTreeMap<String, Vec<String>>,
    pub names: BTreeMap<String, BTreeSet<String>>,
    pub links: BTreeMap<String, Vec<(String, String, String)>>,
    pub notes: Vec<String>,
    pub controls: Vec<(String, String)>,
}
pub(super) fn full(path: &str, name: &str) -> String {
    if path.is_empty() {
        name.into()
    } else {
        format!("{path}/{name}")
    }
}
pub(super) fn norm(s: &str) -> String {
    s.trim()
        .replace('\\', "")
        .replace('<', "[")
        .replace('>', "]")
        .split(['/', ':', '.'])
        .filter(|s| !s.is_empty())
        .collect::<Vec<_>>()
        .join("/")
        .to_lowercase()
}
pub(super) fn wave_key(s: &str) -> Option<String> {
    let s = s.split(" · ").next()?.trim();
    if s.get(..2).is_some_and(|p| p.eq_ignore_ascii_case("v("))
        && s.ends_with(')')
        && !s[2..s.len() - 1].contains([',', '(', ')'])
    {
        Some(norm(&s[2..s.len() - 1]))
    } else if !s.starts_with('@') && !s.contains(['(', ')']) {
        Some(norm(s))
    } else {
        None
    }
}
pub(super) fn tokens(s: &str) -> Vec<String> {
    let mut out = vec![];
    let mut current = String::new();
    let mut quote = None;
    let mut group = 0;
    for c in s.chars() {
        if quote == Some(c) {
            current.push(c);
            quote = None;
            continue;
        }
        if quote.is_none() {
            match c {
                '\'' | '"' => quote = Some(c),
                '(' | '{' => group += 1,
                ')' | '}' => group = (group - 1).max(0),
                c if c.is_whitespace() && group == 0 => {
                    if !current.is_empty() {
                        out.push(std::mem::take(&mut current));
                    }
                    continue;
                }
                _ => (),
            }
        }
        current.push(c);
    }
    if !current.is_empty() {
        out.push(current);
    }
    // SPICE permits "name = expression", including spaced quoted expressions.
    let mut words: Vec<String> = vec![];
    let mut it = out.into_iter().peekable();
    while let Some(mut w) = it.next() {
        if matches!(
            w.to_ascii_uppercase().as_str(),
            "PWL" | "PULSE" | "SIN" | "EXP" | "SFFM"
        ) && it.peek().is_some_and(|next| next.starts_with('('))
        {
            w.push_str(&it.next().unwrap());
        }
        if w == "=" && !words.is_empty() {
            let last = words.last_mut().unwrap();
            last.push('=');
            last.push_str(&it.next().unwrap_or_default());
        } else {
            if w.ends_with('=') {
                w.push_str(&it.next().unwrap_or_default());
            }
            words.push(w);
        }
    }
    words
}
fn params(v: &[String]) -> Params {
    v.iter()
        .filter_map(|s| {
            s.split_once('=')
                .filter(|(k, _)| k.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'_'))
        })
        .map(|(k, v)| (k.to_lowercase(), v.into()))
        .collect()
}
pub(super) fn scalar(raw: &str, env: &Env) -> Result<f64, String> {
    let v = raw.trim().trim_matches(['\'', '"', '{', '}']);
    if let Ok(n) = crate::io::engineering(v) {
        if n.is_finite() {
            return Ok(n);
        }
    }
    let v = v.replace("**", "^");
    match evaluate(
        &v,
        |n, _| {
            env.get(&n.to_lowercase())
                .copied()
                .map(Value::Real)
                .ok_or_else(|| format!("unknown parameter {n}"))
        },
        |_, _| Err("RF in SPICE parameter".into()),
    )? {
        Value::Real(n) if n.is_finite() => Ok(n),
        _ => Err(format!("unresolved SPICE expression {raw}")),
    }
}
fn resolve(defs: &Params, env: &Env) -> Env {
    let mut result = env.clone();
    let mut remaining = defs.clone();
    while !remaining.is_empty() {
        let before = remaining.len();
        remaining.retain(|k, v| {
            if let Ok(n) = scalar(v, &result) {
                result.insert(k.clone(), n);
                false
            } else {
                true
            }
        });
        if before == remaining.len() {
            break;
        }
    }
    result
}
fn devices(w: &[String], at: &str) -> Option<Device> {
    let name = w.first()?;
    let k = name.chars().next()?.to_ascii_uppercase();
    let pos = w[1..]
        .iter()
        .take_while(|s| !s.contains('=') && !s.eq_ignore_ascii_case("params:"))
        .count();
    let p: &[&str] = match k {
        'R' | 'C' | 'L' | 'V' | 'I' | 'B' | 'F' | 'H' => &["+", "−"],
        'D' => &["A", "K"],
        'M' => &["D", "G", "S", "B"],
        'J' => &["D", "G", "S"],
        'Q' if pos >= 5 && !w[5].starts_with(|c: char| c.is_ascii_digit() || c == '.') => {
            &["C", "B", "E", "SUB"]
        }
        'Q' => &["C", "B", "E"],
        'E' | 'G' | 'S' => &["+", "−", "C+", "C−"],
        'T' => &["1+", "1−", "2+", "2−"],
        'X' if pos >= 1 => &[],
        _ => return None,
    };
    let n = if k == 'X' { pos - 1 } else { p.len() };
    if w.len() <= n {
        return None;
    }
    let kind = if k == 'X' {
        w.get(n + 1)?.clone()
    } else {
        k.to_string()
    };
    Some(Device {
        name: name.clone(),
        kind,
        nodes: w[1..=n].to_vec(),
        pins: p.iter().map(|s| s.to_string()).collect(),
        tail: w[n + 1..].to_vec(),
        params: params(&w[n + 1..]),
        at: at.into(),
    })
}
fn cards(
    path: &Path,
    stack: &mut Vec<PathBuf>,
    graph: &mut Graph,
    into: &mut Vec<(String, String)>,
) -> Result<(), String> {
    let path = path
        .canonicalize()
        .map_err(|e| format!("{}: {e}", path.display()))?;
    if stack.len() >= 32 || stack.contains(&path) {
        return Err(format!("recursive SPICE include {}", path.display()));
    }
    graph.sources.insert(path.clone());
    stack.push(path.clone());
    let bytes = fs::read(&path).map_err(|e| format!("{}: {e}", path.display()))?;
    let raw = String::from_utf8_lossy(&bytes);
    let mut lines: Vec<(String, String)> = Vec::new();
    for (i, s) in raw.trim_start_matches('\u{feff}').lines().enumerate() {
        let mut s = s.trim();
        if s.is_empty() || s.starts_with(['*', ';']) || s.starts_with("//") {
            continue;
        }
        for sep in [" $", " ;", " //"] {
            s = s.split_once(sep).map_or(s, |(before, _)| before);
        }
        if let Some(next) = s.strip_prefix('+') {
            if let Some((_, body)) = lines.last_mut() {
                body.push(' ');
                body.push_str(next.trim());
                continue;
            }
        }
        lines.push((
            format!("{}:{}", path.file_name().unwrap().to_string_lossy(), i + 1),
            s.into(),
        ));
    }
    for (at, body) in lines {
        let w = tokens(&body);
        let Some(op) = w.first() else {
            continue;
        };
        if matches!(op.to_lowercase().as_str(), ".inc" | ".include") {
            let Some(name) = w.get(1) else {
                graph.notes.push(format!("{at}: missing include name"));
                continue;
            };
            let dest = path.parent().unwrap().join(name.trim_matches(['\'', '"']));
            if dest.is_file() {
                cards(&dest, stack, graph, into)?
            } else {
                graph
                    .notes
                    .push(format!("{at}: missing include {}", dest.display()));
            }
        } else {
            into.push((at, body));
        }
    }
    stack.pop();
    Ok(())
}
impl Graph {
    pub fn read(path: &Path) -> Result<Self, String> {
        let mut graph = Graph {
            path: path.canonicalize().map_err(|e| e.to_string())?,
            ..Default::default()
        };
        let mut records = vec![];
        cards(path, &mut vec![], &mut graph, &mut records)?;
        let mut cells = BTreeMap::from([(String::new(), Cell::default())]);
        let mut key = String::new();
        let mut global = BTreeSet::from(["0".into()]);
        let mut skip = 0;
        for (at, line) in records {
            let w = tokens(&line);
            let Some(first) = w.first() else {
                continue;
            };
            let op = first.to_ascii_lowercase();
            if matches!(op.as_str(), ".control" | ".if" | ".lib") {
                graph.notes.push(format!("{at}: unsupported block {line}"));
                if op != ".lib" || w.len() == 2 {
                    skip += 1;
                }
                continue;
            }
            if matches!(op.as_str(), ".endc" | ".endif" | ".endl") {
                skip = (skip - 1).max(0);
                continue;
            }
            if skip > 0 {
                continue;
            }
            let cell = cells.get_mut(&key).unwrap();
            match op.as_str() {
                ".subckt" if w.len() >= 2 => {
                    if !key.is_empty() {
                        return Err(format!("nested subcircuit at {at}"));
                    }
                    key = w[1].to_ascii_lowercase();
                    let c = Cell {
                        ports: w[2..]
                            .iter()
                            .take_while(|s| !s.contains('=') && !s.eq_ignore_ascii_case("params:"))
                            .cloned()
                            .collect(),
                        params: params(&w[2..]),
                        ..Default::default()
                    };
                    if cells.insert(key.clone(), c).is_some() {
                        return Err(format!("duplicate subcircuit at {at}"));
                    }
                }
                ".ends" => key.clear(),
                ".param" => cell.params.extend(params(&w[1..])),
                ".global" => global.extend(w[1..].iter().map(|s| s.to_ascii_lowercase())),
                ".meas" | ".measure" => {
                    cell.measures.push(line.clone());
                    graph.controls.push((at, line));
                }
                ".end" => (),
                ".tran" | ".ac" | ".dc" | ".op" | ".print" | ".probe" | ".save" | ".option"
                | ".options" => graph.controls.push((at, line)),
                _ if op.starts_with('.') => graph
                    .notes
                    .push(format!("{at}: unsupported directive {line}")),
                _ => {
                    if let Some(d) = devices(&w, &at) {
                        cell.devices.push(d);
                    } else if !at.ends_with(":1") {
                        graph.notes.push(format!("{at}: unsupported device {line}"));
                    }
                }
            }
        }
        graph.expand(
            &cells,
            &global,
            "",
            "",
            "",
            BTreeMap::new(),
            resolve(&cells[""].params, &Env::new()),
            &mut vec![],
        )?;
        Ok(graph)
    }
    fn expand(
        &mut self,
        cells: &BTreeMap<String, Cell>,
        globals: &BTreeSet<String>,
        key: &str,
        path: &str,
        short: &str,
        mapped: BTreeMap<String, String>,
        env: Env,
        stack: &mut Vec<String>,
    ) -> Result<(), String> {
        let cell = &cells[key];
        let mut scope = Scope {
            env,
            declared: cell.params.keys().cloned().collect(),
            devices: cell.devices.clone(),
            measures: cell.measures.clone(),
            ..Default::default()
        };
        for local in cell
            .ports
            .iter()
            .chain(cell.devices.iter().flat_map(|d| &d.nodes))
        {
            let lower = local.to_lowercase();
            if scope.nets.contains_key(&lower) {
                continue;
            }
            let physical = if globals.contains(&lower) || lower.ends_with('!') {
                lower.clone()
            } else {
                mapped
                    .get(&lower)
                    .cloned()
                    .unwrap_or_else(|| full(path, &lower))
            };
            scope.nets.insert(lower, physical.clone());
            self.aliases
                .entry(physical.clone())
                .or_default()
                .push(full(path, local));
            for n in [full(path, local), full(short, local)] {
                self.names
                    .entry(norm(&n))
                    .or_default()
                    .insert(physical.clone());
            }
        }
        stack.push(key.into());
        for d in &cell.devices {
            let child = cells
                .get(&d.kind.to_ascii_lowercase())
                .filter(|_| d.pins.is_empty());
            for (i, node) in d.nodes.iter().enumerate() {
                let physical = &scope.nets[&node.to_lowercase()];
                let pin = d
                    .pins
                    .get(i)
                    .or_else(|| child.and_then(|sub| sub.ports.get(i)))
                    .cloned()
                    .unwrap_or_else(|| format!("pin{}", i + 1));
                self.links.entry(physical.clone()).or_default().push((
                    full(path, &d.name),
                    pin,
                    d.at.clone(),
                ));
            }
            if d.pins.is_empty() {
                let childkey = d.kind.to_ascii_lowercase();
                let Some(sub) = child.filter(|c| {
                    c.ports.len() == d.nodes.len() && !stack.contains(&childkey) && stack.len() < 64
                }) else {
                    self.notes
                        .push(format!("{}: cannot expand {}", d.at, d.name));
                    continue;
                };
                let mut env = scope.env.clone();
                for (k, v) in &d.params {
                    if let Ok(n) = scalar(v, &scope.env) {
                        env.insert(k.clone(), n);
                    } else {
                        self.notes.push(format!("{}: unresolved {k}={v}", d.at));
                    }
                }
                let defaults = sub
                    .params
                    .iter()
                    .filter(|(k, _)| !d.params.contains_key(*k))
                    .map(|(k, v)| (k.clone(), v.clone()))
                    .collect::<Params>();
                for k in defaults.keys() {
                    env.remove(k);
                }
                let env = resolve(&defaults, &env);
                let mapping = sub
                    .ports
                    .iter()
                    .zip(&d.nodes)
                    .map(|(p, n)| (p.to_lowercase(), scope.nets[&n.to_lowercase()].clone()))
                    .collect();
                let alias = d
                    .name
                    .strip_prefix('X')
                    .or_else(|| d.name.strip_prefix('x'))
                    .unwrap_or(&d.name);
                self.expand(
                    cells,
                    globals,
                    &childkey,
                    &full(path, &d.name),
                    &full(short, alias),
                    mapping,
                    env,
                    stack,
                )?;
            }
        }
        stack.pop();
        if self.scopes.insert(path.into(), scope).is_some() {
            return Err(format!("duplicate hierarchy {path}"));
        }
        Ok(())
    }
}
