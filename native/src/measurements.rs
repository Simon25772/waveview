//! Interactive measurements on linear analog segments and held digital levels.
use crate::{
    analysis,
    io::{Signal, Values},
};

#[derive(Default, Clone, Copy, Debug)]
struct Mean {
    sum: f64,
    count: usize,
}
impl Mean {
    fn push(&mut self, x: f64) {
        self.sum += x;
        self.count += 1;
    }
    fn value(self) -> Option<f64> {
        (self.count != 0).then(|| self.sum / self.count as f64)
    }
}
#[derive(Debug)]
pub struct Report {
    pub range: [f64; 2],
    min: f64,
    max: f64,
    level: f64,
    duration: f64,
    area: f64,
    normalized_square: f64,
    scale: f64,
    rises: usize,
    falls: usize,
    first_rise: Option<f64>,
    first_fall: Option<f64>,
    period: Mean,
    rise: Mean,
    fall: Mean,
    high_width: Mean,
    low_width: Mean,
    high_duration: f64,
}
impl Report {
    pub fn rows(&self, unit: &str) -> Vec<(&'static str, Option<f64>, String)> {
        let mut rows = vec![
            ("有效区间长度", Some(self.duration), unit.to_owned()),
            ("最小值", Some(self.min), String::new()),
            ("最大值", Some(self.max), String::new()),
            ("峰峰值", Some(self.max - self.min), String::new()),
            (
                "加权平均",
                (self.duration > 0.).then(|| self.area / self.duration),
                String::new(),
            ),
            (
                "有效值 RMS",
                (self.duration > 0.)
                    .then(|| self.scale * (self.normalized_square / self.duration).sqrt()),
                String::new(),
            ),
            ("积分", Some(self.area), format!("幅值·{unit}")),
            ("判定阈值", Some(self.level), String::new()),
            ("上升穿越次数", Some(self.rises as f64), String::new()),
            ("下降穿越次数", Some(self.falls as f64), String::new()),
            ("首次上升穿越", self.first_rise, unit.into()),
            ("首次下降穿越", self.first_fall, unit.into()),
        ];
        let is_time = matches!(
            unit,
            "s" | "ks" | "ms" | "us" | "µs" | "μs" | "ns" | "ps" | "fs" | "as"
        );
        if is_time || unit == "ticks" {
            rows.extend([
                ("平均周期", self.period.value(), unit.into()),
                ("高脉宽", self.high_width.value(), unit.into()),
                ("低脉宽", self.low_width.value(), unit.into()),
                (
                    "占空比",
                    (self.duration > 0.).then(|| 100. * self.high_duration / self.duration),
                    "%".into(),
                ),
                ("上升时间 10–90%", self.rise.value(), unit.into()),
                ("下降时间 90–10%", self.fall.value(), unit.into()),
            ]);
            if is_time {
                rows.push((
                    "频率",
                    self.period
                        .value()
                        .filter(|p| *p > 0.)
                        .map(|p| 1. / (p * analysis::scale(unit))),
                    "Hz".into(),
                ));
            }
        }
        rows
    }
}

