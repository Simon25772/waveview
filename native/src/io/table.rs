use super::{analog, complex, csv, number, Dataset, LogicSamples, Signal, Values};
use std::{borrow::Cow, sync::Arc};

pub(crate) fn engineering(s: &str) -> Result<f64, String> {
    if let Ok(x) = number(s) {
        return Ok(x);
    }
    let split = s
        .trim_end_matches(|c: char| c.is_ascii_alphabetic() || matches!(c, 'µ' | 'μ'))
        .len();
    let (num, unit) = s.split_at(split);
    let x = number(num)?;
    let unit = unit.replace(['µ', 'μ'], "u");
    if matches!(unit.as_str(), "A") {
        return Ok(x);
    }
    let u = unit.to_ascii_lowercase();
    let factor = if matches!(u.as_str(), "s" | "hz" | "v" | "amp") {
        1.
    } else if u.starts_with("meg") {
        1e6
    } else {
        match u.as_bytes().first() {
            Some(b't') => 1e12,
            Some(b'g') => 1e9,
            Some(b'x') => 1e6,
            Some(b'k') => 1e3,
            Some(b'm') => 1e-3,
            Some(b'u') => 1e-6,
            Some(b'n') => 1e-9,
            Some(b'p') => 1e-12,
            Some(b'f') => 1e-15,
            Some(b'a') => 1e-18,
            _ => return Err(format!("Unknown engineering unit: {unit}")),
        }
    };
    Ok(x * factor)
}

pub(super) fn fields(line: &str, comma: bool) -> Result<Vec<Cow<'_, str>>, String> {
    if comma {
        return csv::fields(line, ',');
    }
    if !line.contains('"') {
        return Ok(line.split_ascii_whitespace().map(Cow::Borrowed).collect());
    }
    let mut out = Vec::new();
    let mut rest = line.trim();
    while !rest.is_empty() {
        let (word, next) = if let Some(t) = rest.strip_prefix('"') {
            t.split_once('"')
                .ok_or("Unterminated quoted table header")?
        } else {
            rest.split_once(char::is_whitespace).unwrap_or((rest, ""))
        };
        out.push(Cow::Borrowed(word));
        rest = next.trim_start();
    }
    Ok(out)
}

fn logic(s: &str, width: usize, radix: u32) -> Result<String, String> {
    if width == 0 || width > 1_000_000 {
        return Err("Invalid logic table width".into());
    }
    let s = s.to_ascii_lowercase();
    if radix == 2 || s.contains(['x', 'z']) {
        if s.len() != width || !s.bytes().all(|b| b"01xz".contains(&b)) {
            return Err("Invalid logic table state".into());
        }
        return Ok(s);
    }
    // Decimal exports can contain buses wider than a machine word.
    let mut bits = vec![0u8; width];
    for c in s.chars() {
        let mut carry = c.to_digit(radix).ok_or("Invalid numeric logic state")?;
        for bit in &mut bits {
            let sum = (*bit as u32) * radix + carry;
            *bit = (sum % 2) as u8;
            carry = sum / 2;
        }
        if carry != 0 {
            return Err("Logic value wider than declared bus".into());
        }
    }
    Ok(bits
        .into_iter()
        .rev()
        .map(|b| if b == 0 { '0' } else { '1' })
        .collect())
}

