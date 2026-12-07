use super::{analog, complex, number, Dataset};
use std::{
    collections::{HashMap, HashSet},
    sync::Arc,
};

fn words(s: &str) -> Result<Vec<&str>, String> {
    let mut out = Vec::new();
    let mut t = s.trim();
    while !t.is_empty() {
        let b = t.as_bytes()[0];
        if b == b'\'' || b == b'"' {
            let (val, rest) = t[1..]
                .split_once(b as char)
                .ok_or("Unclosed CSDF quoted field")?;
            out.push(val);
            t = rest.trim_start();
        } else {
            let n = if b"=;:/".contains(&b) {
                1
            } else {
                t.as_bytes()
                    .iter()
                    .position(|b| b.is_ascii_whitespace() || b"=;:/\"'".contains(b))
                    .unwrap_or(t.len())
            };
            out.push(&t[..n]);
            t = t[n..].trim_start();
        }
    }
    Ok(out)
}
#[derive(Default)]
struct Plot {
    meta: HashMap<String, String>,
    names: Vec<String>,
    events: Vec<Vec<(f64, f64, Option<f64>)>>,
}
impl Plot {
    fn finish(self) -> Result<Dataset, String> {
        let analysis = self
            .meta
            .get("ANALYSIS")
            .map(|s| s.to_ascii_uppercase())
            .unwrap_or_default();
        let title = match analysis.as_str() {
            "TR" | "TRAN" => "Transient Analysis",
            "AC" => "AC Analysis",
            "DC" | "SW" => "DC Sweep",
            "NOISE" => "Noise Analysis",
            "" => "CSDF",
            a => a,
        };
        let sweep =
            self.meta
                .get("SWEEPVAR")
                .map(String::as_str)
                .unwrap_or(match analysis.as_str() {
                    "AC" | "NOISE" => "HERTZ",
                    "TR" | "TRAN" => "TIME",
                    _ => "sweep",
                });
        let unit = match sweep.to_ascii_uppercase().as_str() {
            "TIME" => "s",
            "FREQ" | "FREQUENCY" | "HERTZ" => "Hz",
            "VOLTAGE" | "VOLTS" => "V",
            "CURRENT" | "AMPS" => "A",
            _ => sweep,
        };
        let mut signals = Vec::new();
        for (name, mut changes) in self.names.into_iter().zip(self.events) {
            if changes.is_empty() {
                continue;
            }
            if changes.windows(2).any(|v| v[0].0 > v[1].0) {
                changes.sort_by(|a, b| a.0.total_cmp(&b.0))
            }
            let cx = changes.iter().any(|v| v.2.is_some());
            let mut x = Vec::new();
            let mut re = Vec::new();
            let mut im = Vec::new();
            for (t, r, i) in changes {
                x.push(t);
                re.push(r);
                if cx {
                    im.push(i.unwrap_or(0.))
                }
            }
            let x: Arc<[f64]> = x.into();
            if cx {
                signals.extend(complex(&name, &x, re, im))
            } else {
                signals.push(analog(name, &x, re))
            }
        }
        if signals.is_empty() {
            return Err("Empty CSDF plot".into());
        }
        Ok(Dataset {
            name: title.into(),
            unit: unit.into(),
            signals,
        })
    }
    fn record(&mut self, mark: char, record: &str, out: &mut Vec<Dataset>) -> Result<(), String> {
        let f = words(record)?;
        match mark {
            'H' => {
                if self.events.iter().any(|v| !v.is_empty()) {
                    out.push(std::mem::take(self).finish()?)
                }
                *self = Plot::default();
                let mut t = f.as_slice();
                while t.len() >= 3 {
                    if t[1] == "=" {
                        self.meta.insert(t[0].to_ascii_uppercase(), t[2].into());
                        t = &t[3..]
                    } else {
                        t = &t[1..]
                    }
                }
            }
            'N' => {
                self.names = f
                    .into_iter()
                    .filter(|s| *s != ";")
                    .map(str::to_owned)
                    .collect();
                if self.names.is_empty()
                    || self
                        .meta
                        .get("NODES")
                        .is_some_and(|n| n.parse::<usize>().ok() != Some(self.names.len()))
                {
                    return Err("Invalid CSDF node count".into());
                }
                self.events = vec![vec![]; self.names.len()];
            }
            'C' => {
                let mut t = f.iter().copied().peekable();
                let x = number(t.next().ok_or("Missing CSDF coordinate")?)?;
                let n = t
                    .next()
                    .and_then(|s| s.parse::<usize>().ok())
                    .ok_or("Invalid CSDF row size")?;
                if !x.is_finite() || n > self.events.len() {
                    return Err("Invalid CSDF point".into());
                }
                let radix = if self
                    .meta
                    .get("SOURCE")
                    .is_some_and(|s| s.to_ascii_lowercase().contains("pspice"))
                {
                    16
                } else {
                    10
                };
                let mut seen = HashSet::new();
                for col in 0..n {
                    let re = number(t.next().ok_or("Missing CSDF value")?)?;
                    let im = if t.next_if_eq(&"/").is_some() {
                        Some(number(t.next().ok_or("Missing imaginary part")?)?)
                    } else {
                        None
                    };
                    let idx = if t.next_if_eq(&":").is_some() {
                        usize::from_str_radix(t.next().ok_or("Missing node index")?, radix)
                            .ok()
                            .and_then(|v| v.checked_sub(1))
                            .ok_or("Invalid CSDF node index")?
                    } else if n == self.events.len() {
                        col
                    } else {
                        return Err("Missing sparse CSDF node index".into());
                    };
                    if !seen.insert(idx) {
                        return Err("Duplicate CSDF node".into());
                    }
                    self.events
                        .get_mut(idx)
                        .ok_or("CSDF node out of range")?
                        .push((x, re, im));
                }
                if t.next().is_some() {
                    return Err("Extra CSDF values".into());
                }
            }
            ';' if self.events.iter().any(|v| !v.is_empty()) => {
                out.push(std::mem::take(self).finish()?)
            }
            _ => {}
        }
        Ok(())
    }
}
pub(super) fn read(s: &str) -> Result<Vec<Dataset>, String> {
    let mut plot = Plot::default();
    let mut out = Vec::new();
    let mut record = String::new();
    let mut mark = None;
    for line in s.lines().map(str::trim).filter(|s| !s.is_empty()) {
        if let Some(r) = line.strip_prefix('#') {
            if let Some(m) = mark {
                plot.record(m, &record, &mut out)?
            }
            record.clear();
            let mut chars = r.chars();
            mark = chars.next().map(|c| c.to_ascii_uppercase());
            record.push_str(chars.as_str().trim());
        } else {
            record.push(' ');
            record.push_str(line)
        }
    }
    if let Some(m) = mark {
        plot.record(m, &record, &mut out)?
    }
    if plot.events.iter().any(|v| !v.is_empty()) {
        out.push(plot.finish()?)
    }
    if out.is_empty() {
        return Err("No CSDF waveform data".into());
    }
    Ok(out)
}
