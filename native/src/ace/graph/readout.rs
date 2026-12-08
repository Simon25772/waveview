use super::{general, number, Answer, Graph, Measure, State};
use crate::analysis::{self, eye::EyeInput};
pub(super) fn eng(v: f64) -> String {
    engineering(v, 3)
}
pub(in crate::ace) fn engineering(v: f64, precision: usize) -> String {
    let plain = general(v, precision);
    let value = plain.parse::<f64>().unwrap_or(v);
    if !value.is_finite() || value == 0. {
        return plain;
    }
    let exponent = (value.abs().log10() / 3.).floor() as i32;
    let suffix = match exponent {
        -5 => "f",
        -4 => "p",
        -3 => "n",
        -2 => "u",
        -1 => "m",
        0 => "",
        1 => "k",
        2 => "M",
        3 => "G",
        4 => "T",
        _ => return plain,
    };
    format!(
        "{}{suffix}",
        general(value / 10f64.powi(3 * exponent), precision)
    )
}
impl Graph {
    pub(super) fn readout(&self, s: &State, m: &Measure) -> Answer {
        if let Some(value) = self.rf_readout(s, m) {
            return value;
        }
        if let Some(value) = self.workflow_readout(s, m) {
            return value;
        }
        if let Some(value) = self.advanced_readout(s, m) {
            return value;
        }
        let w = s.wave(&self.line(&m.line)?.wave)?;
        let y = w.analog().ok_or("this measurement needs an analog line")?;
        let x = w.x();
        let stats = w.metrics(None)?;
        let values = || y.iter().copied().filter(|v| v.is_finite());
        let n = values().count();
        if n == 0 {
            return Err("no finite samples".into());
        }
        let mean = values().sum::<f64>() / n as f64;
        let sd = || {
            if n < 2 {
                return Err("standard deviation needs two samples".to_string());
            }
            Ok((values().map(|v| (v - mean).powi(2)).sum::<f64>() / (n - 1) as f64).sqrt())
        };
        let factor = w.factor();
        let mut anchor = (x[0] * 0.5 + x[x.len() - 1] * 0.5) * factor;
        let mut level = None;
        for pair in m.options.chunks(2) {
            match pair {
                [k, v]
                    if k == "-x"
                        && matches!(
                            m.op.as_str(),
                            "data" | "freq" | "width" | "slope" | "risefall" | "slewrate"
                        ) =>
                {
                    anchor = number(v)?
                }
                [k, v] if k == "-y" && matches!(m.op.as_str(), "freq" | "width") => {
                    level = Some(number(v)?)
                }
                _ => return Err("invalid graphical measurement option".into()),
            }
        }
        let t = (anchor / factor).clamp(x[0], x[x.len() - 1]);
        let e = eng;
        let low = stats.min;
        let high = stats.max;
        let value = match m.op.as_str() {
            "min" => ("Min", "Min", low),
            "max" => ("Max", "Max", high),
            "mean" => ("Mean", "Mean", mean),
            "average" => ("Average", "Average", stats.average),
            "stddev" => ("STD", "Stddev", sd()?),
            "rms" => ("RMS", "RMS", stats.rms),
            "peak2peak" => ("P2P", "P2P", high - low),
            "baseline" => ("Baseline", "Baseline", low),
            "topline" => ("Topline", "Topline", high),
            "amplitude" => {
                return Ok(format!(
                    "Amplitue: Topline:{} Baseline:{} Amplitude:{}",
                    e(high),
                    e(low),
                    e(high - low)
                ))
            }
            "yrange" => {
                return Ok(format!(
                    "YRange: {:<9}P-P:{} MIN:{} MAX:{} AVG:{} RMS:{}",
                    w.name,
                    e(high - low),
                    e(low),
                    e(high),
                    e(stats.average),
                    e(stats.rms)
                ))
            }
            "acrms" => {
                let mut sum = 0.;
                let mut duration = 0.;
                for (t, v) in x.windows(2).zip(y.windows(2)) {
                    if v.iter().all(|p| p.is_finite()) {
                        let dt = t[1] - t[0];
                        sum += dt
                            * ((v[0] - stats.average).powi(2) + (v[1] - stats.average).powi(2))
                            * 0.5;
                        duration += dt;
                    }
                }
                if duration == 0. {
                    return Err("AC RMS needs a nonzero duration".into());
                }
                ("ACRMS", "ACRMS", (sum / duration).sqrt())
            }
            "mean3stddev" => ("Mean+3STD", "Mean+3sd", mean + 3. * sd()?),
            "mean_3stddev" => ("Mean-3STD", "Mean-3sd", mean - 3. * sd()?),
            "xatmin" | "xatmax" => {
                let (label, which, target) = if m.op == "xatmin" {
                    ("XMin", "YMIN", low)
                } else {
                    ("XMax", "YMAX", high)
                };
                let i = y
                    .iter()
                    .position(|&v| v == target)
                    .ok_or("extremum missing")?;
                return Ok(format!(
                    "{label}: X:{} {which}:{}",
                    e(x[i] * factor),
                    e(target)
                ));
            }
            "data" => {
                return Ok(format!(
                    "XY: X:{} Y:{}",
                    e(t * factor),
                    e(analysis::interpolate(x, y, t).ok_or("invalid anchor")?)
                ))
            }
            "slope" => (
                "Slope",
                "Slope",
                analysis::slope(x, y, t).ok_or("invalid anchor")? / factor,
            ),
            "freq" | "width" | "risefall" | "slewrate" => {
                let input = EyeInput {
                    x,
                    y,
                    time_scale: factor,
                    step: false,
                };
                let cross =
                    |threshold, rise| input.crossings(threshold, rise, !rise).collect::<Vec<_>>();
                let mut points = vec![];
                let label = match m.op.as_str() {
                    "freq" => {
                        let r = cross(level.ok_or("frequency requires -y")?, true);
                        for times in r.windows(2) {
                            if times[1] > times[0] {
                                points.push((times[1], 1. / (times[1] - times[0])));
                            }
                        }
                        "Frequency"
                    }
                    "width" => {
                        let v = level.ok_or("width requires -y")?;
                        let up = cross(v, true);
                        let down = cross(v, false);
                        for (left, other) in [(&up, &down), (&down, &up)] {
                            for (i, &a) in left.iter().enumerate() {
                                if let Some(&b) = other
                                    .get(other.partition_point(|t| *t <= a))
                                    .filter(|&&b| b < *left.get(i + 1).unwrap_or(&f64::INFINITY))
                                {
                                    points.push((a, b - a));
                                }
                            }
                        }
                        "Width"
                    }
                    op => {
                        let a = low + (high - low) * 0.1;
                        let b = low + (high - low) * 0.9;
                        let end = cross(b, true);
                        let reset = cross(a, false);
                        for at in cross(a, true) {
                            if let Some(&stop) = end.get(end.partition_point(|t| *t < at)) {
                                if stop > at
                                    && reset
                                        .get(reset.partition_point(|t| *t < at))
                                        .is_none_or(|r| *r >= stop)
                                {
                                    points.push((
                                        at,
                                        if op == "slewrate" {
                                            (b - a) / (stop - at)
                                        } else {
                                            stop - at
                                        },
                                    ));
                                }
                            }
                        }
                        if op == "slewrate" {
                            "SlewRate"
                        } else {
                            "RiseTime"
                        }
                    }
                };
                let Some((_, val)) = points
                    .into_iter()
                    .min_by(|a, b| (a.0 - anchor).abs().total_cmp(&(b.0 - anchor).abs()))
                else {
                    return Ok(format!("{label}: "));
                };
                return Ok(if m.op == "freq" {
                    format!("Frequency: F:{} T:{}", e(val), e(1. / val))
                } else {
                    format!("{label}: {}", e(val))
                });
            }
            op => return Err(format!("unsupported graphical measurement {op}")),
        };
        Ok(format!("{}: {}:{}", value.0, value.1, e(value.2)))
    }
}
