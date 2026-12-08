//! Piecewise-linear stimulus editing. Only point-level changes are kept in the undo history.
use crate::io::{Dataset, Signal, Values};
use serde::{Deserialize, Serialize};

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct Stimulus {
    pub name: String,
    pub points: Vec<[f64; 2]>,
}
impl Stimulus {
    pub fn dataset(&self, unit: &str) -> Result<Dataset, String> {
        if self.name.trim().is_empty() || self.points.is_empty() {
            return Err("请输入波形名称并添加至少一个点".into());
        }
        if self.points.iter().flatten().any(|v| !v.is_finite())
            || self.points.windows(2).any(|p| p[0][0] > p[1][0])
        {
            return Err("PWL 需要按横坐标排序的有限采样值".into());
        }
        let (x, y): (Vec<_>, Vec<_>) = self.points.iter().map(|p| (p[0], p[1])).unzip();
        Ok(Dataset {
            name: format!("PWL · {}", self.name),
            unit: unit.into(),
            signals: vec![Signal {
                name: self.name.clone(),
                x: x.into(),
                y: Values::analog(y),
            }],
        })
    }
}
struct Change {
    before: Option<(usize, [f64; 2])>,
    after: Option<usize>,
}
pub struct Editor {
    pub stimulus: Stimulus,
    pub selected: Option<usize>,
    history: Vec<Change>,
}
impl Editor {
    pub fn new(signal: &Signal) -> Result<Self, String> {
        let Values::Analog(y) = &signal.y else {
            return Err("请选择一个模拟信号".into());
        };
        if signal.x.len() != y.len() || signal.x.iter().chain(y.iter()).any(|v| !v.is_finite()) {
            return Err("PWL 需要有限的数值".into());
        }
        let points = signal.x.iter().zip(y.iter()).map(|(&x, &y)| [x, y]).collect();
        Ok(Self {
            stimulus: Stimulus {
                name: format!("{}_pwl", signal.name),
                points,
            },
            selected: None,
            history: vec![],
        })
    }
    pub fn change(&mut self, replace: bool, point: Option<[f64; 2]>) -> Result<(), String> {
        if point.is_some_and(|p| p.iter().any(|v| !v.is_finite())) {
            return Err("横轴和幅值必须是有限数".into());
        }
        let points = &mut self.stimulus.points;
        let before = if replace {
            let i = self
                .selected
                .filter(|&i| i < points.len())
                .ok_or("请先选择要修改的点")?;
            Some((i, points.remove(i)))
        } else {
            None
        };
        let after = point.map(|p| {
            let i = points.partition_point(|q| q[0] <= p[0]);
            points.insert(i, p);
            i
        });
        self.selected = after;
        self.history.push(Change { before, after });
        Ok(())
    }
    pub fn undo(&mut self) {
        if let Some(change) = self.history.pop() {
            if let Some(i) = change.after {
                self.stimulus.points.remove(i);
            }
            self.selected = change.before.map(|(i, p)| {
                self.stimulus.points.insert(i, p);
                i
            });
        }
    }
    pub fn limits(&self) -> [[f64; 2]; 2] {
        let mut bounds = [[f64::INFINITY, f64::NEG_INFINITY]; 2];
        for p in &self.stimulus.points {
            for j in 0..2 {
                bounds[j][0] = bounds[j][0].min(p[j]);
                bounds[j][1] = bounds[j][1].max(p[j]);
            }
        }
        for b in &mut bounds {
            if !b[0].is_finite() {
                *b = [0., 1.];
            } else if b[0] == b[1] {
                let span = b[0].abs().max(1.) * 0.1;
                b[0] -= span;
                b[1] += span;
            }
        }
        bounds
    }
    /// Retain extrema within each display column, including very narrow pulses.
    pub fn preview(&self, width: usize) -> Vec<[f64; 2]> {
        let p = &self.stimulus.points;
        if width == 0 || p.len() <= width.saturating_mul(4) {
            return p.clone();
        }
        let (lo, hi) = (p[0][0], p.last().unwrap()[0]);
        let mut out = vec![];
        let mut i = 0;
        for c in 1..=width {
            let stop = if c == width {
                p.len()
            } else {
                i + p[i..].partition_point(|v| v[0] < lo + (hi - lo) * c as f64 / width as f64)
            };
            if stop == i {
                continue;
            }
            let (mut min, mut max) = (i, i);
            for j in i + 1..stop {
                if p[j][1] < p[min][1] {
                    min = j;
                }
                if p[j][1] > p[max][1] {
                    max = j;
                }
            }
            let mut ids = [i, min, max, stop - 1];
            ids.sort_unstable();
            let mut prev = None;
            for id in ids {
                if prev != Some(id) {
                    out.push(p[id]);
                    prev = Some(id);
                }
            }
            i = stop;
        }
        out
    }
}
#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn editing_and_undo_preserve_duplicate_time_order() {
        let mut e = Editor {
            stimulus: Stimulus {
                name: "v".into(),
                points: vec![[0., 0.], [1., 1.], [1., 2.]],
            },
            selected: Some(0),
            history: vec![],
        };
        e.change(true, Some([1., 3.])).unwrap();
        assert_eq!(e.selected, Some(2));
        e.change(false, Some([4., 1.])).unwrap();
        e.change(true, None).unwrap();
        e.undo();
        e.undo();
        e.undo();
        assert_eq!(e.stimulus.points, [[0., 0.], [1., 1.], [1., 2.]]);
    }
}
