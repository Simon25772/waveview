use crate::io::{Dataset, Values};
use serde::{Deserialize, Serialize};
use std::sync::Arc;

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
pub enum RfMode {
    Polar,
    Smith,
}
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
pub enum SmithInput {
    Reflection,
    Impedance,
    Admittance,
}
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct RfView {
    pub mode: RfMode,
    pub input: SmithInput,
    pub z0: f64,
    pub radius: Option<f64>,
    pub pairs: Vec<(String, String)>,
}
impl RfView {
    pub fn resolve(&self, data: &Dataset) -> Result<Vec<(usize, usize)>, String> {
        if !self.z0.is_finite()
            || self.z0 <= 0.
            || self.radius.is_some_and(|r| !r.is_finite() || r <= 0.)
            || self.pairs.is_empty()
        {
            return Err("复平面需要正值参考阻抗/半径及至少一条复数轨迹".into());
        }
        self.pairs
            .iter()
            .map(|(re, im)| {
                let find = |name: &String| {
                    data.signals
                        .iter()
                        .position(|s| &s.name == name)
                        .ok_or_else(|| format!("找不到复数分量 {name}"))
                };
                let (i, j) = (find(re)?, find(im)?);
                let (a, b) = (&data.signals[i], &data.signals[j]);
                if !matches!(a.y, Values::Analog(_))
                    || !matches!(b.y, Values::Analog(_))
                    || !(Arc::ptr_eq(&a.x, &b.x) || a.x == b.x)
                {
                    return Err(format!("{re} 和 {im} 需要相同的采样网格与模拟样本"));
                }
                Ok((i, j))
            })
            .collect()
    }
    pub fn project(&self, re: f64, im: f64) -> Option<(f64, f64)> {
        if !re.is_finite() || !im.is_finite() {
            return None;
        }
        if self.mode == RfMode::Polar || self.input == SmithInput::Reflection {
            return Some((re, im));
        }
        let (scale, sign) = if self.input == SmithInput::Impedance {
            (1. / self.z0, 1.)
        } else {
            (self.z0, -1.)
        };
        let (a, b) = (re * scale + 1., im * scale);
        let (x, y) = inverse(a, b)?;
        let out = ((1. - 2. * x) * sign, -2. * y * sign);
        (out.0.is_finite() && out.1.is_finite()).then_some(out)
    }
    pub fn impedance(&self, re: f64, im: f64) -> Option<(f64, f64)> {
        let (x, y) = inverse(1. - re, -im)?;
        let z = ((2. * x - 1.) * self.z0, 2. * y * self.z0);
        (z.0.is_finite() && z.1.is_finite()).then_some(z)
    }
}
fn inverse(a: f64, b: f64) -> Option<(f64, f64)> {
    let max = a.abs().max(b.abs());
    if max == 0. || !max.is_finite() {
        return None;
    }
    let (x, y) = (a / max, b / max);
    let d = x * x + y * y;
    Some((x / d / max, -y / d / max))
}

/// Normalized constant-resistance circles and constant-reactance arcs in the Γ plane.
pub fn smith_grid() -> Vec<Vec<(f64, f64)>> {
    let mut curves = vec![];
    for r in [0.2, 0.5, 1., 2., 5.] {
        let radius = 1. / (1. + r);
        curves.push(
            (0..=128)
                .map(|i| {
                    let a = i as f64 * std::f64::consts::TAU / 128.;
                    (r * radius + radius * a.cos(), radius * a.sin())
                })
                .collect(),
        );
    }
    for x in [-5., -2., -1., -0.5, -0.2, 0.2, 0.5, 1., 2., 5.] {
        let mut line: Vec<_> = (0..128)
            .map(|i| {
                let r = i as f64 / (128 - i) as f64;
                let d = (r + 1.) * (r + 1.) + x * x;
                ((r * r + x * x - 1.) / d, 2. * x / d)
            })
            .collect();
        line.push((1., 0.));
        curves.push(line);
    }
    curves
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn impedance_admittance_and_ambiguous_sources() {
        let mut v = RfView {
            mode: RfMode::Smith,
            input: SmithInput::Impedance,
            z0: 75.,
            radius: None,
            pairs: vec![],
        };
        assert_eq!(v.project(75., 0.), Some((0., 0.)));
        assert_eq!(v.project(-75., 0.), None);
        assert_eq!(v.impedance(1., 0.), None);
        v.input = SmithInput::Admittance;
        assert_eq!(v.project(1. / 75., 0.), Some((0., 0.)));
        assert_eq!(v.project(0., 0.), Some((1., 0.)));
        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("mixed.sx");
        std::fs::write(&path,"wdf 0 a.raw\nwdf 1 b.raw\npanel_begin smith\nline src=wdf fidx=0 name=s1\nline src=wdf fidx=1 name=s2\npanel_end\n").unwrap();
        assert!(crate::session::Session::read(&path)
            .unwrap_err()
            .contains("多个源文件"));
    }
}
