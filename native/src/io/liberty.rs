use super::{analog, number, Dataset};
use std::{collections::HashMap, sync::Arc};

#[derive(Default)]
struct Group<'a> {
    name: &'a str,
    args: Vec<&'a str>,
    properties: HashMap<&'a str, String>,
    calls: HashMap<&'a str, Vec<&'a str>>,
    children: Vec<Group<'a>>,
}
struct Tokens<'a> {
    rest: &'a str,
}
impl<'a> Tokens<'a> {
    fn next(&mut self) -> Result<Option<&'a str>, String> {
        loop {
            let s = self.rest.trim_start();
            if s.is_empty() {
                return Ok(None);
            }
            if let Some(t) = s.strip_prefix("//") {
                self.rest = t.split_once('\n').map_or("", |(_, r)| r);
                continue;
            }
            if let Some(t) = s.strip_prefix("/*") {
                self.rest = t.split_once("*/").ok_or("Unclosed Liberty comment")?.1;
                continue;
            }
            if let Some(t) = s.strip_prefix('"') {
                let mut escaped = false;
                for (i, c) in t.char_indices() {
                    if !escaped && c == '"' {
                        self.rest = &t[i + 1..];
                        return Ok(Some(&t[..i]));
                    }
                    escaped = !escaped && c == '\\';
                }
                return Err("Unterminated Liberty string".into());
            }
            let specials = b"{}():;,/";
            let n = if specials.contains(&s.as_bytes()[0]) {
                1
            } else {
                s.as_bytes()
                    .iter()
                    .position(|b| b.is_ascii_whitespace() || specials.contains(b) || *b == b'"')
                    .unwrap_or(s.len())
            };
            self.rest = &s[n..];
            return Ok(Some(&s[..n]));
        }
    }
    fn required(&mut self) -> Result<&'a str, String> {
        self.next()?
            .ok_or_else(|| "Incomplete Liberty group".into())
    }
    fn until(&mut self, delimiter: &str) -> Result<Vec<&'a str>, String> {
        let mut args = Vec::new();
        loop {
            let t = self.required()?;
            if t == delimiter {
                return Ok(args);
            }
            if t != "," {
                args.push(t)
            }
        }
    }
    fn parse(&mut self, g: &mut Group<'a>, depth: usize) -> Result<(), String> {
        if depth > 128 {
            return Err("Liberty group nesting exceeds 128".into());
        }
        while let Some(name) = self.next()? {
            if name == "}" {
                if depth == 0 {
                    return Err("Unexpected Liberty group terminator".into());
                }
                return Ok(());
            }
            if name == ";" {
                continue;
            }
            match self.required()? {
                ":" => {
                    let val = self.until(";")?.join(" ");
                    g.properties.insert(name, val);
                }
                "(" => {
                    let args = self.until(")")?;
                    match self.required()? {
                        "{" => {
                            let mut child = Group {
                                name,
                                args,
                                ..Default::default()
                            };
                            self.parse(&mut child, depth + 1)?;
                            g.children.push(child);
                        }
                        ";" => {
                            g.calls.insert(name, args);
                        }
                        _ => return Err(format!("Invalid Liberty declaration: {name}")),
                    }
                }
                ";" => {}
                _ => return Err(format!("Invalid Liberty group item: {name}")),
            }
        }
        if depth == 0 {
            Ok(())
        } else {
            Err("Unterminated Liberty group".into())
        }
    }
}
fn factor(s: &str) -> Result<f64, String> {
    let p = s
        .find(|c: char| c.is_ascii_alphabetic())
        .ok_or("Missing Liberty unit")?;
    let scale = match s[p..].trim().to_ascii_lowercase().as_str() {
        "s" | "f" | "v" => 1.,
        "ms" | "mf" | "mv" => 1e-3,
        "us" | "uf" => 1e-6,
        "ns" | "nf" => 1e-9,
        "ps" | "pf" => 1e-12,
        "fs" | "ff" => 1e-15,
        _ => return Err(format!("Unknown Liberty unit {s}")),
    };
    Ok(number(s[..p].trim())? * scale)
}
fn numbers(v: &[&str]) -> Result<Vec<f64>, String> {
    v.iter()
        .flat_map(|s| s.split(|c: char| c.is_ascii_whitespace() || c == ','))
        .filter(|s| !s.is_empty())
        .map(number)
        .collect()
}

