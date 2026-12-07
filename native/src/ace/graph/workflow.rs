//! Derived traces and readouts for statistical, time-domain, and large-signal measurements.
use super::{
    advanced::{anchor, level, mid, opt, options, runs},
    empty, general,
    readout::eng,
    Answer, Graph, Measure, Panel, State,
};
use crate::ace::{Samples, Wave};
use std::collections::BTreeMap;

pub(super) fn is_db(s: &str) -> bool {
    matches!(s, "db" | "db20" | "db10" | "dbm10")
}
pub(super) fn scale_name(s: &str) -> &str {
    match s {
        "" => "linear",
        "db" | "db20" => "dB20",
        "db10" => "dB10",
        "dbm10" => "dBm10",
        other => other,
    }
}
pub(super) fn db(v: f64, scale: &str) -> f64 {
    if !is_db(scale) {
        return v;
    }
    if !v.is_finite() || v == 0. {
        return f64::NAN;
    }
    (if matches!(scale, "db" | "db20") {
        20.
    } else {
        10.
    }) * v.abs().log10()
        + if scale == "dbm10" { 30. } else { 0. }
}
/// Gaussian tail via the Abramowitz–Stegun 26.2.17 rational approximation.
fn tail(x: f64) -> f64 {
    let t = 1. / (1. + 0.2316419 * x);
    (-x * x * 0.5).exp() / std::f64::consts::TAU.sqrt()
        * t
        * (0.319381530
            + t * (-0.356563782 + t * (1.781477937 + t * (-1.821255978 + t * 1.330274429))))
}
fn cycles(w: &Wave, at: f64) -> Result<Vec<(f64, f64, Option<f64>)>, String> {
    let mut points = vec![];
    for run in runs(w, at)? {
        for pts in run.rise.windows(2) {
            let dt = pts[1] - pts[0];
            if dt > 0. {
                let fall = run
                    .fall
                    .get(run.fall.partition_point(|t| *t <= pts[0]))
                    .filter(|t| **t <= pts[1]);
                points.push((pts[1], dt, fall.map(|v| 100. * (v - pts[0]) / dt)));
            }
        }
    }
    Ok(points)
}
impl Graph {
    pub(super) fn set_scale(&mut self, s: &State, p: &str, axis: usize, name: &str) -> Answer {
        let value = match name.to_lowercase().as_str() {
            "log10" | "log" => "log",
            "linear" => "linear",
            "db20" | "db" => "db",
            "db10" => "db10",
            "dbm10" => "dbm10",
            _ => return Err("unsupported graphical axis scale".into()),
        };
        let model = self.panel(p)?;
        if is_db(value)
            && (model.kind != "linear"
                || model
                    .lines
                    .iter()
                    .any(|l| s.waves[&self.lines[l].wave].width > 0))
        {
            return Err("decibel axes require analog waveforms".into());
        }
        let ax = &mut self.panels.get_mut(p).unwrap().axes[axis];
        if value != ax.scale && (is_db(value) || is_db(&ax.scale)) {
            ax.visible = None;
        }
        ax.scale = value.into();
        empty()
    }
    pub(super) fn right_range(&self, s: &State, p: &Panel) -> [f64; 2] {
        let mut r = [f64::INFINITY, f64::NEG_INFINITY];
        for l in &p.lines {
            let w = &s.waves[&self.lines[l].wave];
            if w.name.to_lowercase().starts_with("i(") {
                if let Ok(m) = w.metrics(None) {
                    r = [r[0].min(m.min), r[1].max(m.max)]
                }
            }
        }
        if r[0] > r[1] {
            [0., 1.]
        } else {
            r
        }
    }
    pub(super) fn cycle_plot(&mut self, s: &mut State, id: &str, dest: Option<String>) -> Answer {
        let m = &self.measures[id];
        let l = &self.lines[&m.line];
        let w = s.wave(&l.wave)?;
        let o = options(m, &["-y", "-x", "-ytype", "-yrange"])?;
        let t = level(w, &o, "-y")?;
        let rows = cycles(w, t)?;
        let serial = self
            .cycle_counts
            .entry((l.wave.clone(), m.op.clone()))
            .or_default();
        let kinds = if m.op == "freq" {
            vec!["FVST", "PVST"]
        } else {
            vec!["DVST"]
        };
        let mut traces = vec![];
        for prefix in kinds {
            let mut x = vec![];
            let mut y = vec![];
            for &(at, period, duty) in &rows {
                let Some(v) = (match prefix {
                    "FVST" => Some(1. / period),
                    "PVST" => Some(period),
                    _ => duty,
                }) else {
                    continue;
                };
                x.push(at);
                y.push(v)
            }
            if x.is_empty() {
                return Err("no complete cycles".into());
            }
            traces.push((format!("FVST.{prefix}_{serial}|{}", w.name), x, y));
        }
        *serial += 1;
        let view = dest.unwrap_or_else(|| self.add_view());
        self.active = view.clone();
        for (label, x, y) in traces {
            let id = s.publish(&label, "s".into(), Samples::Analog(x, y), 0, None)?;
            let p = self.add_panel(&view, "linear", None)?;
            self.add_line(s, &p, &id)?;
        }
        empty()
    }
    pub(super) fn workflow_readout(&self, s: &State, m: &Measure) -> Option<Answer> {
        let op = m.op.as_str();
        if !matches!(
            op,
            "cpk"
                | "yield"
                | "dpu"
                | "overshoot"
                | "undershoot"
                | "settletime"
                | "duty"
                | "ipn"
                | "ip2"
                | "dbcp"
                | "p1db"
                | "ip3_sfdr"
                | "fvst"
                | "jitter"
        ) {
            return None;
        }
        Some((|| {
            let w = s.wave(&self.line(&m.line)?.wave)?;
            let ys = w.analog().ok_or("analog metric required")?;
            if matches!(op, "ipn" | "ip2" | "dbcp" | "p1db" | "ip3_sfdr") {
                return self.power(s, m, w);
            }
            if matches!(op, "fvst" | "jitter") {
                let mut o = BTreeMap::new();
                let mut args = m.options.iter();
                while let Some(k) = args.next() {
                    match k.as_str() {
                        "-ylock" | "-showyrange" => {}
                        "-x1" | "-x2" | "-x" | "-width" | "-y" | "-yrange" | "-ytype"
                        | "-crosstype" => {
                            let v = args.next().ok_or("missing event metric option")?;
                            if matches!(k.as_str(), "-x1" | "-x2" | "-x" | "-width") {
                                let n = super::number(v)?;
                                if k == "-width" && n <= 0. {
                                    return Err("jitter width must be positive".into());
                                }
                            }
                            o.insert(k.as_str(), v.as_str());
                        }
                        _ => return Err("unknown event metric option".into()),
                    }
                }
                return Ok(format!(
                    "{}: Y={}",
                    if op == "jitter" { "Jitter" } else { "FvsT" },
                    general(level(w, &o, "-y")?, 3)
                ));
            }
            if op == "duty" {
                let o = options(m, &["-x", "-y", "-yrange", "-ytype"])?;
                let at = opt(&o, "-x", mid(w))?;
                let closest = cycles(w, level(w, &o, "-y")?)?
                    .into_iter()
                    .filter_map(|(x, _, v)| v.map(|v| (x, v)))
                    .min_by(|a, b| (a.0 - at).abs().total_cmp(&(b.0 - at).abs()));
                return Ok(closest.map_or_else(
                    || "DutyCycle: ".into(),
                    |p| format!("DutyCycle: {}%", general(p.1, 3)),
                ));
            }
            if op == "settletime" {
                let o = options(m, &["-y", "-ytype", "-yrange", "-band", "-bandtype"])?;
                if !o.contains_key("-y") {
                    return Err("settling target required".into());
                }
                let target = level(w, &o, "-y")?;
                let raw = opt(&o, "-band", 5.)?;
                if raw < 0. {
                    return Err("negative settling band".into());
                }
                let band = match o.get("-bandtype").copied().unwrap_or("settlelevel") {
                    "absolute" => raw,
                    "settlelevel" | "level" | "percent" | "percentage" => target.abs() * raw / 100.,
                    "p2p" => {
                        let a = w.metrics(None)?;
                        (a.max - a.min) * raw / 100.
                    }
                    _ => return Err("invalid settling band type".into()),
                };
                let x = w.x();
                let last = ys
                    .iter()
                    .rposition(|y| !y.is_finite() || (*y - target).abs() > band);
                let t = match last {
                    None => x[0],
                    Some(i) if i + 1 == x.len() => x[i],
                    Some(i) if !ys[i].is_finite() || ys[i] == ys[i + 1] => x[i + 1],
                    Some(i) => {
                        let edge = if ys[i] > target {
                            target + band
                        } else {
                            target - band
                        };
                        x[i] + (x[i + 1] - x[i]) * ((edge - ys[i]) / (ys[i + 1] - ys[i]))
                    }
                };
                return Ok(format!("SettleTime: ST:{}", eng(t * w.factor())));
            }
            let o = options(m, &["-y1", "-y2", "-ytype", "-yrange", "-result"])?;
            let stats = w.metrics(None)?;
            let over = matches!(op, "overshoot" | "undershoot");
            let one = |k: &str, default: f64| {
                if o.contains_key(k) {
                    level(w, &o, k)
                } else {
                    Ok(stats.min + (stats.max - stats.min) * default)
                }
            };
            let a = one("-y1", if over { 0.1 } else { 0. })?;
            let b = one("-y2", if over { 0.9 } else { 1. })?;
            let (lo, hi) = (a.min(b), a.max(b));
            if over {
                let value = if op == "overshoot" {
                    stats.max - hi
                } else {
                    lo - stats.min
                }
                .max(0.);
                let (value, end) = match o.get("-result").copied().unwrap_or("absolute") {
                    "percent" | "percentage" if hi > lo => (100. * value / (hi - lo), "%"),
                    "absolute" => (value, ""),
                    _ => return Err("invalid overshoot result mode".into()),
                };
                return Ok(format!(
                    "{}: {}{end}",
                    if op == "overshoot" {
                        "Overshoot"
                    } else {
                        "Undershoot"
                    },
                    general(value, 3)
                ));
            }
            let vals = || ys.iter().copied().filter(|v| v.is_finite());
            let n = vals().count();
            if n == 0 {
                return Err("no finite samples".into());
            }
            let avg = vals().sum::<f64>() / n as f64;
            let sd = if n > 1 {
                (vals().map(|y| (y - avg).powi(2)).sum::<f64>() / (n - 1) as f64).sqrt()
            } else {
                0.
            };
            let (label, v) = match op {
                "cpk" => ("CPK", (hi - avg).min(avg - lo) / (3. * sd)),
                "yield" => (
                    "Yield",
                    vals().filter(|v| *v >= lo && *v <= hi).count() as f64 / n as f64,
                ),
                _ => (
                    "DPU",
                    if sd > 0. {
                        tail((lo - avg).abs() / sd) + tail((hi - avg).abs() / sd)
                    } else {
                        f64::NAN
                    },
                ),
            };
            Ok(format!(
                "{label}: Upper:{} Lower:{} {label}:{}",
                eng(hi),
                eng(lo),
                eng(v)
            ))
        })())
    }
    fn power(&self, s: &State, m: &Measure, w: &Wave) -> Answer {
        let mut opts = BTreeMap::new();
        let mut it = m.options.iter();
        let mut sfdr = false;
        let mut integrated = false;
        while let Some(k) = it.next() {
            match k.as_str() {
                "-sfdr" => sfdr = true,
                "-useintegnf" => integrated = true,
                "-refline" | "-x" | "-nf" | "-bw" | "-snr" | "-inf" | "-termorder" | "-gaindec" => {
                    opts.insert(
                        k.as_str(),
                        it.next().ok_or("missing power measure option")?.as_str(),
                    );
                }
                _ => return Err("unsupported power option".into()),
            }
        }
        let x = opt(&opts, "-x", mid(w))?;
        let y = anchor(w, x)?;
        let op = m.op.as_str();
        if matches!(op, "dbcp" | "p1db") {
            if x <= 0. || y <= 0. {
                return Ok("dBCP: ".into());
            }
            let loss = opt(&opts, "-gaindec", 1.)?;
            if loss < 0. {
                return Err("negative compression".into());
            }
            let gain = y / x * 10f64.powf(-loss / 10.);
            let mut prev = None;
            for (&t, &val) in w.x().iter().zip(w.analog().unwrap()) {
                let t = t * w.factor();
                if t <= 0. || !val.is_finite() {
                    prev = None;
                    continue;
                }
                let d = val - t * gain;
                let hit = if d == 0. {
                    Some(t)
                } else if let Some((before, v)) = prev {
                    if v > 0. && d < 0. {
                        Some(before + (t - before) * v / (v - d))
                    } else {
                        None
                    }
                } else {
                    None
                };
                if let Some(t) = hit {
                    return Ok(format!(
                        "dBCP: in:{} dBCP:{},{}",
                        eng(x),
                        eng(t),
                        eng(t * gain)
                    ));
                }
                prev = Some((t, d))
            }
            return Ok("dBCP: ".into());
        }
        if !opts.contains_key("-refline") {
            return Err("intercept point requires reference line".into());
        }
        let r = self.ref_wave(s, m, &opts)?;
        let rv = anchor(r, x)?;
        let order = if op == "ip3_sfdr" {
            3.
        } else {
            opt(&opts, "-termorder", 0.)?
        };
        if order == 1. {
            return Err("parallel extrapolations".into());
        }
        let xi = if x > 0. && y > 0. && rv > 0. {
            x * (y / rv).powf(1. / (order - 1.))
        } else {
            f64::NAN
        };
        let yi = xi * y / x;
        let fmt = |v: f64| {
            if !v.is_finite() {
                "Nan".into()
            } else if (0.01..1000.).contains(&v.abs()) {
                general(v, 3)
            } else {
                eng(v)
            }
        };
        let point = format!("{},{}", fmt(xi), fmt(yi));
        if op != "ip3_sfdr" {
            return Ok(format!("IPn: in:{} IPn:{point}", eng(x)));
        }
        if !sfdr {
            return Ok(format!("SFDR: in:{} IP3:{point}", eng(x)));
        }
        let nf = if integrated {
            opt(&opts, "-inf", 0.)?
        } else {
            let bw = opt(&opts, "-bw", 1.)?;
            if bw <= 0. {
                return Err("noise bandwidth must be positive".into());
            }
            opt(&opts, "-nf", 0.)? + 20. * bw.log10()
        };
        let low = -174. + nf + opt(&opts, "-snr", 0.)?;
        let span = 2. * (xi - low) / 3.;
        Ok(format!(
            "IP3: in:{} IP3:{point} inUpperLimit:{} inLowerLimit:{} SFDR:{}",
            eng(x),
            fmt(low + span),
            fmt(low),
            fmt(span)
        ))
    }
}
