use super::{analog, table::engineering, Dataset};
use std::sync::Arc;

fn numeric(s: &str) -> Result<f64, String> {
    if matches!(
        s.to_ascii_lowercase().as_str(),
        "failed" | "fail" | "error" | "not_found" | "undefined" | "*****" | "n/a"
    ) {
        Ok(f64::NAN)
    } else {
        engineering(s)
    }
}
fn measure_plot(
    title: &str,
    params: usize,
    names: &mut Vec<String>,
    values: &mut Vec<f64>,
) -> Result<Dataset, String> {
    let names = std::mem::take(names);
    let values = std::mem::take(values);
    let n = names.len();
    if n == 0 || values.is_empty() || values.len() % n != 0 {
        return Err("Incomplete HSPICE measure row".into());
    }
    let mut cols = vec![Vec::new(); n];
    for row in values.chunks_exact(n) {
        for (c, v) in cols.iter_mut().zip(row) {
            c.push(*v)
        }
    }
    let ordered =
        |i: usize| cols[i].iter().all(|v| v.is_finite()) && cols[i].windows(2).all(|v| v[0] < v[1]);
    let alter = names.iter().position(|s| {
        matches!(
            s.to_ascii_lowercase().as_str(),
            "alter#" | "alter" | "alter_index"
        )
    });
    let (unit, id) = if names[0].eq_ignore_ascii_case("index") && ordered(0) {
        ("index".to_owned(), Some(0))
    } else if let Some(i) = alter.filter(|&i| ordered(i)) {
        ("alter".into(), Some(i))
    } else if params == 1 && ordered(0) {
        (names[0].clone(), Some(0))
    } else {
        ("run".into(), None)
    };
    let x: Arc<[f64]> = if let Some(i) = id {
        std::mem::take(&mut cols[i])
    } else {
        (1..=cols[0].len()).map(|i| i as f64).collect()
    }
    .into();
    let signals: Vec<_> = names
        .into_iter()
        .zip(cols)
        .enumerate()
        .filter(|(i, _)| Some(*i) != id)
        .map(|(_, (label, y))| analog(label, &x, y))
        .collect();
    if signals.is_empty() {
        return Err("No measurements".into());
    }
    Ok(Dataset {
        name: title.into(),
        unit,
        signals,
    })
}
pub(super) fn measure(s: &str) -> Result<Vec<Dataset>, String> {
    let mut out = Vec::new();
    let mut title = "HSPICE Measure";
    let mut params = 0usize;
    let mut cols = Vec::new();
    let mut values = Vec::new();
    for line in s.lines().map(str::trim) {
        if line.is_empty() || line.starts_with(['*', '#']) {
            continue;
        }
        let upper = line.to_ascii_uppercase();
        if upper.starts_with("$DATA") || upper.starts_with(".TITLE") {
            if !values.is_empty() {
                out.push(measure_plot(title, params, &mut cols, &mut values)?)
            }
            if upper.starts_with(".TITLE") {
                title = line[6..].trim().trim_matches(['\'', '"']);
            } else {
                params = upper
                    .split_once("PARAM_COUNT")
                    .and_then(|(_, v)| v.trim().strip_prefix('='))
                    .and_then(|s| s.split_whitespace().next())
                    .and_then(|s| s.parse().ok())
                    .unwrap_or(0);
            }
        } else if !line.starts_with('$') {
            if let Some((key, val)) = line.split_once('=') {
                let (key, val) = (key.trim(), val.trim());
                if !key.contains(char::is_whitespace) && !val.contains(char::is_whitespace) {
                    if cols.iter().any(|k| k == key) && !values.is_empty() {
                        out.push(measure_plot(title, params, &mut cols, &mut values)?)
                    }
                    if cols.len() != values.len() {
                        return Err("Mixed measure layouts".into());
                    }
                    cols.push(key.to_string());
                    values.push(numeric(val)?);
                    continue;
                }
            }
            let mut words = line.split_ascii_whitespace();
            let first = words.next().unwrap();
            if let Ok(v) = numeric(first) {
                if cols.is_empty() {
                    return Err("Missing measure header".into());
                }
                values.push(v);
                for w in words {
                    values.push(numeric(w)?)
                }
            } else {
                if !values.is_empty() {
                    out.push(measure_plot(title, params, &mut cols, &mut values)?)
                }
                cols.push(first.to_owned());
                cols.extend(words.map(str::to_owned));
            }
        }
    }
    if !values.is_empty() {
        out.push(measure_plot(title, params, &mut cols, &mut values)?)
    }
    if out.is_empty() {
        return Err("No HSPICE measurements".into());
    }
    Ok(out)
}

