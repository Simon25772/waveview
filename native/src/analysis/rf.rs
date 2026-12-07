//! Power-wave network conversions with separate, positive real reference impedances at both ports.
pub mod circles;
use crate::io::{Signal, Values};
use rustfft::num_complex::Complex64 as C;
type Matrix = [[C; 2]; 2];
const ID: Matrix = [
    [C::new(1., 0.), C::new(0., 0.)],
    [C::new(0., 0.), C::new(1., 0.)],
];

pub struct NetworkInputs<'a> {
    pub source: char,
    pub refs: [f64; 2],
    pub columns: [&'a [f64]; 8],
    pub axis: &'a [f64],
}

#[cfg(test)]
pub fn channels(data: &crate::io::Dataset) -> Result<NetworkInputs<'_>, String> {
    channels_from_signals(&data.name, data.signals.iter())
}
pub fn channels_from_signals<'a>(
    title: &str,
    signals: impl IntoIterator<Item = &'a Signal>,
) -> Result<NetworkInputs<'a>, String> {
    let signals: Vec<_> = signals.into_iter().collect();
    for source in ['S', 'Y', 'Z', 'H', 'G'] {
        let mut list = Vec::new();
        for i in 1..=2 {
            for j in 1..=2 {
                for part in ["Re", "Im"] {
                    let name = format!("{source}({i},{j}) · {part}");
                    if let Some(s) = signals.iter().copied().find(|s| s.name == name) {
                        list.push(s);
                    }
                }
            }
        }
        if list.len() != 8 {
            continue;
        }
        let axis = &*list[0].x;
        if list.iter().any(|s| &*s.x != axis) {
            return Err("端口频率采样点不一致".into());
        }
        let mut columns: [&[f64]; 8] = [&[]; 8];
        for (dest, s) in columns.iter_mut().zip(list) {
            let Values::Analog(v) = &s.y else {
                return Err("射频参数需要复数的实部、虚部分量".into());
            };
            *dest = v;
        }
        let refs = references(title).unwrap_or([50., 50.]);
        return Ok(NetworkInputs {
            source,
            refs,
            columns,
            axis,
        });
    }
    Err("请选择包含完整双端口矩阵的数据集".into())
}
// Session pages disambiguate duplicate plot names by appending " (2)", " (3)", etc.
fn numbered_title(title: &str) -> (&str, &str) {
    if let Some((base, n)) = title.rsplit_once(" (") {
        if n.strip_suffix(')')
            .and_then(|digits| digits.parse::<usize>().ok())
            .is_some_and(|v| v >= 2)
        {
            return (base, &title[base.len()..]);
        }
    }
    (title, "")
}
pub fn unqualified_title(title: &str) -> Option<String> {
    port_references(title)?;
    let (base, n) = numbered_title(title);
    Some(format!("{}{}", base.rsplit_once('·')?.0.trim_end(), n))
}
pub fn port_references(title: &str) -> Option<Vec<f64>> {
    let (title, _) = numbered_title(title);
    let suffix = title.rsplit('·').next()?.trim().strip_suffix('Ω')?.trim();
    let mut values = Vec::new();
    for field in suffix.split('/') {
        let value = field.trim().parse::<f64>().ok()?;
        if values.len() == 32 || !value.is_finite() || value <= 0.0 {
            return None;
        }
        values.push(value);
    }
    Some(values)
}
pub fn references(title: &str) -> Option<[f64; 2]> {
    match port_references(title)?.as_slice() {
        &[z] => Some([z; 2]),
        &[a, b] => Some([a, b]),
        _ => None,
    }
}
pub fn first_margin(values: impl Iterator<Item = C>, op: &str, base: f64) -> Option<f64> {
    let mut previous: Option<(f64, f64)> = None;
    for z in values {
        let m = z.norm();
        if !m.is_finite() || m == 0.0 {
            previous = None;
            continue;
        }
        let mut phase = z.arg().to_degrees();
        if let Some((old, old_phase)) = previous {
            let d = phase - old_phase;
            phase = old_phase + d - (d / 360.0).round_ties_even() * 360.0;
            let (a, b, level) = if op == "phase_m" {
                (old, m, 1.0)
            } else {
                (old_phase, phase, base)
            };
            if a < level && level <= b || a > level && level >= b {
                let f = (level - a) / (b - a);
                return Some(if op == "phase_m" {
                    old_phase + f * (phase - old_phase) - base
                } else {
                    -20.0 * (old + f * (m - old)).log10()
                });
            }
        }
        previous = Some((m, phase));
    }
    None
}
fn divide(output: Matrix, input: Matrix) -> Result<Matrix, String> {
    let [[a, b], [c, d]] = input;
    let det = a * d - b * c;
    if det == C::new(0., 0.) {
        return Err("网络矩阵在该频点奇异".into());
    }
    Ok(output.map(|[u, v]| [(u * d - v * c) / det, (v * a - u * b) / det]))
}
fn convert(m: Matrix, source: char, target: char, refs: [f64; 2]) -> Result<Matrix, String> {
    if source == target {
        return Ok(m);
    }
    let voltage;
    let current;
    let roots = refs.map(f64::sqrt);
    match source {
        'S' => {
            voltage =
                std::array::from_fn(|i| std::array::from_fn(|j| (ID[i][j] + m[i][j]) * roots[i]));
            current =
                std::array::from_fn(|i| std::array::from_fn(|j| (ID[i][j] - m[i][j]) / roots[i]));
        }
        'Z' => {
            voltage = m;
            current = ID;
        }
        'Y' => {
            voltage = ID;
            current = m;
        }
        'H' => {
            voltage = [m[0], ID[1]];
            current = [ID[0], m[1]];
        }
        'G' => {
            voltage = [ID[0], m[1]];
            current = [m[0], ID[1]];
        }
        _ => return Err("未知的端口矩阵".into()),
    }
    match target {
        'Z' => divide(voltage, current),
        'Y' => divide(current, voltage),
        'H' => divide([voltage[0], current[1]], [current[0], voltage[1]]),
        'G' => divide([current[0], voltage[1]], [voltage[0], current[1]]),
        'S' => {
            let drive = std::array::from_fn(|i| {
                std::array::from_fn(|j| voltage[i][j] / roots[i] + current[i][j] * roots[i])
            });
            let out = std::array::from_fn(|i| {
                std::array::from_fn(|j| voltage[i][j] / roots[i] - current[i][j] * roots[i])
            });
            divide(out, drive)
        }
        _ => Err("未知的目标端口矩阵".into()),
    }
}
fn index(v: f64) -> Result<usize, String> {
    match v {
        1. => Ok(0),
        2. => Ok(1),
        _ => Err("端口必须为 1 或 2".into()),
    }
}