pub fn measure(
    signal: &Signal,
    bounds: [f64; 2],
    threshold: Option<f64>,
) -> Result<Report, String> {
    if bounds[0] > bounds[1]
        || !bounds.iter().all(|v| v.is_finite())
        || threshold.is_some_and(|v| !v.is_finite())
    {
        return Err("请输入有限的测量区间和阈值".into());
    }
    let xs = &signal.x;
    let first = *xs.first().ok_or("信号没有采样点")?;
    let digital = matches!(signal.y, Values::Logic(_));
    let lo = bounds[0].max(first);
    let hi = if digital {
        bounds[1]
    } else {
        bounds[1].min(*xs.last().unwrap())
    };
    if lo > hi {
        return Err("所选区间与信号没有交集".into());
    }
    let numeric = |i: usize| -> Result<f64, String> {
        match &signal.y {
            Values::Analog(values) => Ok(values[i]),
            Values::Logic(values) => match &values[i] {
                "0" => Ok(0.),
                "1" => Ok(1.),
                "x" | "z" => Ok(f64::NAN),
                _ => Err("请选择模拟或单比特信号".into()),
            },
        }
    };
    let sample = |x: f64| -> Result<f64, String> {
        match &signal.y {
            Values::Analog(v) => {
                analysis::interpolate(xs, v, x).ok_or_else(|| "无效的波形轴".into())
            }
            Values::Logic(_) => numeric(xs.partition_point(|t| *t <= x).saturating_sub(1)),
        }
    };
    let begin = xs.partition_point(|t| *t <= lo);
    let end = xs.partition_point(|t| *t <= hi);
    let left = sample(lo)?;
    let right = sample(hi)?;
    let (mut min, mut max) = (f64::INFINITY, f64::NEG_INFINITY);
    let mut extrema = |v: f64| {
        if v.is_finite() {
            min = min.min(v);
            max = max.max(v);
        }
    };
    extrema(left);
    for i in begin..end {
        extrema(numeric(i)?);
    }
    extrema(right);
    if !min.is_finite() {
        return Err("区间内没有已知数值".into());
    }
    let level = threshold.unwrap_or(if digital { 0.5 } else { min * 0.5 + max * 0.5 });
    let low = min * 0.9 + max * 0.1;
    let high = min * 0.1 + max * 0.9;
    let mut report = Report {
        range: [lo, hi],
        min,
        max,
        level,
        duration: 0.,
        area: 0.,
        normalized_square: 0.,
        scale: min.abs().max(max.abs()),
        rises: 0,
        falls: 0,
        first_rise: None,
        first_fall: None,
        period: Mean::default(),
        rise: Mean::default(),
        fall: Mean::default(),
        high_width: Mean::default(),
        low_width: Mean::default(),
        high_duration: 0.,
    };
    if report.scale == 0. {
        report.scale = 1.;
    }
    let (mut last_rise, mut last_fall, mut rise_start, mut fall_start) = (None, None, None, None);
    let mut prev = (lo, left);
    let mut segment = |next: (f64, f64)| {
        let (x, a) = std::mem::replace(&mut prev, next);
        let (end, b) = next;
        let dt = end - x;
        if a.is_finite() && (digital || b.is_finite()) {
            report.duration += dt;
            let ua = a / report.scale;
            let ub = if digital { ua } else { b / report.scale };
            report.area += dt * (if digital { a } else { a / 2. + b / 2. });
            report.normalized_square += dt * (ua * ua + ua * ub + ub * ub) / 3.;
            report.high_duration += if digital || (a >= level) == (b >= level) {
                if a >= level {
                    dt
                } else {
                    0.
                }
            } else {
                let ratio = (level - a) / (b - a);
                dt * (if a >= level { ratio } else { 1. - ratio })
            };
        }
        if !a.is_finite() || !b.is_finite() {
            last_rise = None;
            last_fall = None;
            rise_start = None;
            fall_start = None;
            return;
        }
        let crossing = |v: f64| {
            if digital {
                end
            } else {
                x + dt * ((v - a) / (b - a))
            }
        };
        if a < level && level <= b {
            let t = crossing(level);
            report.rises += 1;
            report.first_rise.get_or_insert(t);
            if let Some(before) = last_rise.replace(t) {
                report.period.push(t - before);
            }
            if let Some(before) = last_fall {
                report.low_width.push(t - before);
            }
        } else if b < level && level <= a {
            let t = crossing(level);
            report.falls += 1;
            report.first_fall.get_or_insert(t);
            if let Some(before) = last_rise {
                report.high_width.push(t - before);
            }
            last_fall = Some(t);
        }
        if low < high {
            if a < low && low <= b {
                rise_start = Some(crossing(low));
                fall_start = None;
            }
            if a < high && high <= b {
                if let Some(t) = rise_start.take() {
                    report.rise.push(crossing(high) - t);
                }
            }
            if b < high && high <= a {
                fall_start = Some(crossing(high));
                rise_start = None;
            }
            if b < low && low <= a {
                if let Some(t) = fall_start.take() {
                    report.fall.push(crossing(low) - t);
                }
            }
        }
    };
    for i in begin..end {
        segment((xs[i], numeric(i)?));
    }
    segment((hi, right));
    Ok(report)
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn triangle_and_gapped_logic() {
        let analog = Signal {
            name: "tri".into(),
            x: vec![0., 1., 2., 3., 4.].into(),
            y: Values::analog(vec![0., 1., 0., 1., 0.]),
        };
        let r = measure(&analog, [0., 4.], None).unwrap();
        assert_eq!(r.period.value(), Some(2.));
        assert_eq!(r.high_width.value(), Some(1.));
        assert_eq!(r.high_duration, 2.);
        assert!((r.rise.value().unwrap() - 0.8).abs() < 1e-12);
        assert!((r.fall.value().unwrap() - 0.8).abs() < 1e-12);
        assert!((r.rows("ns").last().unwrap().1.unwrap() - 5e8).abs() < 1e-6);
        let digital = Signal {
            name: "clk".into(),
            x: vec![0., 1., 2., 3., 4., 5.].into(),
            y: Values::Logic(
                ["0", "1", "x", "0", "1", "0"]
                    .map(str::to_owned)
                    .to_vec()
                    .into(),
            ),
        };
        let r = measure(&digital, [0.5, 7.], None).unwrap();
        assert_eq!(r.rises, 2);
        assert_eq!(r.falls, 1);
        assert_eq!(r.period.value(), None);
        assert_eq!(r.high_duration, 2.);
        assert_eq!(r.duration, 5.5);
    }
}