fn pin_tables<'a>(
    g: &'a Group<'a>,
    loc: &str,
    out: &mut Vec<(String, &'a Group<'a>, &'a Group<'a>)>,
) {
    for child in &g.children {
        if matches!(child.name, "pin" | "bus" | "bundle") {
            let mut pin = loc.to_string();
            for arg in &child.args {
                if !pin.is_empty() {
                    pin.push('/')
                }
                pin.push_str(arg)
            }
            pin_tables(child, &pin, out);
        } else if child.name == "timing" && !loc.is_empty() {
            for tbl in &child.children {
                if matches!(
                    tbl.name,
                    "cell_rise"
                        | "cell_fall"
                        | "rise_transition"
                        | "fall_transition"
                        | "rise_constraint"
                        | "fall_constraint"
                ) {
                    out.push((loc.to_string(), child, tbl))
                }
            }
        }
    }
}
pub(super) fn read(src: &str) -> Result<Vec<Dataset>, String> {
    let src = src.replace("\\\r\n", "").replace("\\\n", "");
    let mut lex = Tokens { rest: &src };
    let mut root = Group::default();
    lex.parse(&mut root, 0)?;
    let mut out = Vec::new();
    for lib in root.children.iter().filter(|g| g.name == "library") {
        let period = factor(
            lib.properties
                .get("time_unit")
                .map(String::as_str)
                .unwrap_or("1ns"),
        )?;
        let voltage = factor(
            lib.properties
                .get("voltage_unit")
                .map(String::as_str)
                .unwrap_or("1V"),
        )?;
        let cap = factor(
            &lib.calls
                .get("capacitive_load_unit")
                .map(|s| s.join(""))
                .unwrap_or_else(|| "1pf".into()),
        )?;
        let lookup: HashMap<_, _> = lib
            .children
            .iter()
            .filter(|g| g.name == "lu_table_template" && !g.args.is_empty())
            .map(|g| (g.args[0], g))
            .collect();
        for cell in lib
            .children
            .iter()
            .filter(|g| g.name == "cell" && !g.args.is_empty())
        {
            let mut tables = Vec::new();
            pin_tables(cell, "", &mut tables);
            let mut groups: Vec<Dataset> = Vec::new();
            for (pin, timing, t) in tables {
                let spec = t.args.first().copied().unwrap_or("scalar");
                let template = lookup.get(spec);
                if spec != "scalar" && template.is_none() {
                    continue;
                }
                let Some(rows) = t.calls.get("values") else {
                    continue;
                };
                let data = numbers(rows)?;
                if data.is_empty() {
                    continue;
                }
                let related = timing
                    .properties
                    .get("related_pin")
                    .map(String::as_str)
                    .unwrap_or("");
                let mut label = if related.is_empty() {
                    format!("{pin} · {}", t.name)
                } else {
                    format!("{related} → {pin} · {}", t.name)
                };
                for key in ["timing_type", "when"] {
                    if let Some(v) = timing.properties.get(key).filter(|v| !v.is_empty()) {
                        label.push_str(" · ");
                        label.push_str(v)
                    }
                }
                let mut axes = Vec::new();
                for i in 1..=3 {
                    let key = format!("index_{i}");
                    let Some(coords) = t
                        .calls
                        .get(key.as_str())
                        .or_else(|| template.and_then(|g| g.calls.get(key.as_str())))
                    else {
                        break;
                    };
                    let var = template
                        .and_then(|g| g.properties.get(format!("variable_{i}").as_str()))
                        .cloned()
                        .unwrap_or(key);
                    let (unit, scale) = if var.contains("transition") || var.contains("time") {
                        ("s", period)
                    } else if var.contains("capacitance") {
                        ("F", cap)
                    } else if var.contains("voltage") {
                        ("V", voltage)
                    } else {
                        (var.as_str(), 1.)
                    };
                    let x: Vec<_> = numbers(coords)?.into_iter().map(|v| v * scale).collect();
                    if x.is_empty()
                        || x.iter().any(|v| !v.is_finite())
                        || x.windows(2).any(|v| v[0] >= v[1])
                    {
                        return Err("Invalid Liberty timing axis".into());
                    }
                    axes.push((unit.to_owned(), var, x));
                }
                if axes.len() > 2 {
                    continue;
                }
                let (unit, x) = axes
                    .last()
                    .map(|a| (a.0.as_str(), a.2.as_slice()))
                    .unwrap_or(("sample", &[0.]));
                let x: Arc<[f64]> = x.into();
                let n = if axes.len() == 2 { axes[0].2.len() } else { 1 };
                if n.checked_mul(x.len()) != Some(data.len()) {
                    return Err("Liberty timing matrix dimensions do not match".into());
                }
                let idx = if let Some(idx) = groups.iter().position(|g| g.unit == unit) {
                    idx
                } else {
                    groups.push(Dataset {
                        name: format!("{} · {unit}", cell.args[0]),
                        unit: unit.into(),
                        signals: vec![],
                    });
                    groups.len() - 1
                };
                for (i, row) in data.chunks_exact(x.len()).enumerate() {
                    let name = if axes.len() == 2 {
                        format!("{label} · {}={} {}", axes[0].1, axes[0].2[i], axes[0].0)
                    } else {
                        label.clone()
                    };
                    groups[idx].signals.push(analog(
                        name,
                        &x,
                        row.iter().map(|v| v * period).collect(),
                    ));
                }
            }
            out.extend(groups)
        }
    }
    if out.is_empty() {
        return Err("No one- or two-dimensional Liberty NLDM timing tables".into());
    }
    Ok(out)
}