enum Column {
    Real(Vec<f64>),
    Pair(Vec<f64>, Vec<f64>),
    Logic(usize, LogicSamples),
}
#[derive(Default)]
struct Plot {
    unit: String,
    x: Vec<f64>,
    names: Vec<String>,
    columns: Vec<Column>,
    axis: bool,
}
impl Plot {
    fn new(
        header: &[String],
        n: usize,
        form: &str,
        widths: &[usize],
        data_only: bool,
    ) -> Result<Self, String> {
        let pair = !form.is_empty();
        let axis = !data_only && n > 1 && (!pair || n % 2 == 1);
        let count = n - usize::from(axis);
        if count == 0 || pair && count % 2 != 0 {
            return Err("Invalid table row width".into());
        }
        let signals = if pair { count / 2 } else { count };
        let labeled_axis = axis && header.len() == signals + 1;
        if !header.is_empty() && header.len() != signals && !labeled_axis
            || !widths.is_empty() && widths.len() != signals
        {
            return Err("Table header width mismatch".into());
        }
        let label = if labeled_axis {
            header[0].as_str()
        } else if axis {
            "TIME"
        } else {
            "sample"
        };
        let unit = match label.to_ascii_lowercase().as_str() {
            "time" | "t" => "s",
            "freq" | "frequency" | "hertz" | "hz" => "Hz",
            "volt" | "voltage" | "vds" | "vgs" => "V",
            "current" => "A",
            _ => label,
        }
        .to_owned();
        let names = if header.is_empty() {
            (1..=signals).map(|i| format!("列 {i}")).collect()
        } else {
            header[usize::from(labeled_axis)..].to_vec()
        };
        let mut cols = Vec::new();
        for i in 0..signals {
            cols.push(if widths.get(i).copied().unwrap_or(0) > 0 {
                if pair {
                    return Err("Logic channels cannot be complex".into());
                }
                Column::Logic(widths[i], LogicSamples::default())
            } else if pair {
                Column::Pair(vec![], vec![])
            } else {
                Column::Real(vec![])
            })
        }
        Ok(Self {
            unit,
            x: Vec::new(),
            names,
            columns: cols,
            axis,
        })
    }
    fn add(&mut self, row: &[Cow<str>], form: &str, radix: u32) -> Result<(), String> {
        let mut it = row.iter();
        let x = if self.axis {
            engineering(it.next().ok_or("Missing coordinate")?)?
        } else {
            self.x.len() as f64
        };
        if !x.is_finite() || self.x.last().is_some_and(|v| *v > x) {
            return Err("Invalid table coordinate".into());
        }
        self.x.push(x);
        for c in &mut self.columns {
            let s = it.next().ok_or("Missing table column")?;
            match c {
                Column::Real(v) => v.push(engineering(s)?),
                Column::Logic(w, v) => v.push(logic(s, *w, radix)?),
                Column::Pair(re, im) => {
                    let a = engineering(s)?;
                    let b = engineering(it.next().ok_or("Missing imaginary column")?)?;
                    let (r, i) = if form == "ri" {
                        (a, b)
                    } else {
                        let theta = if form == "ma" { b.to_radians() } else { b };
                        (a * theta.cos(), a * theta.sin())
                    };
                    re.push(r);
                    im.push(i);
                }
            }
        }
        if it.next().is_some() {
            return Err("Extra waveform columns".into());
        }
        Ok(())
    }
    fn finish(self, title: String) -> Dataset {
        let x: Arc<[f64]> = self.x.into();
        let mut signals = Vec::new();
        for (name, c) in self.names.into_iter().zip(self.columns) {
            match c {
                Column::Real(v) => signals.push(analog(name, &x, v)),
                Column::Pair(re, im) => signals.extend(complex(&name, &x, re, im)),
                Column::Logic(_, v) => signals.push(Signal {
                    name,
                    x: Arc::clone(&x),
                    y: Values::Logic(v),
                }),
            }
        }
        Dataset {
            name: title,
            unit: self.unit,
            signals,
        }
    }
}
pub(super) fn read(src: &str, title: String) -> Result<Vec<Dataset>, String> {
    let mut out = Vec::new();
    let mut plot: Option<Plot> = None;
    let mut caption = title.clone();
    let mut widths = Vec::new();
    let mut radix = 2;
    let mut sweep = None;
    let mut form = "";
    let mut comma = false;
    let mut data_only = false;
    let mut comment_names = false;
    let mut header = Vec::new();
    let mut comment = "";
    let mut saw_sweep = false;
    for line in src.lines().map(str::trim).filter(|l| !l.is_empty()) {
        let mut words = line.split_ascii_whitespace();
        let key = words.next().unwrap().to_ascii_lowercase();
        match key.as_str() {
            "#format" => {
                let fmt = words.next().ok_or("Empty table format")?;
                let (base, pair) = fmt.split_once('-').unwrap_or((fmt, ""));
                if !["table", "complex", "2dsweep"].contains(&base)
                    || !["", "ri", "ma", "mp"].contains(&pair)
                {
                    return Err("Unsupported text waveform format".into());
                }
                form = pair;
                if base == "2dsweep" {
                    sweep = Some(words.next().ok_or("Missing sweep parameter name")?);
                }
                for w in words {
                    match w.to_ascii_lowercase().as_str() {
                        "#csv" => comma = true,
                        "#dataonly" => data_only = true,
                        "#cmt_name" => comment_names = true,
                        _ => {}
                    }
                }
            }
            "#logic" => {
                widths = words
                    .map(|w| w.parse::<usize>().map_err(|_| "Invalid logic width"))
                    .collect::<Result<_, _>>()?;
            }
            "#radix" => {
                radix = match words.next() {
                    Some("binary") => 2,
                    Some("octal") => 8,
                    Some("decimal") => 10,
                    Some("hex") => 16,
                    _ => return Err("Invalid table radix".into()),
                };
            }
            "#sweep" => {
                if let Some(p) = plot.take() {
                    out.push(p.finish(caption));
                }
                let name = sweep.ok_or("Sweep without declaration")?;
                let val = engineering(words.next().ok_or("Missing sweep value")?)?;
                if !val.is_finite() {
                    return Err("Invalid sweep value".into());
                }
                caption = format!("{title} · {name}={val}");
                saw_sweep = true;
            }
            _ if line.starts_with('#') => comment = line[1..].trim(),
            _ if line.starts_with(['!', '*', ';']) => {}
            _ => {
                if plot.is_none()
                    && line.contains(',')
                    && line
                        .split_once(',')
                        .is_some_and(|(t, _)| t.split_whitespace().count() == 1)
                {
                    comma = true
                }
                let row = fields(line, comma)?;
                if plot.is_none()
                    && engineering(&row[0]).is_err()
                    && !(data_only && !widths.is_empty() && !header.is_empty())
                {
                    header = row.into_iter().map(Cow::into_owned).collect();
                    continue;
                }
                if plot.is_none() {
                    if sweep.is_some() && !saw_sweep {
                        return Err("Missing outer sweep coordinate".into());
                    }
                    if comment_names && !comment.is_empty() {
                        header = fields(comment, comma)?
                            .into_iter()
                            .map(Cow::into_owned)
                            .collect();
                    }
                    plot = Some(Plot::new(&header, row.len(), form, &widths, data_only)?);
                }
                plot.as_mut().unwrap().add(&row, form, radix)?;
            }
        }
    }
    if let Some(p) = plot {
        out.push(p.finish(caption))
    }
    if out.is_empty() {
        return Err("No waveform table samples".into());
    }
    Ok(out)
}

