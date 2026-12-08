//! A min/max pyramid lets a chart query a pixel column without scanning the whole trace.
use crate::io::{Signal, Values};

const BLOCK: usize = 64;

/// Adjacent distinct time on a nondecreasing sample grid, including repeated edge times.
pub fn adjacent_sample(grid: &[f64], from: f64, forward: bool) -> Option<f64> {
    let index = if forward {
        grid.partition_point(|&x| x <= from)
    } else {
        grid.partition_point(|&x| x < from).checked_sub(1)?
    };
    grid.get(index).copied()
}

#[derive(Clone, Copy, Debug)]
pub struct Point {
    pub x: f64,
    pub y: f64,
}

#[derive(Clone, Copy, Default)]
struct Extrema {
    min: Option<usize>,
    max: Option<usize>,
    gap: bool,
}

fn value(signal: &Signal, i: usize) -> f64 {
    match &signal.y {
        Values::Analog(values) => values[i],
        Values::Logic(values) => match &values[i] {
            "0" => 0.0,
            "1" => 1.0,
            bits => u64::from_str_radix(bits, 2)
                .map(|v| v as f64)
                .unwrap_or(f64::NAN),
        },
    }
}

impl Extrema {
    fn add(&mut self, signal: &Signal, i: usize) {
        let y = value(signal, i);
        if !y.is_finite() {
            self.gap = true;
            return;
        }
        if self.min.is_none_or(|j| y < value(signal, j)) {
            self.min = Some(i);
        }
        if self.max.is_none_or(|j| y > value(signal, j)) {
            self.max = Some(i);
        }
    }

    fn merge(&mut self, other: Self, signal: &Signal) {
        self.gap |= other.gap;
        if let Some(i) = other.min {
            self.add(signal, i);
        }
        if let Some(i) = other.max {
            self.add(signal, i);
        }
    }
}

pub struct TraceIndex {
    levels: Vec<Vec<Extrema>>,
}

impl TraceIndex {
    pub fn new(signal: &Signal) -> Self {
        let mut base = Vec::with_capacity(signal.x.len().div_ceil(BLOCK));
        for begin in (0..signal.x.len()).step_by(BLOCK) {
            let mut summary = Extrema::default();
            for i in begin..(begin + BLOCK).min(signal.x.len()) {
                summary.add(signal, i);
            }
            base.push(summary);
        }
        let mut levels = vec![base];
        while levels.last().unwrap().len() > 1 {
            let next = levels
                .last()
                .unwrap()
                .chunks(2)
                .map(|pair| {
                    let mut node = pair[0];
                    if pair.len() > 1 {
                        node.merge(pair[1], signal);
                    }
                    node
                })
                .collect();
            levels.push(next);
        }
        Self { levels }
    }

    fn range(&self, signal: &Signal, mut begin: usize, stop: usize) -> Extrema {
        let mut summary = Extrema::default();
        while begin < stop && begin % BLOCK != 0 {
            summary.add(signal, begin);
            begin += 1;
        }
        while stop - begin >= BLOCK {
            let block = begin / BLOCK;
            let available = (stop - begin) / BLOCK;
            let level = (block.trailing_zeros() as usize).min(available.ilog2() as usize);
            summary.merge(self.levels[level][block >> level], signal);
            begin += BLOCK << level;
        }
        for i in begin..stop {
            summary.add(signal, i);
        }
        summary
    }

    pub fn bounds(&self, signal: &Signal) -> Option<(f64, f64)> {
        let node = self.levels.last()?.first()?;
        Some((value(signal, node.min?), value(signal, node.max?)))
    }

    pub fn visible(&self, signal: &Signal, left: f64, right: f64, pixels: usize) -> Vec<Point> {
        self.visible_axis(signal, left, right, pixels, false)
    }
    pub fn visible_log(&self, signal: &Signal, left: f64, right: f64, pixels: usize) -> Vec<Point> {
        if left <= 0. {
            return Vec::new();
        }
        self.visible_axis(signal, left, right, pixels, true)
    }
    fn visible_axis(
        &self,
        signal: &Signal,
        left: f64,
        right: f64,
        pixels: usize,
        logarithmic: bool,
    ) -> Vec<Point> {
        let xs = &signal.x;
        if xs.is_empty()
            || pixels == 0
            || !left.is_finite()
            || !right.is_finite()
            || right <= left
            || right < xs[0]
            || left > xs[xs.len() - 1]
        {
            return Vec::new();
        }
        let first = xs.partition_point(|x| *x < left);
        let stop = xs.partition_point(|x| *x <= right);
        let point = |i: usize| Point {
            x: xs[i],
            y: value(signal, i),
        };
        let before = first.saturating_sub(1);
        let after = stop.saturating_add(1).min(xs.len());
        if after - before <= pixels.saturating_mul(4) {
            return (before..after).map(point).collect();
        }
        let mut out = Vec::with_capacity(pixels.saturating_mul(4).min(xs.len()));
        if before < first {
            out.push(point(before));
        }
        let mut i = first;
        let log_range = if logarithmic {
            Some((left.ln(), right.ln() - left.ln()))
        } else {
            None
        };
        for col in 1..=pixels {
            let fraction = col as f64 / pixels as f64;
            let edge = log_range.map_or_else(
                || left + (right - left) * fraction,
                |(begin, span)| (begin + span * fraction).exp(),
            );
            let end = if col == pixels {
                stop
            } else {
                i + xs[i..stop].partition_point(|x| *x < edge)
            };
            if end == i {
                continue;
            }
            let e = self.range(signal, i, end);
            // A dense column containing a discontinuity breaks the stroke. Keep extrema
            // as isolated points so that adjacent finite segments never bridge a gap.
            let gap = Point {
                x: xs[i],
                y: f64::NAN,
            };
            let mut indices = [i, e.min.unwrap_or(i), e.max.unwrap_or(i), end - 1];
            indices.sort_unstable();
            let mut prev = None;
            for j in indices {
                if prev != Some(j) {
                    if e.gap {
                        out.push(gap);
                    }
                    out.push(point(j));
                    prev = Some(j);
                }
            }
            if e.gap {
                out.push(gap);
            }
            i = end;
        }
        if stop < xs.len() {
            out.push(point(stop));
        }
        out
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn spike_duplicate_time_and_gap_survive_level_selection() {
        let mut y = vec![0.; 200_000];
        y[10_005] = 99.;
        y[10_007] = f64::NAN;
        y[10_009] = -43.;
        let s = Signal {
            name: "edge".into(),
            x: (0..y.len())
                .map(|i| (i / 2) as f64)
                .collect::<Vec<_>>()
                .into(),
            y: Values::analog(y),
        };
        let index = TraceIndex::new(&s);
        assert_eq!(index.bounds(&s), Some((-43., 99.)));
        let p = index.visible(&s, 0., 99_999., 100);
        let hi = p.iter().position(|p| p.y == 99.).unwrap();
        let lo = p.iter().position(|p| p.y == -43.).unwrap();
        assert!(p[hi + 1..lo].iter().any(|p| p.y.is_nan()));
        assert!(p.len() < 850);
        assert!(index.visible(&s, -5., -1., 100).is_empty());
    }
}
