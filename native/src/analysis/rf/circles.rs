//! Two-port stability, gain, VSWR and noise circles in the reflection plane.
use super::{convert, NetworkInputs, C};
use crate::analysis::interpolate;
use crate::io::{Signal, Values};

// The sampled angles are part of the serialized ACE waveform convention.
const ACE_PI: f64 = 3.1415926;

pub struct Curve {
    pub x: Vec<f64>,
    pub re: Vec<f64>,
    pub im: Vec<f64>,
    pub unit: &'static str,
}
impl Curve {
    fn from_points(x: Vec<f64>, values: impl Iterator<Item = C>, unit: &'static str) -> Self {
        let (re, im) = values.map(|p| (p.re, p.im)).unzip();
        Self { x, re, im, unit }
    }
}
struct Circle {
    center: C,
    radius: f64,
}
impl Circle {
    fn sampled(&self, frequency: Option<f64>) -> Curve {
        let count = if self.radius == 0.0 && frequency.is_some() {
            1
        } else {
            361
        };
        let angles = (0..count).map(|i| i as f64 * (ACE_PI / 180.0));
        let axis = angles.clone().map(|a| frequency.unwrap_or(a)).collect();
        let points = angles.map(|a| {
            let (s, c) = a.sin_cos();
            self.center
                + self.radius
                    * if frequency.is_some() {
                        C::new(s, -c)
                    } else {
                        C::new(c, s)
                    }
        });
        Curve::from_points(axis, points, if frequency.is_some() { "Hz" } else { "rad" })
    }
}
fn radius(squared: f64) -> Result<f64, String> {
    if !squared.is_finite() || squared < -1e-12 {
        return Err("该目标和频率没有实数半径的圆".into());
    }
    Ok(squared.max(0.0).sqrt())
}
pub fn is_direct(op: &str) -> bool {
    matches!(
        op,
        "stabc_in" | "stabc_out" | "apgc" | "opgc" | "vswrc_in" | "vswrc_out"
    )
}
pub fn is_family(op: &str) -> bool {
    matches!(
        op,
        "nc_gain" | "nc_freq" | "gac_gain" | "gac_freq" | "gpc_gain" | "gpc_freq" | "ssb" | "lsb"
    )
}
pub fn is_noise(op: &str) -> bool {
    matches!(op, "nf" | "nfmin" | "rn" | "Rn" | "noisec" | "gmin")
}
fn geometry(op: &str, ports: [C; 4], value: Option<f64>) -> Result<Circle, String> {
    if !ports.iter().all(|z| z.is_finite()) {
        return Err("指定频率处的端口参数未知".into());
    }
    let [mut a, b, c, mut d] = ports;
    if matches!(op, "stabc_out" | "vswrc_out" | "opgc") {
        std::mem::swap(&mut a, &mut d);
    }
    let delta = a * d - b * c;
    let factor = (a - delta * d.conj()).conj();
    let power = a.norm_sqr() - delta.norm_sqr();
    let boundary = || String::from("该频点的圆退化为直线");
    if matches!(op, "stabc_in" | "stabc_out") {
        if value.is_some() {
            return Err("稳定圆不取目标值".into());
        }
        if power == 0.0 {
            return Err(boundary());
        }
        return Ok(Circle {
            center: factor / power,
            radius: (b * c / power).norm(),
        });
    }
    let v = value
        .filter(|v| v.is_finite())
        .ok_or("需要有限的圆图目标值")?;
    if matches!(op, "vswrc_in" | "vswrc_out") {
        if v < 1.0 {
            return Err("VSWR 须大于等于 1".into());
        }
        let rho = (v - 1.0) / (v + 1.0);
        let den = 1.0 - rho * rho * a.norm_sqr();
        if den == 0.0 {
            return Err(boundary());
        }
        return Ok(Circle {
            center: a.conj() * ((1.0 - rho * rho) / den),
            radius: (rho * (1.0 - a.norm_sqr()) / den).abs(),
        });
    }
    if !matches!(op, "apgc" | "opgc") {
        return Err(format!("未知圆图 {op}"));
    }
    if c.norm_sqr() == 0.0 {
        return Err("正向传输为零，增益圆无定义".into());
    }
    let ratio = 10f64.powf(v / 10.0) / c.norm_sqr();
    let den = 1.0 + ratio * power;
    if den == 0.0 {
        return Err(boundary());
    }
    let center = factor * (ratio / den);
    Ok(Circle {
        center,
        radius: radius(center.norm_sqr() + (1.0 - ratio * (1.0 - d.norm_sqr())) / den)?,
    })
}
pub fn direct(op: &str, ports: [C; 4], target: Option<f64>, freq: f64) -> Result<Curve, String> {
    if !freq.is_finite() {
        return Err("需要有限的频率".into());
    }
    Ok(geometry(op, ports, target)?.sampled(Some(freq)))
}

