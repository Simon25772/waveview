//! Export the selected traces and publish a completed file atomically.
mod formats;
use super::{formula::general, number, Answer, State, Wave};
use std::{
    collections::BTreeSet,
    io::{BufWriter, Write},
    path::Path,
};
pub(super) struct Settings {
    bounds: (Option<f64>, Option<f64>, Option<f64>),
    offset: f64,
    precision: usize,
    delimiter: Option<char>,
    style: String,
    csv: bool,
    high: f64,
    low: f64,
    rise: f64,
    fall: f64,
}
impl Default for Settings {
    fn default() -> Self {
        Self {
            bounds: (None, None, None),
            offset: 0.0,
            precision: 5,
            delimiter: None,
            style: "[#]".into(),
            csv: false,
            high: 3.3,
            low: 0.0,
            rise: 1e-11,
            fall: 1e-11,
        }
    }
}
fn write_error(e: std::io::Error) -> String {
    e.to_string()
}
fn exponential(v: f64, digits: usize) -> String {
    let e = format!("{:.*E}", digits - 1, v);
    if let Some((n, p)) = e.split_once('E') {
        format!("{n}E{:+03}", p.parse::<i32>().unwrap_or_default())
    } else {
        e
    }
}
impl Settings {
    fn grid(&self, waves: &[&Wave], uniform: bool, pwl: bool) -> Result<Vec<f64>, String> {
        let (mut start, mut end) = (f64::INFINITY, f64::NEG_INFINITY);
        for &w in waves {
            if let (Some(a), Some(b)) = (w.x().first(), w.x().last()) {
                start = start.min(a * w.factor());
                end = end.max(b * w.factor());
            }
        }
        if let Some(lo) = self.bounds.0 {
            start = start.max(lo);
        }
        if let Some(hi) = self.bounds.1 {
            end = end.min(hi);
        }
        if pwl && self.offset != 0.0 {
            start = start.max(self.offset);
        }
        if end < start {
            return Err("waveform and export interval do not intersect".into());
        }
        if let Some(step) = self.bounds.2.filter(|_| uniform) {
            let n = ((end - start) / step + 1e-12).floor() + 1.0;
            if n > 10_000_000.0 {
                return Err("export exceeds ten million resampled coordinates".into());
            }
            return Ok((0..n as usize).map(|i| start + i as f64 * step).collect());
        }
        let mut grid = vec![start, end];
        let mut shared = BTreeSet::new();
        for &w in waves {
            let scale = w.factor();
            if !shared.insert((w.x().as_ptr(), w.x().len(), scale.to_bits())) {
                continue;
            }
            let a = w.x().partition_point(|&t| t * scale < start);
            let b = w.x().partition_point(|&t| t * scale <= end);
            grid.extend(w.x()[a..b].iter().map(|x| x * scale));
        }
        grid.sort_by(f64::total_cmp);
        grid.dedup();
        Ok(grid)
    }
    fn value(&self, w: &Wave, t: f64) -> Result<Option<String>, String> {
        let x = w.x();
        if x.is_empty() || t < x[0] * w.factor() || w.width == 0 && t > x[x.len() - 1] * w.factor()
        {
            return Ok(None);
        }
        let v = w.at(t / w.factor())?;
        Ok(Some(if w.width == 0 {
            general(v.parse().unwrap_or(f64::NAN), self.precision)
        } else {
            v
        }))
    }
    fn table(
        &self,
        mut out: impl Write,
        waves: &[&Wave],
        labels: &[String],
        nox: bool,
    ) -> Result<(), String> {
        let sep = if self.csv { "," } else { " " };
        writeln!(
            out,
            "#format table{}{} ## Waveform Studio",
            if nox { " #dataonly" } else { "" },
            if self.csv { " #csv" } else { "" }
        )
        .map_err(write_error)?;
        if waves.iter().any(|w| w.width != 0) {
            writeln!(
                out,
                "#logic {}",
                waves
                    .iter()
                    .map(|w| w.width.to_string())
                    .collect::<Vec<_>>()
                    .join(" ")
            )
            .map_err(write_error)?;
        }
        let quote = |s: &str| {
            if s.contains(sep) || s.contains(['\n', '\r', '"']) {
                format!("\"{}\"", s.replace('"', "\"\""))
            } else {
                s.to_owned()
            }
        };
        let mut headers = Vec::new();
        if !nox {
            headers.push(match waves[0].unit.as_str() {
                "Hz" | "kHz" | "MHz" | "GHz" => "FREQUENCY".into(),
                "s" | "ms" | "us" | "µs" | "ns" | "ps" | "fs" => "TIME".into(),
                unit => quote(unit),
            });
        }
        headers.extend(labels.iter().map(|s| quote(s)));
        writeln!(out, "{}", headers.join(sep)).map_err(write_error)?;
        for t in self.grid(waves, true, false)? {
            let mut cells = Vec::with_capacity(waves.len() + 1);
            if !nox {
                cells.push(general(t - self.offset, self.precision));
            }
            for w in waves {
                cells.push(self.value(w, t)?.unwrap_or_else(|| {
                    if w.width == 0 {
                        "NaN".into()
                    } else {
                        "x".repeat(w.width)
                    }
                }));
            }
            writeln!(out, "{}", cells.join(sep)).map_err(write_error)?;
        }
        Ok(())
    }
    fn pwl(&self, mut out: impl Write, waves: &[&Wave], labels: &[String]) -> Result<(), String> {
        writeln!(out, "* Waveform Studio SPICE PWL").map_err(write_error)?;
        let mut nodes = BTreeSet::new();
        for (&wave, label) in waves.iter().zip(labels) {
            let grid = self.grid(&[wave], false, true)?;
            let bus = wave.width > 1;
            let range = label
                .strip_suffix(']')
                .and_then(|n| n.rsplit_once('['))
                .and_then(|(base, range)| {
                    let (a, b) = range.split_once(':')?;
                    Some((base, a.parse::<isize>().ok()?, b.parse::<isize>().ok()?))
                });
            for k in 0..wave.width.max(1) {
                let mut net = label.clone();
                let mut prefix = 'V';
                if bus {
                    let (base, msb, lsb) = range.unwrap_or((label, (wave.width - 1) as isize, 0));
                    let index = if msb >= lsb {
                        msb - k as isize
                    } else {
                        msb + k as isize
                    };
                    net = format!("{base}{}", self.style.replace('#', &index.to_string()));
                } else if label.ends_with(')')
                    && (label.starts_with("v(")
                        || label.starts_with("i(")
                        || label.starts_with("V(")
                        || label.starts_with("I("))
                {
                    prefix = label.as_bytes()[0].to_ascii_uppercase() as char;
                    net = label[2..label.len() - 1].into();
                }
                if net.is_empty()
                    || !net
                        .chars()
                        .all(|c| c.is_alphanumeric() || "_./:$![]<>+-".contains(c))
                    || !nodes.insert((prefix, net.to_ascii_lowercase()))
                {
                    return Err(format!("invalid or duplicate source node {net}"));
                }
                writeln!(out, "{prefix}{net} {net} 0 PWL(").map_err(write_error)?;
                let mut previous = None;
                for (i, &x) in grid.iter().enumerate() {
                    let mut t = x - self.offset;
                    if t < 0.0 {
                        return Err("PWL requires nonnegative time coordinates".into());
                    }
                    let v = wave.at(x / wave.factor())?;
                    let y = if wave.width == 0 {
                        v.parse().map_err(|_| "expected an analog level")?
                    } else {
                        match v.as_bytes().get(k) {
                            Some(b'0') => self.low,
                            Some(b'1') => self.high,
                            _ => continue,
                        }
                    };
                    let mut emit = |t, y| {
                        writeln!(
                            out,
                            "+ {}  {}",
                            exponential(t, self.precision),
                            exponential(y, self.precision)
                        )
                        .map_err(write_error)
                    };
                    if wave.width != 0 && previous.is_some_and(|p| p != y) {
                        let p = previous.unwrap();
                        emit(t, p)?;
                        let slew = if y > p { self.rise } else { self.fall };
                        t += grid.get(i + 1).map_or(slew, |next| slew.min(next - x));
                    }
                    if wave.width == 0 || previous != Some(y) || i + 1 == grid.len() {
                        emit(t, y)?;
                    }
                    previous = Some(y);
                }
                if previous.is_none() {
                    return Err(format!("waveform contains no known level at {net}"));
                }
                writeln!(out, "+)").map_err(write_error)?;
            }
        }
        Ok(())
    }
}
impl State {
    pub(super) fn export_command(&mut self, args: &[&str]) -> Answer {
        let e = &mut self.export;
        match args {
            ["sx_export_range", a, b, rest @ ..] if rest.len() <= 1 => {
                let a = if a.eq_ignore_ascii_case("begin") {
                    None
                } else {
                    Some(number(a)?)
                };
                let b = if b.eq_ignore_ascii_case("end") {
                    None
                } else {
                    Some(number(b)?)
                };
                let step = rest.first().map(|s| number(s)).transpose()?;
                if a.zip(b).is_some_and(|(a, b)| a > b) || step.is_some_and(|s| s <= 0.0) {
                    return Err("invalid export range".into());
                }
                e.bounds = (a, b, step);
            }
            ["sx_export_offset", v] => e.offset = number(v)?,
            ["sx_export_pwl_level", h, l] => {
                let v = (number(h)?, number(l)?);
                (e.high, e.low) = v;
            }
            ["sx_export_pwl_slew", r, f] => {
                let v = (number(r)?, number(f)?);
                if v.0 < 0.0 || v.1 < 0.0 {
                    return Err("negative slew duration".into());
                }
                (e.rise, e.fall) = v;
            }
            ["sx_export_precision", n] => {
                e.precision = n
                    .parse()
                    .ok()
                    .filter(|n| (1..=17).contains(n))
                    .ok_or("precision must be 1 to 17")?
            }
            ["sx_export_csv", v @ ("on" | "off")] => e.csv = *v == "on",
            ["sx_export_delimiter", v @ ("." | "/" | ":" | "_")] => e.delimiter = v.chars().next(),
            ["sx_export_bus_index_style", style @ ("_#" | "_#_" | "[#]" | "<#>")] => {
                e.style = (*style).into()
            }
            [kind @ ("sx_export_data" | "sx_export_pwl" | "sx_export_mfile" | "sx_export_out"
            | "sx_export_vcd"), filename, spec, opts @ ..] => {
                if opts.iter().any(|s| !matches!(*s, "-nox" | "-netname")) {
                    return Err("unsupported export option".into());
                }
                let mut waves = Vec::new();
                for id in self.resolve_waves(spec)? {
                    let w = self.wave(&id)?;
                    if waves.first().is_some_and(|p: &&Wave| p.file != w.file) {
                        return Err("choose waveforms in the same dataset".into());
                    }
                    if !waves.iter().any(|p| std::ptr::eq(*p, w)) {
                        waves.push(w);
                    }
                }
                let e = &self.export;
                let names = waves
                    .iter()
                    .map(|w| {
                        let mut n = w.name.as_str();
                        if opts.contains(&"-netname")
                            && (n.starts_with("v(") || n.starts_with("i("))
                            && n.ends_with(')')
                        {
                            n = &n[2..n.len() - 1];
                        }
                        if let Some(d) = e.delimiter {
                            n.replace(['.', '/'], &d.to_string())
                        } else {
                            n.to_string()
                        }
                    })
                    .collect::<Vec<_>>();
                let path = Path::new(filename);
                self.guard_destination(path)?;
                let dir = path
                    .parent()
                    .filter(|p| !p.as_os_str().is_empty())
                    .unwrap_or(Path::new("."));
                let mut temp = tempfile::NamedTempFile::new_in(dir).map_err(write_error)?;
                let mut out = BufWriter::new(temp.as_file_mut());
                match *kind {
                    "sx_export_data" => {
                        e.table(&mut out, &waves, &names, opts.contains(&"-nox"))?
                    }
                    "sx_export_pwl" => e.pwl(&mut out, &waves, &names)?,
                    "sx_export_mfile" => e.matlab(&mut out, &waves, &names)?,
                    _ => e.changes(&mut out, kind, &waves, &names)?,
                }
                out.flush().map_err(write_error)?;
                drop(out);
                temp.persist(path).map_err(|e| e.error.to_string())?;
            }
            _ => return Err("invalid export command or options".into()),
        }
        Ok(String::new())
    }
}
