use super::{
    analog,
    table::{engineering, fields},
    Dataset,
};
use std::{collections::HashMap, sync::Arc};

pub(super) fn ibis(src: &str) -> Result<Vec<Dataset>, String> {
    let mut version = false;
    let mut marker = '|';
    let mut model = "";
    let mut active = None;
    let mut counts = HashMap::new();
    let mut tables = Vec::<(String, String, usize, Vec<[f64; 4]>)>::new();
    for l in src.lines() {
        let l = l.trim();
        if l.to_ascii_lowercase().starts_with("[comment char]") {
            marker = l[14..]
                .trim()
                .chars()
                .next()
                .ok_or("Missing IBIS comment delimiter")?;
            continue;
        }
        let l = l.split(marker).next().unwrap_or("").trim();
        if l.is_empty() {
            continue;
        }
        if let Some(t) = l.strip_prefix('[') {
            let (k, v) = t.split_once(']').ok_or("Invalid IBIS section")?;
            let k = k
                .to_ascii_lowercase()
                .replace('_', " ")
                .split_whitespace()
                .collect::<Vec<_>>()
                .join(" ");
            active = None;
            match k.as_str() {
                "ibis ver" => version = true,
                "model" | "submodel" => model = v.split_ascii_whitespace().next().unwrap_or(""),
                "component" | "end" => model = "",
                "pullup" | "pulldown" | "gnd clamp" | "power clamp" | "isso pu" | "isso pd"
                | "rising waveform" | "falling waveform" | "composite current"
                    if !model.is_empty() =>
                {
                    let id = counts.entry((model.to_owned(), k.clone())).or_insert(0);
                    *id += 1;
                    active = Some(tables.len());
                    tables.push((model.into(), k, *id, vec![]));
                }
                _ => {}
            }
        } else if let Some(i) = active {
            let key = l
                .split(|c: char| c.is_ascii_whitespace() || c == '=')
                .next()
                .unwrap()
                .to_ascii_lowercase();
            if key.contains("_fixture") || key.contains("_dut") {
                continue;
            }
            let values = l
                .split_ascii_whitespace()
                .map(|s| {
                    if s.eq_ignore_ascii_case("na") {
                        Ok(f64::NAN)
                    } else {
                        engineering(s)
                    }
                })
                .collect::<Result<Vec<_>, _>>()?;
            let row: [f64; 4] = values
                .try_into()
                .map_err(|_| "IBIS expects axis, typ, min and max columns")?;
            if !row[0].is_finite() {
                return Err("Invalid IBIS coordinate".into());
            }
            tables[i].3.push(row);
        }
    }
    let mut out = Vec::new();
    for (model, key, idx, mut rows) in tables {
        if rows.is_empty() {
            continue;
        }
        rows.sort_by(|a, b| a[0].total_cmp(&b[0]));
        let x: Arc<[f64]> = rows.iter().map(|r| r[0]).collect::<Vec<_>>().into();
        let mut signals = Vec::new();
        for (j, label) in ["typ", "min", "max"].iter().enumerate() {
            let y: Vec<_> = rows.iter().map(|r| r[j + 1]).collect();
            if y.iter().any(|v| v.is_finite()) {
                signals.push(analog(format!("{key} · {label}"), &x, y));
            }
        }
        if signals.is_empty() {
            continue;
        }
        let count = counts[&(model.clone(), key.clone())];
        let mut title = format!("{model} / {key}");
        if count > 1 {
            title.push_str(&format!(" #{idx}"))
        }
        out.push(Dataset {
            name: title,
            unit: if key.contains("waveform") || key == "composite current" {
                "s"
            } else {
                "V"
            }
            .into(),
            signals,
        });
    }
    if !version || out.is_empty() {
        return Err("No IBIS buffer waveform tables".into());
    }
    Ok(out)
}

pub(super) fn wsf(src: &str, mut title: String) -> Result<Vec<Dataset>, String> {
    let mut section = String::new();
    let mut valid_version = false;
    let mut single = false;
    let mut types = vec![String::new()];
    let mut axis = None;
    let mut group = 0;
    let mut labels = Vec::new();
    let mut x = Vec::new();
    let mut cols = Vec::<Vec<f64>>::new();
    for line in src.lines().map(str::trim).filter(|s| !s.is_empty()) {
        let key = line.to_ascii_lowercase();
        if matches!(
            key.as_str(),
            "header" | "sweep" | "type" | "variable" | "value" | "end"
        ) {
            section = key;
            if section == "end" {
                break;
            }
            continue;
        }
        let words = fields(line, false)?;
        let index = |s: &str| -> Result<String, String> {
            let i = s
                .parse::<usize>()
                .map_err(|_| "Invalid WSF type reference")?;
            if i == 0 {
                return Err("Invalid WSF type ID".into());
            }
            types
                .get(i)
                .cloned()
                .ok_or_else(|| "Unknown WSF type".into())
        };
        match section.as_str() {
            "header" if words.len() == 2 => match words[0].to_ascii_lowercase().as_str() {
                "wsfversion" => valid_version = words[1].trim() == "2.00",
                "#sweeps" => single = words[1].trim() == "1",
                "runtype" => title = words[1].trim().into(),
                _ => {}
            },
            "type" if words.len() >= 2 && words[1].eq_ignore_ascii_case("float") => {
                let word = words[0].to_ascii_lowercase();
                types.push(
                    match word.as_str() {
                        "#seconds" => "s",
                        "#herz" | "#hertz" => "Hz",
                        "#volts" => "V",
                        "#amps" => "A",
                        _ => word.trim_start_matches('#'),
                    }
                    .into(),
                );
            }
            "sweep" if axis.is_none() && words.len() >= 2 => axis = Some(index(&words[1])?),
            "variable" if words.len() >= 2 => {
                if words[1].eq_ignore_ascii_case("group") && words.len() == 3 && group == 0 {
                    group = words[2]
                        .parse::<usize>()
                        .map_err(|_| "Invalid WSF group size")?
                } else {
                    index(&words[1])?;
                    labels.push(words[0].clone().into_owned());
                    cols.push(Vec::new());
                    group = group.saturating_sub(1);
                }
            }
            "value" if words[0].eq_ignore_ascii_case("trailer") => {}
            "value" if words.len() == 2 + 2 * cols.len() && words[0] == "1" && group == 0 => {
                let t = engineering(&words[1])?;
                if !t.is_finite() {
                    return Err("Invalid WSF coordinate".into());
                }
                x.push(t);
                for (col, rec) in cols.iter_mut().zip(words[2..].chunks_exact(2)) {
                    if rec[0] != "2" {
                        return Err("Invalid WSF value tag".into());
                    }
                    col.push(engineering(&rec[1])?);
                }
            }
            _ => return Err("Unsupported WSF record".into()),
        }
    }
    if !valid_version || !single || x.is_empty() || labels.is_empty() || section != "end" {
        return Err("Expected a single-sweep WSF 2.00 ASCII file".into());
    }
    let mut order: Vec<_> = (0..x.len()).collect();
    order.sort_by(|&a, &b| x[a].total_cmp(&x[b]));
    let x: Arc<[f64]> = order.iter().map(|&i| x[i]).collect::<Vec<_>>().into();
    let signals = labels
        .into_iter()
        .zip(cols)
        .map(|(k, c)| analog(k, &x, order.iter().map(|&i| c[i]).collect()))
        .collect();
    Ok(vec![Dataset {
        name: title,
        unit: axis.ok_or("Missing WSF axis")?,
        signals,
    }])
}
