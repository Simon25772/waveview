use super::*;
use std::borrow::Cow;
use std::collections::HashMap;

// Borrow cells in the numeric hot path. Allocate only to unescape quoted fields.
pub(super) fn fields(line: &str, separator: char) -> Result<Vec<Cow<'_, str>>, String> {
    if !line.contains('"') {
        return Ok(line
            .split(separator)
            .map(|s| Cow::Borrowed(s.trim()))
            .collect());
    }
    let mut cells = Vec::new();
    let mut rest = line;
    loop {
        if let Some(quoted) = rest.strip_prefix('"') {
            let mut cell = String::new();
            let mut raw = quoted;
            loop {
                let (part, tail) = raw.split_once('"').ok_or("Unclosed CSV quote")?;
                cell.push_str(part);
                if let Some(after) = tail.strip_prefix('"') {
                    cell.push('"');
                    raw = after;
                } else {
                    rest = tail.trim_start_matches(' ');
                    break;
                }
            }
            cells.push(Cow::Owned(cell));
        } else {
            let end = rest.find(separator).unwrap_or(rest.len());
            cells.push(Cow::Borrowed(rest[..end].trim()));
            rest = &rest[end..];
        }
        if rest.is_empty() {
            break;
        }
        rest = rest
            .strip_prefix(separator)
            .ok_or("Expected a CSV delimiter")?;
    }
    Ok(cells)
}

pub(super) fn read(data: &str, name: String, sep: char) -> Result<Vec<Dataset>, String> {
    let mut lines = data.lines().filter(|l| !l.trim().is_empty());
    let names = fields(lines.next().ok_or("Empty table")?, sep)?;
    if names.len() < 2 {
        return Err("Expected axis and one or more signal columns".into());
    }
    if names
        == [
            "id", "signal", "kind", "axis", "unit", "value", "start", "end",
        ]
    {
        return samples(lines, name, sep);
    }
    let axis = names[0].trim();
    let unit = axis
        .strip_suffix([']', ')'])
        .and_then(|s| s.rsplit_once(['[', '(']).map(|(_, unit)| unit))
        .unwrap_or(
            if ["hz", "frequency", "freq"].contains(&axis.to_ascii_lowercase().as_str()) {
                "Hz"
            } else {
                "s"
            },
        )
        .replace(['µ', 'μ'], "u");
    let width = names.len();
    let mut columns = vec![Vec::new(); width];
    for (i, line) in lines.enumerate() {
        if line.contains('"') {
            let cells = fields(line, sep)?;
            if cells.len() != width {
                return Err(format!("Wrong number of columns on line {}", i + 2));
            }
            for (col, s) in columns.iter_mut().zip(cells) {
                col.push(number(s.trim())?);
            }
        } else {
            let mut cells = line.split(sep);
            for col in &mut columns {
                col.push(number(cells.next().ok_or("Missing table value")?.trim())?);
            }
            if cells.next().is_some() {
                return Err(format!("Extra column on line {}", i + 2));
            }
        }
        let xs = &columns[0];
        let x = xs[xs.len() - 1];
        if !x.is_finite() || xs.len() > 1 && x < xs[xs.len() - 2] {
            return Err(format!("Invalid axis on line {}", i + 2));
        }
    }
    let mut iter = columns.into_iter();
    let x: Arc<[f64]> = iter.next().unwrap().into();
    if x.is_empty() {
        return Err("No samples".into());
    }
    let signals = names
        .into_iter()
        .skip(1)
        .zip(iter)
        .enumerate()
        .map(|(i, (name, ys))| {
            analog(
                if name.is_empty() {
                    format!("Column {}", i + 2)
                } else {
                    name.into_owned()
                },
                &x,
                ys,
            )
        })
        .collect();
    Ok(vec![Dataset {
        name,
        unit,
        signals,
    }])
}

fn samples<'a>(
    lines: impl Iterator<Item = &'a str>,
    name: String,
    sep: char,
) -> Result<Vec<Dataset>, String> {
    let mut ids = HashMap::<String, usize>::new();
    let mut signals = Vec::<Signal>::new();
    let mut axes = Vec::<Vec<f64>>::new();
    let mut kinds = Vec::new();
    let mut bounds = None;
    for line in lines {
        let f = fields(line, sep)?;
        if f.len() != 8 {
            return Err("Expected eight sample-export columns".into());
        }
        let lo = number(&f[6])?;
        let hi = number(&f[7])?;
        let bound = (lo, hi, f[4].to_string());
        if !lo.is_finite()
            || !hi.is_finite()
            || lo > hi
            || bounds.as_ref().is_some_and(|b| b != &bound)
        {
            return Err("Inconsistent sample bounds".into());
        }
        if bounds.is_none() {
            bounds = Some(bound)
        }
        let i = if let Some(i) = ids.get(f[0].as_ref()) {
            *i
        } else {
            let i = signals.len();
            ids.insert(f[0].to_string(), i);
            let y = match f[2].as_ref() {
                "analog" => Values::analog(vec![]),
                "digital" | "bus" => Values::Logic(LogicSamples::default()),
                _ => return Err("Unknown signal kind".into()),
            };
            signals.push(Signal {
                name: f[1].to_string(),
                x: Arc::from([]),
                y,
            });
            axes.push(Vec::new());
            kinds.push(f[2].to_string());
            i
        };
        let sig = &mut signals[i];
        if sig.name != f[1] || kinds[i] != f[2] {
            return Err("Conflicting signal metadata".into());
        }
        if f[3].is_empty() && f[5].is_empty() {
            continue;
        }
        let x = number(&f[3])?;
        if !(lo..=hi).contains(&x) || axes[i].last().is_some_and(|v| *v > x) {
            return Err("Invalid exported sample time".into());
        }
        axes[i].push(x);
        match &mut sig.y {
            Values::Analog(y) => Arc::make_mut(y).push(number(&f[5])?),
            Values::Logic(y) => {
                if f[5].is_empty()
                    || !f[5].bytes().all(|b| b"01xz".contains(&b))
                    || kinds[i] == "digital" && f[5].len() != 1
                {
                    return Err("Invalid logic value".into());
                }
                y.push_str(&f[5]);
            }
        }
    }
    for (sig, x) in signals.iter_mut().zip(axes) {
        sig.x = x.into();
    }
    Ok(vec![Dataset {
        name,
        unit: bounds.ok_or("No exported signals")?.2,
        signals,
    }])
}
