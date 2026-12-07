use super::{table::engineering, Dataset, LogicSamples, Signal, Values};
use std::{collections::HashSet, sync::Arc};
fn scale(s: &str) -> Option<f64> {
    match s.to_ascii_lowercase().as_str() {
        "s" => Some(1.),
        "ms" => Some(1e-3),
        "us" | "µs" | "μs" => Some(1e-6),
        "ns" => Some(1e-9),
        "ps" => Some(1e-12),
        "fs" => Some(1e-15),
        "as" => Some(1e-18),
        _ => None,
    }
}
fn time(s: &str, unit: f64) -> Result<f64, String> {
    if let Ok(v) = super::number(s) {
        return Ok(v * unit);
    }
    let i = s
        .trim_end_matches(|c: char| c.is_ascii_alphabetic() || matches!(c, 'µ' | 'μ'))
        .len();
    if let Some(scale) = scale(&s[i..]) {
        return Ok(super::number(&s[..i])? * scale);
    }
    engineering(s)
}
fn bus_width(s: &str) -> Result<usize, String> {
    let Some(s) = s.strip_suffix([']', '>']) else {
        return Ok(1);
    };
    let Some((_, lim)) = s.rsplit_once(['[', '<']) else {
        return Ok(1);
    };
    let Some((a, b)) = lim.split_once([':', '-']) else {
        return Ok(1);
    };
    let a = a.parse::<usize>().map_err(|_| "Invalid vector bus bound")?;
    let b = b.parse::<usize>().map_err(|_| "Invalid vector bus bound")?;
    a.abs_diff(b)
        .checked_add(1)
        .ok_or_else(|| "Vector width overflow".into())
}
pub(super) fn read(src: &str, name: String) -> Result<Vec<Dataset>, String> {
    let mut records = Vec::<String>::new();
    for s in src
        .lines()
        .map(|l| l.split(';').next().unwrap_or("").trim())
        .filter(|l| !l.is_empty() && !l.starts_with('*'))
    {
        if let Some(prev) = records
            .last_mut()
            .filter(|last| last.ends_with('\\') || s.starts_with('+'))
        {
            if prev.ends_with('\\') {
                prev.pop();
            }
            prev.push(' ');
            prev.push_str(s.trim_start_matches('+').trim());
        } else {
            records.push(s.to_owned())
        }
    }
    let mut radix = Vec::<usize>::new();
    let mut names = Vec::<String>::new();
    let mut unit = 1e-9;
    let mut period_text = None;
    let mut period = None;
    let mut skip = false;
    let mut x = Vec::new();
    let mut widths = Vec::new();
    let mut cols = Vec::new();
    for line in &records {
        let mut words = line.split_ascii_whitespace();
        let first = words.next().unwrap();
        let key = first.to_ascii_lowercase();
        if x.is_empty() {
            match key.as_str() {
                "signal" | "vname" => {
                    names.extend(words.map(str::to_string));
                    continue;
                }
                "radix" => {
                    for c in words.flat_map(str::chars) {
                        radix.push(match c {
                            '1'..='4' => c as usize - '0' as usize,
                            _ => return Err("Invalid vector radix width".into()),
                        })
                    }
                    continue;
                }
                "tunit" => {
                    let token = words.next().ok_or("Missing vector time unit")?;
                    unit = scale(token).map(Ok).unwrap_or_else(|| time(token, 1.))?;
                    continue;
                }
                "period" => {
                    period_text = Some(words.next().ok_or("Missing vector period")?);
                    continue;
                }
                "tskip" => {
                    skip = true;
                    continue;
                }
                "io" | "mask" | "delay" | "tdelay" | "slope" | "rise" | "fall" | "trise"
                | "tfall" | "vih" | "vil" | "voh" | "vol" | "logichv" | "logiclv" | "vhth"
                | "vlth" | "resistance" | "check_window" | "outz" | "simtype" => continue,
                _ => {}
            }
            if names.is_empty() || radix.is_empty() || !unit.is_finite() || unit <= 0. {
                return Err("Missing vector names, radix or time unit".into());
            }
            if names
                .iter()
                .map(|n| n.to_ascii_lowercase())
                .collect::<HashSet<_>>()
                .len()
                != names.len()
            {
                return Err("Duplicate vector signal name".into());
            }
            widths = names
                .iter()
                .map(|n| bus_width(n))
                .collect::<Result<_, _>>()?;
            let bits = radix.iter().sum::<usize>();
            let count: usize = widths
                .iter()
                .try_fold(0usize, |a, b| a.checked_add(*b))
                .ok_or("Vector width overflow")?;
            if count != bits {
                if widths.len() == radix.len()
                    && widths.iter().zip(&radix).all(|(&a, &b)| a == 1 || a == b)
                {
                    widths = radix.clone()
                } else {
                    return Err("Vector bus widths do not match radix".into());
                }
            }
            cols = (0..names.len())
                .map(|_| LogicSamples::default())
                .collect::<Vec<_>>();
            period = period_text.map(|v| time(v, unit)).transpose()?;
            if period.is_some_and(|v| !v.is_finite() || v <= 0.) {
                return Err("Invalid vector period".into());
            }
        }
        let (timestamp, pattern) = if let Some(p) = period {
            (
                x.len() as f64 * p,
                if skip {
                    words.collect::<String>()
                } else {
                    line.split_ascii_whitespace().collect()
                },
            )
        } else {
            let t = if first == "#" {
                x.last().copied().unwrap_or(0.)
                    + time(words.next().ok_or("Missing relative vector time")?, unit)?
            } else if let Some(v) = first.strip_prefix('#') {
                x.last().copied().unwrap_or(0.) + time(v, unit)?
            } else {
                time(first, unit)?
            };
            (t, words.collect::<String>())
        };
        if !timestamp.is_finite()
            || x.last().is_some_and(|t| *t > timestamp)
            || pattern.len() != radix.len()
        {
            return Err("Invalid vector sample length or time".into());
        }
        let mut expanded = String::new();
        for (&w, c) in radix.iter().zip(pattern.chars()) {
            match c.to_ascii_lowercase() {
                'x' | 'u' => expanded.extend(std::iter::repeat_n('x', w)),
                'z' => expanded.extend(std::iter::repeat_n('z', w)),
                digit => {
                    let n = digit
                        .to_digit(16)
                        .ok_or("Invalid hexadecimal vector state")?;
                    if n >= 1 << w {
                        return Err("Digit exceeds vector width".into());
                    }
                    expanded.push_str(&format!("{n:0w$b}"))
                }
            }
        }
        x.push(timestamp);
        let mut start = 0;
        for (&w, col) in widths.iter().zip(&mut cols) {
            col.push_str(&expanded[start..start + w]);
            start += w;
        }
    }
    if x.is_empty() {
        return Err("No digital vector samples".into());
    }
    let x: Arc<[f64]> = x.into();
    let signals = names
        .into_iter()
        .zip(cols)
        .map(|(name, y)| Signal {
            name,
            x: Arc::clone(&x),
            y: Values::Logic(y),
        })
        .collect();
    Ok(vec![Dataset {
        name,
        unit: "s".into(),
        signals,
    }])
}