fn print_plot(head: &[String], rows: &mut Vec<Vec<f64>>, index: usize) -> Result<Dataset, String> {
    if head.len() < 2
        || rows
            .iter()
            .any(|r| r.len() != head.len() || !r[0].is_finite())
    {
        return Err("Invalid simulator print table".into());
    }
    rows.sort_by(|a, b| a[0].total_cmp(&b[0]));
    let mut cols = vec![Vec::new(); head.len()];
    for row in rows.drain(..) {
        for (c, v) in cols.iter_mut().zip(row) {
            c.push(v)
        }
    }
    let mut it = cols.into_iter();
    let x: Arc<[f64]> = it.next().unwrap().into();
    let unit = match head[0].to_ascii_lowercase().as_str() {
        "time" => "s",
        "frequency" | "freq" | "hertz" => "Hz",
        "v-sweep" => "V",
        "i-sweep" => "A",
        _ => head[0].as_str(),
    };
    let signals = head[1..]
        .iter()
        .zip(it)
        .map(|(s, y)| analog(s.clone(), &x, y))
        .collect();
    Ok(Dataset {
        name: format!(".print · #{index}"),
        unit: unit.into(),
        signals,
    })
}
pub(super) fn print(s: &str) -> Result<Vec<Dataset>, String> {
    let mut out = Vec::new();
    let mut head = Vec::new();
    let mut rows = Vec::new();
    let mut last = None;
    let mut indexed = false;
    let mut descriptions = Vec::<String>::new();
    for line in s.lines() {
        let words: Vec<_> = line.split_ascii_whitespace().collect();
        let Some(first) = words.first() else { continue };
        let key = first.to_ascii_lowercase();
        let header = if key == "index" && words.len() >= 3 {
            indexed = true;
            descriptions.clear();
            Some(&words[1..])
        } else if matches!(
            key.as_str(),
            "time" | "frequency" | "freq" | "hertz" | "i-sweep" | "v-sweep"
        ) && words.len() >= 2
        {
            indexed = false;
            descriptions.clear();
            if words[1..]
                .iter()
                .all(|w| w.contains('(') && w.ends_with(')'))
            {
                Some(&words[..])
            } else {
                let mut iter = words[1..].iter().peekable();
                while let Some(w) = iter.next() {
                    let k = w.to_ascii_lowercase();
                    if !matches!(k.as_str(), "voltage" | "current" | "volt" | "curr") {
                        descriptions.clear();
                        break;
                    }
                    let mut label = k;
                    if let Some(modifier) = iter.peek().filter(|m| {
                        matches!(
                            m.to_ascii_lowercase().as_str(),
                            "r" | "m" | "i" | "phase" | "db"
                        )
                    }) {
                        label.push(' ');
                        label.push_str(modifier);
                        iter.next();
                    }
                    descriptions.push(label);
                }
                if descriptions.is_empty() {
                    continue;
                }
                Some(&words[..1])
            }
        } else {
            None
        };
        if let Some(header) = header {
            let next: Vec<String> = header.iter().map(|s| s.to_string()).collect();
            if !rows.is_empty() && (!indexed || head != next) {
                out.push(print_plot(&head, &mut rows, out.len() + 1)?);
                last = None;
            }
            head = next;
            continue;
        }
        if !descriptions.is_empty() && words.len() == descriptions.len() {
            head.extend(
                words
                    .iter()
                    .zip(descriptions.drain(..))
                    .map(|(n, l)| format!("{n} ({l})")),
            );
            continue;
        }
        if head.is_empty() {
            continue;
        }
        let cells = if indexed {
            let Ok(i) = first.parse::<usize>() else {
                continue;
            };
            if last.is_some_and(|n| i <= n) && !rows.is_empty() {
                out.push(print_plot(&head, &mut rows, out.len() + 1)?);
            }
            last = Some(i);
            &words[1..]
        } else {
            if numeric(first).is_err() {
                if !rows.is_empty() && !first.starts_with(['-', '*']) {
                    out.push(print_plot(&head, &mut rows, out.len() + 1)?);
                    head.clear()
                }
                continue;
            }
            &words
        };
        if cells.len() != head.len() {
            return Err("Incomplete simulator print row".into());
        }
        rows.push(cells.iter().map(|w| numeric(w)).collect::<Result<_, _>>()?);
    }
    if !rows.is_empty() {
        out.push(print_plot(&head, &mut rows, out.len() + 1)?)
    }
    if out.is_empty() {
        return Err("No recognizable simulator print table".into());
    }
    Ok(out)
}

