//! Graph commands sharing the data used to draw the selected panel.
use super::{empty, list, number, scene, Answer, Graph, State, NULL};
use crate::{
    ace::{formula::general, Samples, Wave},
    analysis::eye::display::Mask,
    io::{LogicSamples, Signal, Values},
    session,
};
use std::{io::Write, path::Path, sync::Arc};
impl Graph {
    pub(super) fn panel_tools(&mut self, s: &mut State, args: &[&str]) -> Answer {
        match args {
            ["sx_expand_bus", p] => self.expand_bus(s, p),
            ["sx_export_hist_meas", path, p] => self.histogram_report(s, Path::new(path), p),
            ["sx_get_eye_cursor_height" | "sx_get_eye_cursor_width", cursor] => {
                let (p, x) = self
                    .markers
                    .get(*cursor)
                    .cloned()
                    .ok_or("unknown vertical cursor")?;
                let id = self.panel_eye(s, &p)?;
                let eye = s.eyes.get(&id).ok_or("cursor requires an eye panel")?;
                let [a, b, lo, hi] = eye.folded.cursor_bounds(x, 0.)?;
                Ok(if args[0].ends_with("height") {
                    hi - lo
                } else {
                    b - a
                }
                .to_string())
            }
            ["sx_config_eye", id, p, stat, opts @ ..] => {
                if !stat.is_empty() && *stat != NULL {
                    return Err("expected NULL for a transient eye mask".into());
                }
                let panel = self.panel(p)?;
                if panel.eye.as_deref() != Some(id) {
                    return Err("eye object and panel do not match".into());
                }
                let eye = s.eyes.get_mut(*id).ok_or("unknown eye")?;
                let mut mask = eye.mask.clone().unwrap_or_default();
                configure(&mut mask, opts)?;
                mask.update(&eye.folded)?;
                eye.report.insert("mask_pass", vec![f64::from(mask.passed)]);
                eye.mask = Some(mask);
                empty()
            }
            ["wvs_chart_eye_mask", p] => {
                let panel = self.panel(p)?;
                let opt = panel
                    .eye
                    .as_ref()
                    .and_then(|id| s.eyes.get(id))
                    .and_then(|e| e.mask.as_ref());
                let Some(m) = opt.filter(|m| m.shown && !m.hidden) else {
                    return empty();
                };
                let a = self.limits(s, panel, 0, false);
                let b = self.limits(s, panel, 1, false);
                let xy = list(m.points.iter().flat_map(|p| {
                    [
                        scene::project(p[0], a, panel.axes[0].scale == "log").to_string(),
                        (1. - scene::project(p[1], b, panel.axes[1].scale == "log")).to_string(),
                    ]
                }));
                Ok(list([
                    m.color.to_owned(),
                    u8::from(m.on_top).to_string(),
                    xy,
                ]))
            }
            _ => Err("invalid panel command".into()),
        }
    }
    fn histogram_report(&self, s: &State, path: &Path, p: &str) -> Answer {
        let panel = self.panel(p)?;
        if panel.kind != "histogram" || panel.lines.is_empty() {
            return Err("select a histogram containing at least one waveform".into());
        }
        session::check_destination(path, s.files.values().map(|f| f.path.as_path()))?;
        let mut report = String::from("# SAVED HISTOGRAM MEASURES\n# Waveform Studio\n");
        for l in &panel.lines {
            let w = s.wave(&self.lines[l].wave)?;
            let Some((lo, hi, counts)) = scene::histogram(w, panel.bins) else {
                continue;
            };
            let (mut n, mut avg, mut sq) = (0usize, 0., 0.);
            for y in (0..w.x().len()).filter_map(|i| w.numeric(i).filter(|v| v.is_finite())) {
                n += 1;
                let d = y - avg;
                avg += d / n as f64;
                sq += d * (y - avg);
            }
            let sigma = if n > 1 {
                (sq / (n - 1) as f64).sqrt()
            } else {
                0.
            };
            report.push_str(&format!("\n# {}\n", w.name));
            for (k, y) in [
                ("μ", avg),
                ("σ", sigma),
                ("RANGE", hi - lo),
                ("BIN-Width", (hi - lo) / counts.len() as f64),
            ] {
                report.push_str(&format!("{k}={}\n", general(y, 3)));
            }
        }
        session::atomic_write(path, |f| f.write_all(report.as_bytes()))?;
        empty()
    }
    fn expand_bus(&mut self, s: &mut State, p: &str) -> Answer {
        let buses: Vec<_> = self
            .panel(p)?
            .lines
            .iter()
            .map(|l| self.lines[l].wave.clone())
            .filter(|id| s.waves[id].width > 1)
            .collect();
        if buses.is_empty() {
            return Err("panel contains no digital buses".into());
        }
        for id in buses {
            let w = s.wave(&id)?;
            let source = w.file.clone();
            let unit = w.unit.clone();
            let width = w.width;
            let axis: Arc<[f64]> = match &w.samples {
                Samples::Loaded(sig) => sig.x.clone(),
                _ => Arc::from(w.x()),
            };
            let (base, first, step) = bit_range(&w.name, width);
            let base = base.to_owned();
            let mut found = vec![None; width];
            for (i, item) in found.iter_mut().enumerate() {
                let name = format!("{base}[{}]", first + i as i128 * step);
                if let Some(id) = s.files[&source]
                    .waves
                    .iter()
                    .find(|k| s.waves[*k].name == name)
                {
                    *item = Some(id.clone());
                }
            }
            let mut bits = vec![LogicSamples::default(); width];
            let missing: Vec<_> = (0..width).filter(|&j| found[j].is_none()).collect();
            let sample_count = if missing.is_empty() { 0 } else { w.x().len() };
            for i in 0..sample_count {
                let sample = match &w.samples {
                    Samples::Loaded(sig) => match &sig.y {
                        Values::Logic(x) => x.get(i).unwrap_or("x"),
                        _ => return Err("not a digital bus".into()),
                    },
                    Samples::Logic(_, x) => x[i].as_str(),
                    _ => return Err("not a digital bus".into()),
                };
                let word = sample.as_bytes();
                let pad = width.saturating_sub(word.len());
                let head = match word.first() {
                    Some(b'X' | b'x') => "x",
                    Some(b'Z' | b'z') => "z",
                    _ => "0",
                };
                for &j in &missing {
                    let sym = if j < pad {
                        head
                    } else {
                        match word.get(j - pad) {
                            Some(b'0') => "0",
                            Some(b'1') => "1",
                            Some(b'z' | b'Z') => "z",
                            _ => "x",
                        }
                    };
                    bits[j].push_str(sym);
                }
            }
            for (i, (old, samples)) in found.into_iter().zip(bits).enumerate() {
                let k = if let Some(k) = old {
                    k
                } else {
                    let name = format!("{base}[{}]", first + i as i128 * step);
                    let id = s.handle("wave");
                    let sig = Signal {
                        name: name.clone(),
                        x: axis.clone(),
                        y: Values::Logic(samples),
                    };
                    s.waves.insert(
                        id.clone(),
                        Wave {
                            file: source.clone(),
                            name,
                            unit: unit.clone(),
                            samples: Samples::Loaded(sig.into()),
                            width: 1,
                            alias: String::new(),
                            imag: None,
                            direct_complex: false,
                            yunit: None,
                            attributes: Default::default(),
                            cache: Default::default(),
                        },
                    );
                    s.files.get_mut(&source).unwrap().waves.push(id.clone());
                    id
                };
                if !self.panels[p].lines.iter().any(|l| self.lines[l].wave == k) {
                    self.add_line(s, p, &k)?;
                }
            }
        }
        empty()
    }
}
fn bit_range(name: &str, width: usize) -> (&str, i128, i128) {
    if let Some((base, range)) = name.strip_suffix(']').and_then(|s| s.rsplit_once('[')) {
        if let Some((a, b)) = range.split_once(':').and_then(|(a, b)| {
            Some((
                a.parse::<i64>().ok()? as i128,
                b.parse::<i64>().ok()? as i128,
            ))
        }) {
            if (a - b).unsigned_abs() + 1 == width as u128 {
                return (base, a, if b > a { 1 } else { -1 });
            }
        }
    }
    (name, width as i128 - 1, -1)
}
fn boolean(s: &str) -> Option<bool> {
    match s.to_ascii_lowercase().as_str() {
        "1" | "true" | "on" => Some(true),
        "0" | "false" | "off" => Some(false),
        _ => None,
    }
}
fn configure(m: &mut Mask, opts: &[&str]) -> Result<(), String> {
    let mut iter = opts.iter().copied().peekable();
    while let Some(key) = iter.next() {
        match key {
            "-maskw" | "-maskh" | "-maskx" => {
                let n = number(iter.next().ok_or("missing mask size")?)?;
                match key {
                    "-maskw" => m.width = n,
                    "-maskh" => m.height = n,
                    _ => m.shoulder = n,
                }
            }
            "-maskcolor" => {
                m.color = match iter
                    .next()
                    .ok_or("missing mask color")?
                    .to_ascii_lowercase()
                    .as_str()
                {
                    "default" | "yellow" => "#ffe96e",
                    "red" => "#ff6666",
                    "green" => "#59d394",
                    "cyan" => "#60dfe7",
                    "white" => "#ffffff",
                    _ => return Err("unknown mask color".into()),
                };
            }
            "-absmask" | "-maskabs" | "-centermask" | "-showmask" | "-maskontop" | "-hidemask" => {
                let val = if let Some(v) = iter.peek().and_then(|s| boolean(s)) {
                    iter.next();
                    v
                } else {
                    true
                };
                match key {
                    "-absmask" | "-maskabs" => m.absolute = val,
                    "-centermask" => m.centered = val,
                    "-showmask" => m.shown = val,
                    "-maskontop" => m.on_top = val,
                    _ => m.hidden = val,
                }
            }
            _ => return Err(format!("unknown transient eye mask option {key}")),
        }
    }
    Ok(())
}
