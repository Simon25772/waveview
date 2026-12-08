use super::{
    net::{full, scalar, Device, Env, Graph, Scope},
    Answer,
};
use std::{
    collections::{BTreeMap, BTreeSet},
    fmt::Write as _,
    io::Write,
    path::Path,
};
pub(super) fn save(graph: &Graph, path: &Path, text: &str) -> Answer {
    crate::session::check_destination(path, graph.sources.iter().map(|p| p.as_path()))?;
    crate::session::atomic_write(path, |f| f.write_all(text.as_bytes()))?;
    Ok(String::new())
}
#[derive(Default)]
struct Source {
    dc: Option<f64>,
    ac: Vec<f64>,
    wave: Option<(String, Vec<f64>)>,
}
fn source(d: &Device, env: &Env) -> Result<Source, String> {
    let mut out = Source::default();
    let mut i = 0;
    while i < d.tail.len() {
        let w = &d.tail[i];
        i += 1;
        let lower = w.to_ascii_lowercase();
        if lower == "dc" {
            out.dc = Some(scalar(d.tail.get(i).ok_or("missing DC value")?, env)?);
            i += 1;
        } else if lower == "ac" {
            out.ac
                .push(scalar(d.tail.get(i).ok_or("missing AC magnitude")?, env)?);
            i += 1;
            if let Some(phase) = d.tail.get(i).and_then(|t| scalar(t, env).ok()) {
                out.ac.push(phase);
                i += 1;
            }
        } else if let Some((kind, body)) = w
            .split_once('(')
            .and_then(|(k, b)| b.strip_suffix(')').map(|v| (k.to_ascii_uppercase(), v)))
        {
            if !matches!(kind.as_str(), "PWL" | "PULSE" | "SIN" | "EXP" | "SFFM")
                || out.wave.is_some()
            {
                return Err(format!("unsupported stimulus {} at {}", w, d.at));
            }
            let vals = body
                .replace(',', " ")
                .split_whitespace()
                .map(|v| scalar(v, env))
                .collect::<Result<Vec<_>, _>>()?;
            if kind == "PWL"
                && (vals.len() < 2
                    || vals.len() % 2 != 0
                    || vals
                        .chunks_exact(2)
                        .map(|r| r[0])
                        .collect::<Vec<_>>()
                        .windows(2)
                        .any(|p| p[0] > p[1]))
            {
                return Err(format!("invalid PWL stimulus at {}", d.at));
            }
            out.wave = Some((kind, vals));
        } else if i == 1 {
            out.dc = Some(scalar(w, env)?);
        } else {
            return Err(format!("unsupported stimulus term {w} at {}", d.at));
        }
    }
    if out.dc.is_none() && out.wave.is_none() && out.ac.is_empty() {
        return Err(format!("missing source value at {}", d.at));
    }
    Ok(out)
}
fn values(v: &[f64]) -> String {
    v.iter()
        .map(ToString::to_string)
        .collect::<Vec<_>>()
        .join(" ")
}
pub(super) fn stimuli(g: &Graph, path: &Path, span: Option<&str>) -> Answer {
    let mut text = String::new();
    if let Some(t) = span {
        let end = scalar(t, &Env::new())?;
        if end <= 0. {
            return Err("stimulus duration must be positive".into());
        }
        writeln!(text, "#format stimulus {end}").unwrap();
    }
    for (p, s) in &g.scopes {
        for d in &s.devices {
            if !matches!(d.kind.as_str(), "V" | "I") {
                continue;
            }
            let a = source(d, &s.env)?;
            let label = full(p, &d.name).replace('/', ".");
            if span.is_some() {
                let (kind, points) = a
                    .wave
                    .unwrap_or_else(|| ("PWL".into(), vec![0., a.dc.unwrap_or(0.)]));
                writeln!(
                    text,
                    "{label} {} {kind} DC={} {}",
                    d.kind,
                    a.dc.map_or_else(|| "NA".into(), |x| x.to_string()),
                    values(&points)
                )
                .unwrap();
            } else if let Some((shape, knots)) = a.wave.filter(|(k, _)| k == "PWL") {
                let nodes = d
                    .nodes
                    .iter()
                    .map(|n| s.nets[&n.to_lowercase()].replace('/', "."))
                    .collect::<Vec<_>>()
                    .join(" ");
                writeln!(text, "{label} {nodes} {shape}({})", values(&knots)).unwrap();
            }
        }
    }
    save(g, path, &text)
}
fn alias(name: &str, prefix: &str, used: &mut BTreeSet<String>) -> String {
    let raw = if name.contains('/') {
        format!("{prefix}__{}", name.replace('/', "__"))
    } else {
        name.into()
    };
    let raw = raw
        .chars()
        .map(|c| {
            if c.is_ascii_alphanumeric() || c == '_' {
                c
            } else {
                '_'
            }
        })
        .collect::<String>();
    let mut candidate = raw.clone();
    let mut i = 1;
    while !used.insert(candidate.to_lowercase()) {
        candidate = format!("{raw}_{i}");
        i += 1;
    }
    candidate
}
pub(super) fn flatten(g: &Graph, path: &Path) -> Answer {
    if !g.notes.is_empty() {
        return Err(g.notes.join("\n"));
    }
    let mut used = BTreeSet::new();
    let mut nodes = BTreeMap::new();
    for k in g.aliases.keys() {
        nodes.insert(k, alias(k, "n", &mut used));
    }
    used.clear();
    let mut devices = BTreeMap::new();
    for (p, s) in &g.scopes {
        for d in &s.devices {
            if !d.pins.is_empty() {
                let id = full(p, &d.name);
                devices.insert(id.clone(), alias(&id, &d.kind, &mut used));
            }
        }
    }
    let mut text = String::from("* Waveform Studio flattened SPICE\n");
    for (at, line) in &g.controls {
        writeln!(text, "* CONTROL OMITTED: {at} {line}").unwrap();
    }
    for (p, s) in &g.scopes {
        for d in &s.devices {
            if d.pins.is_empty() {
                continue;
            }
            let id = full(p, &d.name);
            let name = &devices[&id];
            let nd = d
                .nodes
                .iter()
                .map(|n| nodes[&s.nets[&n.to_lowercase()]].as_str())
                .collect::<Vec<_>>()
                .join(" ");
            let get = |i: usize| {
                d.tail
                    .get(i)
                    .ok_or_else(|| format!("missing operand for {id}"))
            };
            let val = match d.kind.as_str() {
                "R" | "C" | "L" => {
                    let value = d
                        .params
                        .get(&d.kind.to_lowercase())
                        .map(Ok)
                        .unwrap_or_else(|| get(0))?;
                    let mut tail = scalar(value, &s.env)?.to_string();
                    for (k, v) in &d.params {
                        if !k.eq_ignore_ascii_case(&d.kind) {
                            write!(tail, " {k}={}", scalar(v, &s.env)?).unwrap();
                        }
                    }
                    if d.tail.iter().skip(1).any(|t| !t.contains('=')) {
                        return Err(format!("unsupported passive element modifiers at {}", d.at));
                    }
                    tail
                }
                "V" | "I" => {
                    let a = source(d, &s.env)?;
                    let mut parts = vec![];
                    if let Some(dc) = a.dc {
                        parts.push(format!("DC {dc}"));
                    }
                    if !a.ac.is_empty() {
                        parts.push(format!("AC {}", values(&a.ac)));
                    }
                    if let Some((k, v)) = a.wave {
                        parts.push(format!("{k}({})", values(&v)));
                    }
                    parts.join(" ")
                }
                "E" | "G" if d.tail.len() == 1 => scalar(get(0)?, &s.env)?.to_string(),
                "F" | "H" if d.tail.len() == 2 => {
                    let target = full(p, get(0)?);
                    let (id, src) = devices
                        .iter()
                        .find(|(k, _)| k.eq_ignore_ascii_case(&target))
                        .ok_or("current-control source not found")?;
                    let devname = id.rsplit('/').next().unwrap_or("");
                    if !devname.to_ascii_uppercase().starts_with('V') {
                        return Err("current-control reference must be a voltage source".into());
                    }
                    format!("{src} {}", scalar(get(1)?, &s.env)?)
                }
                _ => return Err(format!("unsupported flattening for {id} at {}", d.at)),
            };
            writeln!(text, "* DEVICE {name}: {id} ({})\n{name} {nd} {val}", d.at).unwrap();
        }
    }
    text.push_str(".end\n");
    save(g, path, &text)
}

