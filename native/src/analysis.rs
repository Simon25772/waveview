//! Interpolation and continuous-time measurements on a sorted, linear analog trace.
pub mod eye;
pub mod rf;

#[derive(Clone, Copy, Debug)]
pub struct Metrics {
    pub min: f64,
    pub max: f64,
    pub integral: f64,
    pub average: f64,
    pub rms: f64,
}

/// Convert a displayed axis coordinate to the SI coordinate used by ACE.
pub fn scale(unit: &str) -> f64 {
    match unit.trim() {
        "ks" | "kHz" => 1e3,
        "MHz" => 1e6,
        "GHz" => 1e9,
        "THz" => 1e12,
        "ms" => 1e-3,
        "us" | "µs" | "μs" => 1e-6,
        "ns" => 1e-9,
        "ps" => 1e-12,
        "fs" => 1e-15,
        "as" => 1e-18,
        _ => 1.0,
    }
}

/// Scale a range or cursor when synchronizing two compatible physical axes.
pub fn compatible_units(a: &str, b: &str) -> Option<f64> {
    let group = |u: &str| match u {
        "s" | "ks" | "ms" | "us" | "µs" | "μs" | "ns" | "ps" | "fs" | "as" => Some(0),
        "Hz" | "kHz" | "MHz" | "GHz" | "THz" => Some(1),
        _ => None,
    };
    if a == b {
        Some(1.)
    } else if group(a).is_some() && group(a) == group(b) {
        Some(scale(a) / scale(b))
    } else {
        None
    }
}
pub fn interpolate(xs: &[f64], ys: &[f64], x: f64) -> Option<f64> {
    if xs.len() != ys.len() || xs.is_empty() || !x.is_finite() {
        return None;
    }
    let right = xs.partition_point(|t| *t <= x);
    if right == 0 {
        return ys.first().copied();
    }
    if right == xs.len() || x == xs[right - 1] {
        return Some(ys[right - 1]);
    }
    let i = right - 1;
    let frac = (x - xs[i]) / (xs[right] - xs[i]);
    Some(ys[i] + frac * (ys[right] - ys[i]))
}

pub fn slope(xs: &[f64], ys: &[f64], x: f64) -> Option<f64> {
    if xs.len() != ys.len() || xs.is_empty() || !x.is_finite() {
        return None;
    }
    let i = xs.partition_point(|t| *t < x);
    if i == 0 || i == xs.len() {
        return Some(0.0);
    }
    Some((ys[i] - ys[i - 1]) / (xs[i] - xs[i - 1]))
}

/// Endpoints are interpolated; RMS integrates the square of each linear segment.
pub fn statistics(xs: &[f64], ys: &[f64], left: f64, right: f64) -> Result<Metrics, String> {
    let first = *xs.first().ok_or("empty waveform")?;
    let last = *xs.last().unwrap();
    if xs.len() != ys.len() || !left.is_finite() || !right.is_finite() || right < left {
        return Err("invalid measurement range or waveform".into());
    }
    let lo = left.max(first);
    let hi = right.min(last);
    if hi < lo {
        return Err("measurement range has no samples".into());
    }
    let y0 = interpolate(xs, ys, lo).ok_or("invalid measurement start")?;
    let y1 = interpolate(xs, ys, hi).ok_or("invalid measurement end")?;
    if hi == lo {
        return Ok(Metrics {
            min: y0,
            max: y0,
            integral: 0.0,
            average: y0,
            rms: y0.abs(),
        });
    }
    let mut min = y0;
    let mut max = y0;
    let mut area = 0.0;
    let mut square = 0.0;
    let mut last = (lo, y0);
    let mut include = |x: f64, y: f64| {
        let width = x - last.0;
        area += width * (y + last.1) * 0.5;
        square += width * (y * y + last.1 * y + last.1 * last.1) / 3.0;
        min = min.min(y);
        max = max.max(y);
        last = (x, y);
    };
    let start = xs.partition_point(|t| *t <= lo);
    let end = xs.partition_point(|t| *t < hi);
    for i in start..end {
        include(xs[i], ys[i]);
    }
    // At a vertical transition at the right edge, arrive at the first sample before jumping.
    let at_end = xs.partition_point(|t| *t <= hi);
    for i in end..at_end {
        include(xs[i], ys[i]);
    }
    include(hi, y1);
    Ok(Metrics {
        min,
        max,
        integral: area,
        average: area / (hi - lo),
        rms: (square / (hi - lo)).sqrt(),
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn integration_and_interpolation_at_discontinuity() {
        let x = [0.0, 1.0, 1.0, 4.0];
        let y = [0.0, 2.0, 4.0, 4.0];
        assert_eq!(interpolate(&x, &y, 1.0), Some(4.0));
        let result = statistics(&x, &y, 0.5, 1.0).unwrap();
        assert_eq!((result.integral, result.min, result.max), (0.75, 1.0, 4.0));
        assert!((result.rms - (7.0f64 / 3.0).sqrt()).abs() < 1e-12);
    }
}
