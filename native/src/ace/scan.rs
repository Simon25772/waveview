//! ACE scans use the imported time column directly for ordinary sample iteration.
use super::{number, truth, Answer, Samples, State, Wave};
use crate::io::Values;
enum Events {
    All,
    Indices(Vec<usize>),
    Edges(Vec<f64>),
    Released,
}
pub(super) struct Scan {
    pub wave: String,
    kind: String,
    level: f64,
    events: Events,
    position: usize,
    started: bool,
    coordinate: Option<f64>,
}
impl Events {
    fn len(&self, w: &Wave) -> usize {
        match self {
            Self::All => w.x().len(),
            Self::Indices(i) => i.len(),
            Self::Edges(t) => t.len(),
            Self::Released => 0,
        }
    }
    fn time(&self, w: &Wave, i: usize) -> f64 {
        match self {
            Self::All => w.x()[i],
            Self::Indices(ids) => w.x()[ids[i]],
            Self::Edges(points) => points[i],
            Self::Released => 0.0,
        }
    }
    fn at_or_before(&self, w: &Wave, t: f64) -> usize {
        let mut lo = 0;
        let mut hi = self.len(w);
        while lo < hi {
            let m = lo + (hi - lo) / 2;
            if self.time(w, m) <= t {
                lo = m + 1;
            } else {
                hi = m;
            }
        }
        lo.saturating_sub(1)
    }
}
impl Wave {
    pub(super) fn numeric(&self, i: usize) -> Option<f64> {
        if let Some(y) = self.analog() {
            return Some(y[i]);
        }
        let v = match &self.samples {
            Samples::Loaded(signal) => match &signal.y {
                Values::Logic(l) => l.get(i)?,
                _ => return None,
            },
            Samples::Logic(_, ys) => &ys[i],
            _ => return None,
        };
        u64::from_str_radix(v, 2).ok().map(|v| v as f64)
    }
    fn changed(&self, i: usize) -> bool {
        match &self.samples {
            Samples::Analog(_, ys) => {
                ys[i] != ys[i - 1] || self.imag.as_ref().is_some_and(|v| v[i] != v[i - 1])
            }
            Samples::Logic(_, ys) => ys[i] != ys[i - 1],
            Samples::Loaded(signal) => match &signal.y {
                Values::Analog(ys) => ys[i] != ys[i - 1],
                Values::Logic(ys) => ys[i] != ys[i - 1],
            },
        }
    }
    fn events(&self, kind: &str, level: f64) -> Result<Events, String> {
        let n = self.x().len();
        match kind {
            "POINT" => Ok(Events::All),
            "CHANGE" => Ok(Events::Indices(
                (0..n).filter(|&i| i == 0 || self.changed(i)).collect(),
            )),
            "RISE" | "FALL" | "CROSS" => {
                let mut events = vec![];
                for i in 1..n {
                    let (Some(a), Some(b)) = (self.numeric(i - 1), self.numeric(i)) else {
                        continue;
                    };
                    if (kind != "FALL" && a < level && level <= b)
                        || (kind != "RISE" && b <= level && level < a)
                    {
                        let mut x = self.x()[i];
                        if self.width == 0 {
                            x = self.x()[i - 1] + (x - self.x()[i - 1]) * (level - a) / (b - a);
                        }
                        events.push(x);
                    }
                }
                Ok(Events::Edges(events))
            }
            _ => Err("expected POINT, CHANGE, RISE, FALL or CROSS".into()),
        }
    }
}
impl Scan {
    pub(super) fn reload(&mut self, wave: &Wave) {
        self.events = wave
            .events(&self.kind, self.level)
            .unwrap_or(Events::Released);
        self.position = 0;
        self.started = false;
        self.coordinate = None;
    }

