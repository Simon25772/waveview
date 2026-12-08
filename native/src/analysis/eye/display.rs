use super::{boundaries, coordinates, FoldedEye};
type P = [f64; 2];
fn cross(a: P, b: P, c: P) -> f64 {
    (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])
}
pub(crate) fn collides(e: &FoldedEye, center: P, w: f64, h: f64, shoulder: f64) -> bool {
    // Normalize to the mask so comparisons do not mix seconds with volts.
    let s = shoulder / w;
    let q = [
        [-0.5, 0.],
        [-0.5 + s, -0.5],
        [0.5 - s, -0.5],
        [0.5, 0.],
        [0.5 - s, 0.5],
        [-0.5 + s, 0.5],
        [-0.5, 0.],
    ];
    for path in &e.paths {
        for pair in path.windows(2) {
            let mut enter: f64 = 0.;
            let mut leave: f64 = 1.;
            let norm = |v: P| [(v[0] - center[0]) / w, (v[1] - center[1]) / h];
            let (a, b) = (norm(pair[0]), norm(pair[1]));
            if [a, b].into_iter().flatten().any(|v| !v.is_finite()) {
                continue;
            }
            for edge in q.windows(2) {
                let (u, v) = (cross(edge[0], edge[1], a), cross(edge[0], edge[1], b));
                if u < 0. && v < 0. {
                    enter = 2.;
                    break;
                }
                if u < 0. {
                    enter = enter.max(u / (u - v));
                } else if v < 0. {
                    leave = leave.min(u / (u - v));
                }
            }
            if enter <= leave {
                return true;
            }
        }
    }
    false
}
#[derive(Clone)]
pub(crate) struct Mask {
    pub width: f64,
    pub height: f64,
    pub shoulder: f64,
    pub absolute: bool,
    pub centered: bool,
    pub shown: bool,
    pub hidden: bool,
    pub on_top: bool,
    pub color: &'static str,
    pub points: Vec<[f64; 2]>,
    pub passed: bool,
}
impl Default for Mask {
    fn default() -> Self {
        Self {
            width: 0.3,
            height: 0.2,
            shoulder: 0.1,
            absolute: false,
            centered: false,
            shown: true,
            hidden: false,
            on_top: false,
            color: "#ffe96e",
            points: vec![],
            passed: false,
        }
    }
}
impl Mask {
    pub fn update(&mut self, e: &FoldedEye) -> Result<(), String> {
        let (lo, hi) = e
            .paths
            .iter()
            .flatten()
            .map(|p| p[1])
            .filter(|y| y.is_finite())
            .fold((f64::INFINITY, f64::NEG_INFINITY), |(a, b), v| {
                (a.min(v), b.max(v))
            });
        let (xscale, yscale) = if self.absolute {
            (1., 1.)
        } else {
            (e.config.ui, hi - lo)
        };
        let (w, h, shoulder) = (
            self.width * xscale,
            self.height * yscale,
            self.shoulder * xscale,
        );
        if hi <= lo
            || !shoulder.is_finite()
            || !w.is_finite()
            || !h.is_finite()
            || !(w > 0. && h > 0.)
            || shoulder < 0.
            || shoulder > w / 2.
        {
            return Err("invalid eye mask dimensions".into());
        }
        let level = lo / 2. + hi / 2.;
        let cx = if self.centered {
            let [_, a, b, _] = boundaries(&e.crossings(level))?;
            a / 2. + b / 2.
        } else {
            e.config.ui / 2.
        };
        let (l, r, b, t) = (cx - w / 2., cx + w / 2., level - h / 2., level + h / 2.);
        self.points = vec![
            [l, level],
            [l + shoulder, b],
            [r - shoulder, b],
            [r, level],
            [r - shoulder, t],
            [l + shoulder, t],
            [l, level],
        ];
        self.passed = !collides(e, [cx, level], w, h, shoulder);
        Ok(())
    }
}
impl FoldedEye {
    pub(crate) fn cursor_bounds(&self, at: f64, level: f64) -> Result<[f64; 4], String> {
        if !(0.0..=self.config.ui).contains(&at) {
            return Err("cursor outside folded eye period".into());
        }
        let (mut left, mut right) = (0., self.config.ui);
        let (mut low, mut high, mut min, mut max) = (
            f64::NEG_INFINITY,
            f64::INFINITY,
            f64::INFINITY,
            f64::NEG_INFINITY,
        );
        for path in &self.paths {
            let v = coordinates(path, at);
            if v.is_finite() {
                min = min.min(v);
                max = max.max(v);
                if v > level {
                    high = high.min(v)
                } else {
                    low = low.max(v)
                }
            }
            for pp in path.windows(2) {
                let (a, b) = (pp[0], pp[1]);
                if a[1] != b[1] && a[1].min(b[1]) <= level && level <= a[1].max(b[1]) {
                    let x = a[0] + (b[0] - a[0]) * (level - a[1]) / (b[1] - a[1]);
                    if x <= at {
                        left = f64::max(left, x)
                    } else {
                        right = right.min(x)
                    }
                }
            }
        }
        if !min.is_finite() {
            return Err("eye cursor has no waveform samples".into());
        }
        Ok([
            left,
            right,
            if low.is_finite() { low } else { min },
            if high.is_finite() { high } else { max },
        ])
    }
}