pub struct NoiseInputs<'a> {
    axis: &'a [f64],
    columns: [&'a [f64]; 4],
    reference: f64,
}
struct NoisePoint {
    min: f64,
    gamma: C,
    resistance: f64,
}
impl<'a> NoiseInputs<'a> {
    pub fn from_signals(
        signals: impl IntoIterator<Item = &'a Signal>,
        reference: f64,
    ) -> Result<Self, String> {
        if !reference.is_finite() || reference <= 0.0 {
            return Err("参考阻抗须为有限正数".into());
        }
        let mut fields = [None; 4];
        let names = ["Fmin · dB", "Γopt · 幅值", "Γopt · 相位 °", "Rn · Ω"];
        for s in signals {
            if let Some(i) = names.iter().position(|&n| n == s.name) {
                fields[i] = Some(s);
            }
        }
        let [Some(a), Some(b), Some(c), Some(d)] = fields else {
            return Err("需要完整的 Touchstone 噪声参数".into());
        };
        let axis = &*a.x;
        let mut columns = [&[][..]; 4];
        for (col, s) in columns.iter_mut().zip([a, b, c, d]) {
            let Values::Analog(v) = &s.y else {
                return Err("需要模拟噪声参数".into());
            };
            if axis.is_empty() || axis != &*s.x || axis.len() != v.len() {
                return Err("噪声参数频率不一致".into());
            }
            *col = v;
        }
        Ok(Self {
            axis,
            columns,
            reference,
        })
    }
    fn point([db, m, deg, r]: [f64; 4]) -> NoisePoint {
        NoisePoint {
            min: 10f64.powf(db / 10.0),
            gamma: C::from_polar(m, deg.to_radians()),
            resistance: r,
        }
    }
    fn at(&self, f: f64) -> Result<NoisePoint, String> {
        if !f.is_finite() || f < self.axis[0] || f > self.axis[self.axis.len() - 1] {
            return Err("频率超出噪声参数范围".into());
        }
        Ok(Self::point(
            self.columns.map(|c| interpolate(self.axis, c, f).unwrap()),
        ))
    }
    fn circle(&self, point: NoisePoint, db: f64) -> Result<Circle, String> {
        let target = 10f64.powf(db / 10.0);
        if !target.is_finite() || target < point.min * (1.0 - 1e-13) {
            return Err("目标噪声系数低于最小值或超出范围".into());
        }
        if point.resistance <= 0.0 {
            return Err("噪声电阻须为正".into());
        }
        let n = (target - point.min).max(0.0) * self.reference * (1.0 + point.gamma).norm_sqr()
            / (4.0 * point.resistance);
        Ok(Circle {
            center: point.gamma / (1.0 + n),
            radius: radius(n * (n + 1.0 - point.gamma.norm_sqr()))? / (1.0 + n),
        })
    }
}
pub fn noise(data: &NoiseInputs, op: &str, args: &[f64]) -> Result<Curve, String> {
    if op == "noisec" {
        let &[db, f] = args else {
            return Err("noisec 需要目标 dB 和 Hz".into());
        };
        return Ok(data.circle(data.at(f)?, db)?.sampled(Some(f)));
    }
    if !is_noise(op) || !args.is_empty() {
        return Err(format!("无效的噪声函数参数 {op}"));
    }
    let values = (0..data.axis.len()).map(|i| {
        let p = NoiseInputs::point(data.columns.map(|c| c[i]));
        match op {
            "Rn" | "rn" => p.resistance.into(),
            "nfmin" => p.min.into(),
            "gmin" => {
                // ACE projects the optimum normalized impedance magnitude onto both axes.
                let mag = (1.0 + p.gamma).norm();
                let z = C::new(mag, mag);
                let d = (1.0 - p.gamma).norm();
                (z - d) / (z + d)
            }
            _ => (p.min
                + 4.0 * p.resistance / data.reference * p.gamma.norm_sqr()
                    / (1.0 + p.gamma).norm_sqr())
            .into(),
        }
    });
    Ok(Curve::from_points(data.axis.to_vec(), values, "Hz"))
}
fn ports_at(net: &NetworkInputs, f: f64) -> Result<[C; 4], String> {
    let axis = net.axis;
    if !f.is_finite() || axis.is_empty() || net.columns.iter().any(|col| col.len() != axis.len()) {
        return Err("无效的网络频率轴".into());
    }
    // Convert at each neighboring sample before interpolating S-parameters.
    let i = axis.partition_point(|x| *x <= f).saturating_sub(1);
    let j = (i + 1).min(axis.len() - 1);
    let matrix = |n| {
        convert(
            std::array::from_fn(|r| {
                std::array::from_fn(|c| {
                    let k = 2 * (2 * r + c);
                    C::new(net.columns[k][n], net.columns[k + 1][n])
                })
            }),
            net.source,
            'S',
            net.refs,
        )
    };
    let a = matrix(i)?;
    let b = matrix(j)?;
    let t = if axis[j] > axis[i] {
        ((f - axis[i]) / (axis[j] - axis[i])).clamp(0.0, 1.0)
    } else {
        0.0
    };
    Ok(std::array::from_fn(|k| {
        a[k / 2][k % 2] + (b[k / 2][k % 2] - a[k / 2][k % 2]) * t
    }))
}
pub fn family(
    net: Option<&NetworkInputs>,
    data: Option<&NoiseInputs>,
    op: &str,
    args: &[f64],
) -> Result<Vec<Curve>, String> {
    if !is_family(op) {
        return Err(format!("未知圆族 {op}"));
    }
    let stability = matches!(op, "ssb" | "lsb");
    let (fixed, start, stop, step) = match args {
        &[start, stop, step] if stability => (0.0, start, stop, step),
        &[fixed, start, stop, step] if !stability => (fixed, start, stop, step),
        _ => return Err("需要固定频率或目标，以及扫描起点、终点、步长".into()),
    };
    if !args.iter().all(|v| v.is_finite()) || step <= 0.0 || stop < start {
        return Err("扫描范围无效".into());
    }
    let n = (stop - start) / step;
    if n > 2000.0 || !n.is_finite() {
        return Err("最多支持 2001 个圆".into());
    }
    let last = (n + 4.0 * (n.next_up() - n)).floor() as usize;
    let vary_gain = op.ends_with("_gain");
    let mut curves = Vec::with_capacity(last + 1);
    for i in 0..=last {
        let v = start + i as f64 * step;
        let (f, target) = if vary_gain { (fixed, v) } else { (v, fixed) };
        let circle = if op.starts_with("nc_") {
            let d = data.ok_or("需要 Touchstone 噪声参数")?;
            let mut p = d.at(f)?;
            if !vary_gain {
                p.gamma = d.at(d.axis[0])?.gamma;
            }
            d.circle(p, target)?
        } else {
            let kind = match op {
                "ssb" => "stabc_in",
                "lsb" => "stabc_out",
                v if v.starts_with("gac_") => "apgc",
                _ => "opgc",
            };
            geometry(
                kind,
                ports_at(net.ok_or("需要双端口网络数据")?, f)?,
                (!stability).then_some(target),
            )?
        };
        curves.push(circle.sampled(None));
    }
    Ok(curves)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::io;
    use std::path::Path;

    #[test]
    fn network_sweeps_use_the_corresponding_single_frequency_circles() {
        let fixture = Path::new(env!("CARGO_MANIFEST_DIR")).join("../tests/reference/rf.s2p");
        let data = io::load(&fixture).unwrap();
        let net = super::super::channels(&data[0]).unwrap();
        for (family_name, hand, variable_target) in [
            ("ssb", "stabc_in", false),
            ("lsb", "stabc_out", false),
            ("gac_freq", "apgc", false),
            ("gpc_freq", "opgc", false),
            ("gac_gain", "apgc", true),
            ("gpc_gain", "opgc", true),
        ] {
            let stability = matches!(family_name, "ssb" | "lsb");
            let args = if stability {
                vec![1e9, 2e9, 5e8]
            } else if variable_target {
                vec![1.5e9, -2., 0., 1.]
            } else {
                vec![0., 1e9, 2e9, 5e8]
            };
            let curves = family(Some(&net), None, family_name, &args).unwrap();
            assert_eq!(curves.len(), 3);
            for (i, m) in curves.iter().enumerate() {
                let f = if variable_target {
                    1.5e9
                } else {
                    1e9 + i as f64 * 5e8
                };
                let target = (!stability).then_some(if variable_target {
                    -2.0 + i as f64
                } else {
                    0.0
                });
                let single = direct(hand, ports_at(&net, f).unwrap(), target, f).unwrap();
                assert_eq!(m.unit, "rad");
                assert_eq!(m.x.len(), 361);
                let r = m.im[0] - single.im[0];
                assert!((m.re[0] - single.re[0] - r).abs() < 2e-12);
                // The tabulated 90-degree angle is rounded by the ACE convention.
                assert!((m.im[0] - single.im[90] - r * (ACE_PI / 2.0).cos()).abs() < 2e-12);
            }
        }
        assert!(family(Some(&net), None, "ssb", &[0., 2., 0.]).is_err());
        assert!(direct("stabc_in", [C::default(); 4], None, 1e9).is_err());
    }

    #[test]
    fn noise_figure_limits_and_reference_impedance() {
        let fixture = Path::new(env!("CARGO_MANIFEST_DIR")).join("../tests/reference/noise.s2p");
        let data = io::load(&fixture).unwrap();
        let refs = super::super::references(&data[1].name).unwrap();
        let input = NoiseInputs::from_signals(&data[1].signals, refs[0]).unwrap();
        assert_eq!(refs, [75., 75.]);
        let point = noise(&input, "noisec", &[1.2, 1e9]).unwrap();
        assert_eq!(point.x, vec![1e9]);
        assert!((point.re[0] - 0.25980762113533).abs() < 1e-13);
        assert!(noise(&input, "noisec", &[1.0, 1e9]).is_err());
        assert!(noise(&input, "noisec", &[3., 0.]).is_err());
        assert!(family(None, Some(&input), "nc_freq", &[3., 1e9, 3e9, 1.]).is_err());
    }
}