pub fn evaluate(
    source: char,
    mut refs: [f64; 2],
    cols: [&[f64]; 8],
    op: &str,
    args: &[f64],
) -> Result<(Vec<f64>, Vec<f64>), String> {
    let matrix_op = matches!(op, "sp" | "yp" | "hp" | "zp" | "gp_matrix");
    let diagonal = matches!(op, "zm" | "vswr");
    let mut row = 0;
    let mut col = 0;
    let target = if matrix_op || diagonal {
        row = index(*args.first().ok_or("缺少端口参数")?)?;
        col = if diagonal {
            row
        } else {
            index(*args.get(1).ok_or("缺少第二个端口参数")?)?
        };
        let needed = if diagonal { 1 } else { 2 };
        if matches!(op, "yp" | "hp" | "zp") && args.len() == 3 {
            refs = [args[2]; 2];
        } else if args.len() != needed {
            return Err("端口参数个数有误".into());
        }
        if op == "vswr" {
            'S'
        } else {
            op.as_bytes()[0].to_ascii_uppercase() as char
        }
    } else {
        let needed = match op {
            "ga" | "gt" => 1,
            "gp" => 2,
            "kf" | "b1f" | "gmsg" | "gmax" | "gumx" | "mu1" | "mu2" => 0,
            _ => return Err(format!("未知的射频计算 {op}")),
        };
        if args.len() != needed || args.iter().any(|v| !v.is_finite() || *v <= 0.) {
            return Err("阻抗参数个数或数值无效".into());
        }
        'S'
    };
    if refs.iter().any(|v| !v.is_finite() || *v <= 0.)
        || cols.iter().any(|v| v.len() != cols[0].len())
    {
        return Err("阻抗或端口采样无效".into());
    }
    let mut real = Vec::with_capacity(cols[0].len());
    let mut imag = Vec::with_capacity(cols[0].len());
    for k in 0..cols[0].len() {
        let m = std::array::from_fn(|i| {
            std::array::from_fn(|j| {
                let n = (i * 2 + j) * 2;
                C::new(cols[n][k], cols[n + 1][k])
            })
        });
        let result = if m
            .iter()
            .flatten()
            .any(|v: &C| !v.re.is_finite() || !v.im.is_finite())
        {
            C::new(f64::NAN, f64::NAN)
        } else {
            let matrix =
                convert(m, source, target, refs).map_err(|e| format!("频率样点 {k}：{e}"))?;
            if matrix_op || diagonal {
                let z = matrix[row][col];
                if op == "vswr" {
                    let r = z.norm();
                    C::new((1. + r) / (1. - r), 0.)
                } else {
                    z
                }
            } else {
                let [[a, b], [c, d]] = matrix;
                let delta = a * d - b * c;
                let product = b * c;
                let k = if product.norm() == 0. {
                    f64::INFINITY
                } else {
                    (1. - a.norm_sqr() - d.norm_sqr() + delta.norm_sqr()) / (2. * product.norm())
                };
                let ratio = c.norm() / b.norm();
                match op {
                    "kf" => C::from(k),
                    "b1f" => C::from(1. + a.norm_sqr() - d.norm_sqr() - delta.norm_sqr()),
                    "gmsg" => C::from(ratio),
                    "gmax" => C::from(if k > 1. && k.is_finite() {
                        ratio / (k + (k - 1.).sqrt() * (k + 1.).sqrt())
                    } else {
                        ratio
                    }),
                    "gumx" => C::from(c.norm_sqr() / ((1. - a.norm_sqr()) * (1. - d.norm_sqr()))),
                    "gt" => C::from(c.norm_sqr()),
                    "ga" => C::from(c.norm_sqr() / (1. - d.norm_sqr())),
                    "gp" => C::from(c.norm_sqr() / (1. - a.norm_sqr())),
                    // The ACE equations return complex Mu values.
                    "mu1" | "mu2" => {
                        C::from(1. - if op == "mu1" { a } else { d }.norm_sqr())
                            / (C::from((d - delta * a).norm()) + product)
                    }
                    _ => unreachable!(),
                }
            }
        };
        real.push(result.re);
        imag.push(result.im);
    }
    Ok((real, imag))
}
#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn network_representations_round_trip() {
        let s = [
            [C::new(0.1, 0.2), C::new(0.07, -0.13)],
            [C::new(1.3, -0.21), C::new(0.16, -0.05)],
        ];
        for rep in ['Z', 'Y', 'H', 'G'] {
            let converted = convert(s, 'S', rep, [25., 100.]).unwrap();
            let original = convert(converted, rep, 'S', [25., 100.]).unwrap();
            for (a, b) in s.iter().flatten().zip(original.iter().flatten()) {
                assert!((a - b).norm() < 1e-12);
            }
        }
    }
    #[test]
    fn rf_reference_75_ohms() {
        let path =
            std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join("../tests/reference/rf.s2p");
        let d = crate::io::load(&path).unwrap();
        let net = channels(&d[0]).unwrap();
        assert_eq!(net.refs, [75.; 2]);
        let (re, _) = evaluate(net.source, net.refs, net.columns, "zp", &[1., 1.]).unwrap();
        assert_eq!(re.len(), net.axis.len());
        assert!((re[0] - 125.90446613782).abs() < 1e-10);
    }
}