pub(super) fn indexed_out(s: &str) -> Result<Vec<Dataset>, String> {
    use std::collections::HashMap;
    let mut lines = s.lines();
    let sig = lines.next().unwrap_or("").trim().to_ascii_lowercase();
    if !sig.starts_with(";! output_format 5.") {
        return Err("Unsupported WaveView OUT version".into());
    }
    let mut codes = HashMap::new();
    let mut traces = Vec::<(String, String, Vec<f64>, Values)>::new();
    let mut res_t = None;
    let mut volts = 1.;
    let mut amps = 1.;
    let mut tick = None;
    for line in lines
        .map(str::trim)
        .filter(|s| !s.is_empty() && !s.starts_with(';'))
    {
        let words = fields(line, false)?;
        let key = words[0].to_ascii_lowercase();
        match (key.as_str(), words.len()) {
            (".index", 4) => {
                let kind = words[3].to_ascii_lowercase();
                let y = match kind.as_str() {
                    "v" | "i" => Values::analog(vec![]),
                    "l" => Values::Logic(LogicSamples::default()),
                    _ => return Err("Invalid OUT node type".into()),
                };
                if codes.insert(words[2].to_string(), traces.len()).is_some() {
                    return Err("Duplicate OUT node ID".into());
                }
                traces.push((words[1].to_string(), kind, vec![], y));
            }
            (".time_resolution" | ".voltage_resolution" | ".current_resolution", 2) => {
                let r = number(&words[1])?;
                if r <= 0. || !r.is_finite() {
                    return Err("Invalid OUT resolution".into());
                }
                match key.as_str() {
                    ".time_resolution" => res_t = Some(r),
                    ".voltage_resolution" => volts = r,
                    _ => amps = r,
                }
            }
            _ if key.starts_with('.') => {}
            (_, 1) => {
                let n = key.parse::<i64>().map_err(|_| "Invalid OUT timestamp")? as f64
                    * res_t.ok_or("Missing OUT time resolution")?;
                if !n.is_finite() || tick.is_some_and(|t| n < t) {
                    return Err("Decreasing OUT timestamps".into());
                }
                tick = Some(n);
            }
            (_, 2) => {
                let i = *codes.get(words[0].as_ref()).ok_or("Unknown OUT node ID")?;
                let (_, kind, x, y) = &mut traces[i];
                x.push(tick.ok_or("Missing OUT timestamp")?);
                match y {
                    Values::Analog(v) => {
                        Arc::make_mut(v).push(number(&words[1])? * if kind == "v" { volts } else { amps })
                    }
                    Values::Logic(v) => v.push_str(match words[1].to_ascii_lowercase().as_str() {
                        "0" => "0",
                        "1" => "1",
                        "5" | "z" => "z",
                        _ => "x",
                    }),
                }
            }
            _ => return Err("Invalid WaveView OUT event".into()),
        }
    }
    if traces.iter().all(|(_, _, x, _)| x.is_empty()) {
        return Err("WaveView OUT file has no events".into());
    }
    Ok(vec![Dataset {
        name: "WaveView OUT".into(),
        unit: "ns".into(),
        signals: traces
            .into_iter()
            .map(|(name, _, x, y)| Signal {
                name,
                x: x.into(),
                y,
            })
            .collect(),
    }])
}