pub(super) fn saved_op(src: &str, title: String) -> Result<Vec<Dataset>, String> {
    let mut active = false;
    let mut nodes = false;
    let mut signals = Vec::new();
    let x = Arc::from([0.]);
    let mut seen = std::collections::HashSet::new();
    for line in src.lines().map(str::trim) {
        let lower = line.to_ascii_lowercase();
        if lower.starts_with("*** begin: saved operating point") {
            active = true
        } else if lower.starts_with("*** end: saved operating point") {
            break;
        } else if lower.starts_with(".nodeset") || lower.starts_with(".ic") {
            nodes = true
        } else if lower.starts_with('.') {
            nodes = false
        } else if active && nodes {
            if let Some((name, value)) = line.trim_start_matches('+').split_once('=') {
                let name = name.trim();
                if !seen.insert(name) {
                    return Err("Duplicate saved node operating point".into());
                }
                signals.push(analog(
                    format!("v({name})"),
                    &x,
                    vec![engineering(value.trim())?],
                ));
            }
        }
    }
    if signals.is_empty() {
        return Err("No saved HSPICE node voltages".into());
    }
    Ok(vec![Dataset {
        name: format!("HSPICE OP · {title}"),
        unit: "sample".into(),
        signals,
    }])
}
pub(super) fn variation(src: &str) -> Result<Vec<Dataset>, String> {
    let x = Arc::from([1.]);
    let mut out = Vec::<Dataset>::new();
    for line in src.lines().map(str::trim) {
        if let Some(t) = line.strip_prefix("<<") {
            let (label, rest) = t.split_once(">>").ok_or("Invalid AVA annotation header")?;
            let fields: Vec<_> = rest
                .split_ascii_whitespace()
                .filter(|s| *s != "#")
                .collect();
            if fields.len() < 6 {
                continue;
            }
            let mut signals = Vec::new();
            let labels = ["Global variation", "Local variation", "IRV variation"];
            for (i, name) in ["global_variation", "local_variation", "irv_variation"]
                .iter()
                .enumerate()
            {
                if !fields[2 * i].eq_ignore_ascii_case(name) {
                    return Err("Unknown AVA annotation fields".into());
                }
                signals.push(analog(
                    labels[i].into(),
                    &x,
                    vec![super::number(fields[2 * i + 1].trim_end_matches('%'))?],
                ));
            }
            out.push(Dataset {
                name: format!("AVA · {label}"),
                unit: "sample".into(),
                signals,
            });
        } else if let Some(d) = out.last_mut() {
            let f: Vec<_> = line.split_ascii_whitespace().collect();
            if f.len() < 3 || f.last().unwrap().parse::<i32>().is_err() {
                continue;
            }
            if let Some(v) = f[f.len() - 2].strip_suffix('%') {
                d.signals.push(analog(
                    format!("{} · local contribution", f[..f.len() - 2].join(" ")),
                    &x,
                    vec![super::number(v)?],
                ));
            }
        }
    }
    if out.is_empty() {
        return Err("No HSPICE AVA annotations".into());
    }
    Ok(out)
}