    fn moveto(&mut self, w: &Wave, method: &str, count: isize) -> bool {
        let n = self.events.len(w);
        if n == 0 {
            return false;
        }
        let i = match method {
            "first" => Some(0),
            "last" => Some(n - 1),
            "next" => self.position.checked_add(1),
            "prev"
                if self
                    .coordinate
                    .is_some_and(|x| self.events.time(w, self.position) < x) =>
            {
                Some(self.position)
            }
            "prev" => self.position.checked_sub(1),
            "jump" if count > 0 => (if self.started {
                Some(self.position)
            } else {
                None
            })
            .map_or_else(
                || Some(count as usize - 1),
                |p| p.checked_add(count as usize),
            ),
            _ => None,
        };
        if let Some(i) = i {
            if i < n {
                self.position = i;
                self.coordinate = None;
                self.started = true;
                return true;
            }
            if method == "jump" {
                self.position = n - 1;
                self.coordinate = None;
                self.started = true;
            }
        }
        false
    }
    fn seek(&mut self, w: &Wave, x: f64) -> bool {
        let n = self.events.len(w);
        if n == 0 {
            return false;
        }
        self.position = self.events.at_or_before(w, x);
        self.started = true;
        self.coordinate = Some(x);
        x >= self.events.time(w, 0) && x <= self.events.time(w, n - 1)
    }
    fn read(&self, w: &Wave, xaxis: bool) -> Answer {
        if self.events.len(w) == 0 {
            return Ok("0".into());
        }
        let x = self
            .coordinate
            .unwrap_or_else(|| self.events.time(w, self.position));
        if xaxis {
            return Ok((x * w.factor()).to_string());
        }
        if self.coordinate.is_some() {
            return w.at(x);
        }
        match &self.events {
            Events::All => Ok(w.val(self.position)),
            Events::Indices(ids) => Ok(w.val(ids[self.position])),
            _ => Ok(self.level.to_string()),
        }
    }
}
impl State {
    pub(super) fn scan_command(&mut self, args: &[&str]) -> Answer {
        match args {
            ["sx_create_scan" | "sx_scan_data_points", w, kind, extra @ ..] => {
                let level = match extra {
                    [] => 0.0,
                    [n] => number(n)?,
                    _ => return Err("unexpected scan options".into()),
                };
                let kind = kind.to_ascii_uppercase();
                let wave = self.wave(w)?;
                let events = wave.events(&kind, level)?;
                let id = self.handle("scan");
                self.scans.insert(
                    id.clone(),
                    Scan {
                        wave: (*w).into(),
                        kind,
                        level,
                        events,
                        position: 0,
                        started: false,
                        coordinate: None,
                    },
                );
                Ok(id)
            }
            ["sx_set_threshold", id, raw] => {
                let s = self.scans.get_mut(*id).ok_or("unknown scan")?;
                let level = number(raw)?;
                s.events = self.waves[&s.wave].events(&s.kind, level)?;
                s.level = level;
                s.started = false;
                s.position = 0;
                s.coordinate = None;
                Ok(String::new())
            }
            ["sx_free_scan", id] => {
                self.scans.remove(*id);
                Ok(String::new())
            }
            ["sx_release", id] => {
                let s = self
                    .scans
                    .get_mut(*id)
                    .ok_or("release expects scan handle")?;
                s.events = Events::Released;
                s.coordinate = None;
                s.started = false;
                s.position = 0;
                Ok(String::new())
            }
            [op @ ("sx_scan_first" | "sx_scan_last" | "sx_scan_next" | "sx_scan_prev"), id] => {
                let s = self.scans.get_mut(*id).ok_or("unknown scan")?;
                Ok(truth(s.moveto(&self.waves[&s.wave], &op[8..], 1)))
            }
            ["sx_scan_jump", id, n] | ["sx_jump_to_x", id, "-edge", n] => {
                let s = self.scans.get_mut(*id).ok_or("unknown scan")?;
                Ok(truth(s.moveto(
                    &self.waves[&s.wave],
                    "jump",
                    n.parse().map_err(|_| "invalid jump")?,
                )))
            }
            ["sx_goto_x" | "sx_jump_to_x", id, raw] => {
                let s = self.scans.get_mut(*id).ok_or("unknown scan")?;
                let w = &self.waves[&s.wave];
                if matches!(*raw, "first" | "last" | "next" | "prev") {
                    return Ok(truth(s.moveto(w, raw, 1)));
                }
                Ok(truth(s.seek(w, number(raw)? / w.factor())))
            }
            [op @ ("sx_fetch_x" | "sx_x_value" | "sx_y_value" | "sx_fetch_real"
            | "sx_fetch_vector"), id] => {
                let s = self.scans.get(*id).ok_or("unknown scan")?;
                let w = &self.waves[&s.wave];
                if *op == "sx_fetch_vector" && w.width == 0 {
                    return Ok(String::new());
                }
                s.read(w, matches!(*op, "sx_fetch_x" | "sx_x_value"))
            }
            ["sx_fetch_imag", id] => {
                let scan = self.scans.get(*id).ok_or("unknown scan")?;
                let w = self.wave(&scan.wave)?;
                let Some(im) = &w.imag else {
                    return Ok("0".into());
                };
                if let Some(x) = scan.coordinate {
                    return Ok(crate::analysis::interpolate(w.x(), im, x)
                        .unwrap_or(0.0)
                        .to_string());
                }
                let idx = match &scan.events {
                    Events::All => Some(scan.position),
                    Events::Indices(ids) => ids.get(scan.position).copied(),
                    _ => None,
                };
                Ok(idx
                    .and_then(|p| im.get(p))
                    .copied()
                    .unwrap_or(0.0)
                    .to_string())
            }
            ["sx_get_x_from_y", id, y, dir] => {
                let w = self.wave(id)?;
                let edges = w.events("CROSS", number(y)?)?;
                let Events::Edges(times) = edges else {
                    unreachable!()
                };
                let x = match dir.to_ascii_uppercase().as_str() {
                    "LEFT" => times.first(),
                    "RIGHT" => times.last(),
                    _ => return Err("expected LEFT or RIGHT".into()),
                };
                Ok((x.copied().unwrap_or(0.0) * w.factor()).to_string())
            }
            _ => Err(format!(
                "invalid arguments to {}",
                args.first().unwrap_or(&"command")
            )),
        }
    }
}