fn map_measure_refs(
    line: &str,
    scope: &Scope,
    path: &str,
    probes: &mut BTreeSet<String>,
) -> String {
    let mut out = String::new();
    let bytes = line.as_bytes();
    let mut start = 0;
    let mut i = 0;
    while i + 2 < bytes.len() {
        if !matches!(bytes[i], b'v' | b'V' | b'i' | b'I')
            || bytes[i + 1] != b'('
            || i > 0 && bytes[i - 1].is_ascii_alphanumeric()
        {
            i += 1;
            continue;
        }
        let Some(close) = line[i + 2..].find(')') else {
            break;
        };
        let close = i + 2 + close;
        let kind = char::from(bytes[i]).to_ascii_uppercase();
        let fields = line[i + 2..close]
            .split(',')
            .map(str::trim)
            .map(|n| {
                (if kind == 'V' {
                    scope.nets.get(&n.to_lowercase()).cloned()
                } else {
                    None
                })
                .unwrap_or_else(|| full(path, n))
                .replace('/', ".")
            })
            .collect::<Vec<_>>()
            .join(",");
        let reference = format!("{kind}({fields})");
        probes.insert(reference.clone());
        out.push_str(&line[start..i]);
        out.push_str(&reference);
        i = close + 1;
        start = i;
    }
    out.push_str(&line[start..]);
    out
}
fn quoted_parameters(text: &str, env: &Env) -> String {
    let mut out = String::new();
    let mut chars = text.char_indices().peekable();
    let mut quoted = None;
    while let Some((i, c)) = chars.next() {
        if c == '\'' || c == '"' {
            if quoted == Some(c) {
                quoted = None;
            } else if quoted.is_none() {
                quoted = Some(c);
            }
            out.push(c);
            continue;
        }
        if quoted.is_some() && (c.is_ascii_alphabetic() || c == '_') {
            let mut end = i + c.len_utf8();
            while let Some(&(j, v)) = chars.peek() {
                if !v.is_ascii_alphanumeric() && v != '_' {
                    break;
                }
                end = j + v.len_utf8();
                chars.next();
            }
            let name = &text[i..end];
            let standalone = i == 0
                || !text[..i]
                    .chars()
                    .next_back()
                    .is_some_and(|p| p.is_ascii_alphanumeric() || matches!(p, '.' | '_'));
            if standalone && !text[end..].starts_with('(') {
                if let Some(n) = env.get(&name.to_lowercase()) {
                    out.push_str(&n.to_string());
                    continue;
                }
            }
            out.push_str(name);
        } else {
            out.push(c);
        }
    }
    out
}
pub(super) fn measures(g: &Graph, path: &Path) -> Answer {
    let mut text = String::new();
    let mut probes = BTreeSet::new();
    for (p, s) in &g.scopes {
        for card in &s.measures {
            let mut w = super::net::tokens(card);
            if w.len() >= 3 && !p.is_empty() {
                w[2] = format!("{}.{}", p.replace('/', "."), w[2]);
            }
            writeln!(
                text,
                "{}",
                map_measure_refs(&quoted_parameters(&w.join(" "), &s.env), s, p, &mut probes)
            )
            .unwrap();
        }
    }
    for probe in probes {
        writeln!(text, "*.PROBE {probe}").unwrap();
    }
    save(g, path, &text)
}
