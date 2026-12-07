//! Cursor, swept, and frequency-band measurements on graphical lines.
use super::{number, readout::eng, Answer, Graph, Measure, State};
use crate::ace::{formula::general, Samples, Wave};
use std::collections::BTreeMap;

pub(super) fn options<'a>(
    m: &'a Measure,
    valid: &[&str],
) -> Result<BTreeMap<&'a str, &'a str>, String> {
    let mut out = BTreeMap::new();
    for items in m.options.chunks(2) {
        let [k, v] = items else {
            return Err("missing measurement option value".into());
        };
        if !valid.contains(&k.as_str()) || out.insert(k.as_str(), v.as_str()).is_some() {
            return Err(format!("unexpected measurement option {k}"));
        }
    }
    Ok(out)
}
type Options<'a> = BTreeMap<&'a str, &'a str>;
pub(super) fn opt(o: &Options, k: &str, default: f64) -> Result<f64, String> {
    o.get(k).map_or(Ok(default), |v| number(v))
}
pub(super) fn level(w: &Wave, o: &Options, k: &str) -> Result<f64, String> {
    let percentage = match o.get("-ytype").copied().unwrap_or("level") {
        "level" => !o.contains_key(k),
        "percent" | "percentage" => true,
        _ => return Err("invalid threshold mode".into()),
    };
    let val = opt(o, k, 50.)?;
    if !percentage {
        return Ok(val);
    }
    let (lo, hi) = match o.get("-yrange").copied().unwrap_or("pktopk") {
        "pktopk" | "topbase" | "signal" => {
            let m = w.metrics(None)?;
            (m.min, m.max)
        }
        r => {
            let (a, b) = r
                .split_once(',')
                .ok_or("expected two threshold range endpoints")?;
            let (a, b) = (number(a)?, number(b)?);
            (a.min(b), a.max(b))
        }
    };
    Ok(lo + (hi - lo) * val / 100.)
}
pub(super) fn anchor(w: &Wave, x: f64) -> Result<f64, String> {
    let mut t = x / w.factor();
    let xs = w.x();
    if xs.is_empty() || t < xs[0] || t > *xs.last().unwrap() {
        return Err("anchor outside source waveform".into());
    }
    let i = xs.partition_point(|&v| v < t);
    for &k in &[i, i.saturating_sub(1)] {
        if let Some(&v) = xs.get(k) {
            if (v - t).abs() <= 2. * (t.abs().next_up() - t.abs()) {
                t = v;
                break;
            }
        }
    }
    crate::analysis::interpolate(xs, w.analog().ok_or("an analog waveform is required")?, t)
        .filter(|v| v.is_finite())
        .ok_or("anchor is in a missing data interval".into())
}
#[derive(Default)]
pub(super) struct Crossings {
    pub(super) rise: Vec<f64>,
    pub(super) fall: Vec<f64>,
}
pub(super) fn runs(w: &Wave, target: f64) -> Result<Vec<Crossings>, String> {
    let xs = w.x();
    let ys = w.analog().ok_or("an analog waveform is required")?;
    let mut out = vec![];
    let mut run = Crossings::default();
    let scale = w.factor();
    for (t, y) in xs.windows(2).zip(ys.windows(2)) {
        if !y[0].is_finite() || !y[1].is_finite() {
            if !run.rise.is_empty() || !run.fall.is_empty() {
                out.push(std::mem::take(&mut run));
            }
            continue;
        }
        let dest = if y[0] < target && target <= y[1] {
            &mut run.rise
        } else if y[1] < target && target <= y[0] {
            &mut run.fall
        } else {
            continue;
        };
        let x = if y[0] == target {
            t[0]
        } else if y[1] == target {
            t[1]
        } else {
            t[0] + (t[1] - t[0]) * (target - y[0]) / (y[1] - y[0])
        };
        dest.push(x * scale);
    }
    out.push(run);
    Ok(out)
}
fn band(w: &Wave, op: &str, target: f64) -> Result<Option<f64>, String> {
    let runs = runs(w, target)?;
    if op == "lowpass" {
        return Ok(runs
            .iter()
            .flat_map(|r| r.fall.iter().copied())
            .min_by(f64::total_cmp));
    }
    if op == "highpass" {
        return Ok(runs
            .iter()
            .flat_map(|r| r.rise.iter().copied())
            .max_by(f64::total_cmp));
    }
    let stats = w.metrics(None)?;
    let peak = op == "bandpass";
    let ext = if peak { stats.max } else { stats.min };
    let i = w
        .analog()
        .unwrap()
        .iter()
        .position(|&v| v == ext)
        .ok_or("no finite extremum")?;
    let top = w.x()[i] * w.factor();
    for r in &runs {
        let (left, right) = if peak {
            (&r.rise, &r.fall)
        } else {
            (&r.fall, &r.rise)
        };
        if let (Some(a), Some(b)) = (
            left.iter().rev().find(|&&v| v <= top),
            right.iter().find(|&&v| v >= top),
        ) {
            if b > a {
                return Ok(Some(b - a));
            }
        }
    }
    Ok(None)
}
fn delay(w: &Wave, r: &Wave, o: &Options) -> Result<Vec<(f64, f64)>, String> {
    let events = |w: &Wave, level| -> Result<Vec<(f64, bool)>, String> {
        let mut out = vec![];
        for run in runs(w, level)? {
            out.extend(run.rise.into_iter().map(|t| (t, true)));
            out.extend(run.fall.into_iter().map(|t| (t, false)));
        }
        out.sort_by(|a, b| a.0.total_cmp(&b.0));
        Ok(out)
    };
    let first = events(w, level(w, o, "-y1")?)?;
    let reference = events(r, level(r, o, "-y2")?)?;
    let trig = o.get("-trigger").copied().unwrap_or("either");
    let other = o.get("-reftrigger").copied().unwrap_or("either");
    if !["either", "rise", "fall"].contains(&trig)
        || !["either", "rise", "fall", "same", "opposite"].contains(&other)
    {
        return Err("invalid delay trigger".into());
    }
    let mut out = vec![];
    let filter = |pol: Option<bool>| {
        reference
            .iter()
            .filter(|(_, d)| pol.is_none_or(|p| p == *d))
            .map(|p| p.0)
            .collect::<Vec<_>>()
    };
    let lists = [filter(None), filter(Some(true)), filter(Some(false))];
    for (t, up) in first {
        if trig == "rise" && !up || trig == "fall" && up {
            continue;
        }
        let i = match other {
            "either" => 0,
            "rise" => 1,
            "fall" => 2,
            "same" => {
                if up {
                    1
                } else {
                    2
                }
            }
            _ => {
                if up {
                    2
                } else {
                    1
                }
            }
        };
        let ts = &lists[i];
        let k = ts.partition_point(|&v| v < t);
        let best = ts[k.saturating_sub(1)..(k + 1).min(ts.len())]
            .iter()
            .min_by(|a, b| (t - **a).abs().total_cmp(&(t - **b).abs()));
        if let Some(ref_t) = best {
            out.push((t, t - ref_t));
        }
    }
    Ok(out)
}
const DELAY_OPTIONS: &[&str] = &[
    "-refline",
    "-x1",
    "-x2",
    "-y1",
    "-y2",
    "-trigger",
    "-reftrigger",
    "-ytype",
    "-yrange",
    "-showyrange",
    "-showrefyrange",
];
pub(super) fn mid(w: &Wave) -> f64 {
    (w.x()[0] / 2. + w.x()[w.x().len() - 1] / 2.) * w.factor()
}
fn ystr(v: f64) -> String {
    if (0.01..1000.).contains(&v.abs()) {
        general(v, 3)
    } else {
        eng(v)
    }
}
impl Graph {
    pub(super) fn ref_wave<'a>(
        &self,
        s: &'a State,
        m: &Measure,
        o: &Options,
    ) -> Result<&'a Wave, String> {
        let source = self.line(&m.line)?;
        let l = match o.get("-refline") {
            Some(id) => self.line(id)?,
            None => source,
        };
        if l.panel != source.panel {
            return Err("reference line must share the measurement panel".into());
        }
        s.wave(&l.wave)
    }
    pub(super) fn advanced_readout(&self, s: &State, m: &Measure) -> Option<Answer> {
        if !matches!(
            m.op.as_str(),
            "lowpass"
                | "highpass"
                | "bandpass"
                | "stopband"
                | "delay"
                | "diff"
                | "length"
                | "ydiff"
        ) {
            return None;
        }
        Some((|| {
            let w = s.wave(&self.line(&m.line)?.wave)?;
            let op = m.op.as_str();
            if w.x().is_empty() {
                return Err("empty measurement waveform".into());
            }
            if matches!(op, "lowpass" | "highpass" | "bandpass" | "stopband") {
                let o = options(m, &["-y", "-offset", "-ytype", "-yrange"])?;
                let offset = opt(&o, "-offset", 0.)?;
                let target = level(w, &o, "-y")? + offset;
                let (label, key) = match op {
                    "lowpass" => ("Lowpass", "flow"),
                    "highpass" => ("Highpass", "fhigh"),
                    "bandpass" => ("Bandpass", op),
                    _ => ("Stopband", op),
                };
                return Ok(if let Some(n) = band(w, op, target)? {
                    format!(
                        "{label}: {key}:{} Topline{}{}: {}",
                        eng(n),
                        if offset >= 0. { "+" } else { "" },
                        eng(offset),
                        eng(target)
                    )
                } else {
                    format!("{label}: ")
                });
            }
            if op == "delay" {
                let o = options(m, DELAY_OPTIONS)?;
                let r = self.ref_wave(s, m, &o)?;
                let at = opt(&o, "-x1", mid(w))?;
                let rows = delay(w, r, &o)?;
                let nearest = rows
                    .iter()
                    .min_by(|a, b| (a.0 - at).abs().total_cmp(&(b.0 - at).abs()));
                return Ok(nearest.map_or_else(
                    || "Delay: ".into(),
                    |p| format!("Delay: Delay:{}", eng(p.1)),
                ));
            }
            if op == "ydiff" {
                let o = options(m, &["-x", "-refline"])?;
                if !o.contains_key("-refline") && s.sweep_members(&w.file).len() < 2 {
                    return Err("vertical difference needs a reference or a swept waveform".into());
                }
                let r = self.ref_wave(s, m, &o)?;
                let at = opt(&o, "-x", mid(w))?;
                return Ok(format!(
                    "YDiff: X:{} D:{}",
                    eng(at),
                    eng(anchor(r, at)? - anchor(w, at)?)
                ));
            }
            let o = options(m, &["-x1", "-x2", "-refline"])?;
            let r = self.ref_wave(s, m, &o)?;
            let a = opt(&o, "-x1", mid(w))?;
            let b = opt(&o, "-x2", a)?;
            let (v1, v2) = (anchor(w, a)?, anchor(r, b)?);
            let (dx, dy) = (b - a, v2 - v1);
            let points = format!("P1:{},{} P2:{},{}", eng(a), ystr(v1), eng(b), ystr(v2));
            Ok(if op == "length" {
                format!("Length: {points} LEN:{}", eng(dx.hypot(dy)))
            } else {
                format!(
                    "Diff: {points} delta:{},{} S:{}",
                    eng(dx),
                    ystr(dy),
                    if dy == 0. {
                        "0.0".into()
                    } else if dx == 0. {
                        "inf".into()
                    } else {
                        eng(dy / dx)
                    }
                )
            })
        })())
    }
    pub(super) fn measure_plot(
        &mut self,
        s: &mut State,
        id: &str,
        parm: Option<&str>,
        opts: &[&str],
    ) -> Answer {
        let dest = match opts {
            [] | ["-wv", "new"] => None,
            ["-wv", "active"] => Some(self.active.clone()),
            ["-wv", id] => {
                self.view(id)?;
                Some((*id).into())
            }
            _ => return Err("expected -wv new|active|window".into()),
        };
        let m = self.measures.get(id).ok_or("unknown measurement")?;
        if parm.is_none() && matches!(m.op.as_str(), "freq" | "duty") {
            return self.cycle_plot(s, id, dest);
        }
        let w = s.wave(&self.line(&m.line)?.wave)?;
        let (label, unit, rows) = if let Some(parm) = parm {
            let o = options(m, &["-x", "-refline"])?;
            if !matches!(m.op.as_str(), "ydiff" | "data" | "max" | "mean") {
                return Err("this measurement cannot be plotted versus a sweep parameter".into());
            }
            let r = self.ref_wave(s, m, &o)?;
            let members = s.sweep_members(&w.file);
            let refs = s.sweep_members(&r.file);
            let current = State::sweep_params(s.file(&w.file)?);
            let mut out = vec![];
            if !current.iter().any(|(k, _)| k == parm) {
                return Err("unknown sweep parameter".into());
            }
            for id in members.iter() {
                let file = s.file(id)?;
                let conditions = State::sweep_params(file);
                if !current
                    .iter()
                    .filter(|(k, _)| k != parm)
                    .all(|p| conditions.contains(p))
                {
                    continue;
                }
                let v = conditions
                    .iter()
                    .find(|(k, _)| k == parm)
                    .ok_or("missing sweep coordinate")?
                    .1;
                let source = file
                    .waves
                    .iter()
                    .map(|k| &s.waves[k])
                    .find(|g| g.name == w.name)
                    .ok_or("missing sweep signal")?;
                let at = opt(&o, "-x", mid(source))?;
                let y = anchor(source, at)?;
                let val = if m.op == "max" {
                    source.metrics(None)?.max
                } else if m.op == "mean" {
                    let y = source.analog().ok_or("analog sweep expected")?;
                    y.iter().sum::<f64>() / y.len() as f64
                } else if m.op == "ydiff" {
                    let other = refs
                        .iter()
                        .map(|k| &s.files[*k])
                        .find(|f| State::sweep_params(f) == conditions)
                        .and_then(|f| {
                            f.waves
                                .iter()
                                .map(|k| &s.waves[k])
                                .find(|g| g.name == r.name)
                        })
                        .unwrap_or(r);
                    anchor(other, at)? - y
                } else {
                    y
                };
                out.push((v, val));
            }
            if out.len() < 2 {
                return Err("at least two sweep values are required".into());
            }
            out.sort_by(|a, b| a.0.total_cmp(&b.0));
            let component = match m.op.as_str() {
                "ydiff" => "YDiff",
                "max" => "Max",
                "mean" => "Mean",
                _ => "XY_Y",
            };
            let coordinate = o
                .get("-x")
                .map(|x| number(x).map(|v| format!(",x={}", eng(v))))
                .transpose()?
                .unwrap_or_default();
            let index = |g: &[&String]| s.order.iter().position(|id| id == g[0]).unwrap();
            (
                format!(
                    "DMvsPARM.{component}:{parm}({}|{},{}|{}{coordinate})",
                    index(&members),
                    w.name,
                    index(&refs),
                    r.name
                ),
                parm.to_owned(),
                out,
            )
        } else {
            if m.op != "delay" {
                return Err("this measurement cannot be plotted versus x".into());
            }
            let o = options(m, DELAY_OPTIONS)?;
            let r = self.ref_wave(s, m, &o)?;
            let rows = delay(w, r, &o)?;
            let unit = if crate::analysis::compatible_units(&w.unit, "s").is_some() {
                "s"
            } else {
                &w.unit
            };
            (format!("USER.DelayVST_{}", w.name), unit.into(), rows)
        };
        if rows.is_empty() {
            return Err("no matching measurement points".into());
        }
        let (x, y) = rows.into_iter().unzip();
        let id = s.publish(&label, unit, Samples::Analog(x, y), 0, None)?;
        let view = dest.unwrap_or_else(|| self.add_view());
        self.active = view.clone();
        let p = self.add_panel(&view, "linear", None)?;
        self.add_line(s, &p, &id)?;
        Ok(if parm.is_some() { id } else { String::new() })
    }
}
