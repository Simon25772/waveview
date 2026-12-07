//! Analyses shared by the desktop and X11 viewers. Each result can be saved and replayed.
use crate::{
    analysis,
    io::{Dataset, Signal, Values},
};
use rustfft::{num_complex::Complex, FftPlanner};
use serde::{Deserialize, Serialize};
use std::sync::Arc;

#[derive(Clone, Debug, Serialize, Deserialize)]
pub enum Transform {
    Equation(String),
    Pwl(crate::pwl::Stimulus),
    Fft,
    Histogram(usize),
    Eye(f64),
    Derivative,
    Integral,
}

fn series(name: String, x: Arc<[f64]>, y: Vec<f64>) -> Signal {
    Signal {
        name,
        x,
        y: Values::Analog(y),
    }
}

pub fn transform(data: &Dataset, signal: usize, op: Transform) -> Result<Dataset, String> {
    if let Transform::Pwl(stimulus) = &op {
        return stimulus.dataset(&data.unit);
    }
    if let Transform::Equation(expr) = &op {
        return crate::ace::calculate(data, expr);
    }
    let s = data.signals.get(signal).ok_or("请选择信号")?;
    let Values::Analog(y) = &s.y else {
        return Err("此分析需要模拟信号".into());
    };
    if y.is_empty() || s.x.len() != y.len() {
        return Err("信号数据不完整".into());
    }
    let name = &s.name;
    let x = &s.x;
    let (title, unit, signals) = match op {
        Transform::Equation(_) | Transform::Pwl(_) => unreachable!(),
        Transform::Histogram(bins) => {
            if !(1..=65536).contains(&bins) {
                return Err("分箱数须在 1 至 65536 之间".into());
            }
            let (lo, hi) = y
                .iter()
                .copied()
                .filter(|v| v.is_finite())
                .fold((f64::INFINITY, f64::NEG_INFINITY), |(lo, hi), v| {
                    (lo.min(v), hi.max(v))
                });
            if !lo.is_finite() {
                return Err("无有限数值".into());
            }
            let (axis, counts) = if lo == hi {
                (
                    vec![lo],
                    vec![y.iter().filter(|v| v.is_finite()).count() as f64],
                )
            } else {
                let width = (hi - lo) / bins as f64;
                let mut counts = vec![0.; bins];
                for v in y.iter().filter(|v| v.is_finite()) {
                    let index = (((v - lo) / width) as usize).min(bins - 1);
                    counts[index] += 1.;
                }
                (
                    (0..bins).map(|i| lo + (i as f64 + 0.5) * width).collect(),
                    counts,
                )
            };
            (
                "Histogram",
                "幅值".into(),
                vec![series(format!("Count({name})"), axis.into(), counts)],
            )
        }
        Transform::Fft => {
            if y.len() < 3 || !(x[y.len() - 1] > x[0]) || y.iter().any(|v| !v.is_finite()) {
                return Err("FFT 需要至少三个有限采样值和正的时间范围".into());
            }
            if !matches!(
                data.unit.as_str(),
                "s" | "ms" | "us" | "µs" | "μs" | "ns" | "ps" | "fs" | "as" | "ks" | "sec"
            ) {
                return Err("FFT 需要时间轴信号".into());
            }
            let n = y.len();
            let len = n.checked_next_power_of_two().ok_or("FFT 输入过长")?;
            let dt = (x[n - 1] - x[0]) / (n - 1) as f64;
            let mut spectrum = vec![Complex::new(0., 0.); len];
            let mut right = 0;
            let mut gain = 0.;
            for (i, value) in spectrum[..n].iter_mut().enumerate() {
                let t = (x[0] + i as f64 * dt).min(x[n - 1]);
                while right + 1 < n && x[right + 1] <= t {
                    right += 1;
                }
                let sample = if right + 1 < n {
                    y[right]
                        + (y[right + 1] - y[right]) * (t - x[right]) / (x[right + 1] - x[right])
                } else {
                    y[right]
                };
                let window = 0.5 - 0.5 * (std::f64::consts::TAU * i as f64 / n as f64).cos();
                value.re = sample * window;
                gain += window;
            }
            FftPlanner::new()
                .plan_fft_forward(len)
                .process(&mut spectrum);
            let hz = 1. / (dt * analysis::scale(&data.unit) * len as f64);
            let axis = (0..=len / 2).map(|i| i as f64 * hz).collect::<Vec<_>>();
            let mag = spectrum[..=len / 2]
                .iter()
                .enumerate()
                .map(|(i, z)| z.norm() / gain * if i == 0 || i == len / 2 { 1. } else { 2. })
                .collect();
            (
                "FFT",
                "Hz".into(),
                vec![series(format!("|FFT({name})|"), axis.into(), mag)],
            )
        }
        Transform::Derivative | Transform::Integral => {
            if y.len() < 2 {
                return Err("微积分需要至少两个采样点".into());
            }
            let k = analysis::scale(&data.unit);
            let integral = matches!(op, Transform::Integral);
            let label = if integral { "Integral" } else { "Derivative" };
            let mut values = Vec::with_capacity(y.len());
            if integral {
                let mut sum = 0.;
                values.push(sum);
                for i in 1..y.len() {
                    sum += (x[i] - x[i - 1]) * k * (y[i] + y[i - 1]) / 2.;
                    values.push(sum);
                }
            } else {
                for i in 0..y.len() {
                    let a = i.saturating_sub(1);
                    let b = (i + 1).min(y.len() - 1);
                    let dx = (x[b] - x[a]) * k;
                    values.push(if dx > 0. {
                        (y[b] - y[a]) / dx
                    } else {
                        f64::NAN
                    });
                }
            }
            (
                label,
                data.unit.clone(),
                vec![series(format!("{label}({name})"), x.clone(), values)],
            )
        }
        Transform::Eye(period) => {
            if !period.is_finite() || period <= 0. {
                return Err("单位间隔必须为有限正数".into());
            }
            let span = x[y.len() - 1] - x[0];
            let count = (span / period).floor() as usize;
            if count < 2 {
                return Err("眼图至少需要两个完整单位间隔".into());
            }
            let windows = count - 1;
            let step = windows.div_ceil(256);
            let config = analysis::eye::EyeSetup {
                ui: 2. * period,
                interval: Some(period),
                phase: x[0],
                start: x[0],
                stop: x[y.len() - 1],
                first: 0,
                count: Some(256),
                skip: step - 1,
            };
            let input = analysis::eye::EyeInput {
                x,
                y,
                time_scale: 1.,
                step: false,
            };
            let eye = analysis::eye::FoldedEye::build(&[input], config, &[])?;
            let signals = eye
                .paths
                .into_iter()
                .enumerate()
                .map(|(i, path)| {
                    let (axis, y): (Vec<_>, Vec<_>) = path.into_iter().map(|[x, y]| (x, y)).unzip();
                    series(format!("{name} · UI {}", i * step + 1), axis.into(), y)
                })
                .collect();
            ("Eye", data.unit.clone(), signals)
        }
    };
    Ok(Dataset {
        name: format!("{title} · {name}"),
        unit,
        signals,
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    fn data(y: Vec<f64>) -> Dataset {
        let x = (0..y.len()).map(|i| i as f64).collect::<Vec<_>>();
        Dataset {
            name: "test".into(),
            unit: "ms".into(),
            signals: vec![series("V".into(), x.into(), y)],
        }
    }
    fn values(s: &Signal) -> &[f64] {
        let Values::Analog(v) = &s.y else { panic!() };
        v
    }
    #[test]
    fn spectrum_has_correct_frequency_and_amplitude() {
        let d = data(
            (0..128)
                .map(|i| 2. * (std::f64::consts::TAU * 8. * i as f64 / 128.).sin())
                .collect(),
        );
        let result = transform(&d, 0, Transform::Fft).unwrap();
        assert_eq!(result.signals[0].x[8], 62.5);
        assert!((values(&result.signals[0])[8] - 2.).abs() < 1e-12);
    }
    #[test]
    fn derived_axes_and_counts() {
        let d = data((0..7).map(|i| i as f64).collect());
        let area = transform(&d, 0, Transform::Integral).unwrap();
        assert!((values(&area.signals[0])[6] - 0.018).abs() < 1e-12);
        assert_eq!(
            values(&transform(&d, 0, Transform::Derivative).unwrap().signals[0]),
            &[1000.; 7]
        );
        assert_eq!(
            values(&transform(&d, 0, Transform::Histogram(2)).unwrap().signals[0]),
            &[3., 4.]
        );
        let eye = transform(&d, 0, Transform::Eye(2.)).unwrap();
        assert_eq!(eye.signals.len(), 2);
        assert_eq!(&*eye.signals[1].x, &[0., 1., 2., 3., 4.]);
        assert_eq!(values(&eye.signals[1]), &[2., 3., 4., 5., 6.]);
    }
}
