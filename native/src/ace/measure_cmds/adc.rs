//! Report retained after a successful coherent ADC acquisition. The GUI and exports use the same renderer.
use crate::ace::formula::general;
use rustfft::num_complex::Complex64;
use std::{fmt::Write as _, path::Path};

#[derive(Clone, Copy, PartialEq)]
enum Chart {
    Samples,
    Error,
    Spectrum,
}
pub(in crate::ace) struct Report {
    name: String,
    codes: Vec<f64>,
    start: f64,
    duration: f64,
    k: usize,
    mean: f64,
    phasor: Complex64,
    power: Vec<f64>,
    metrics: [f64; 5],
    spur_bin: usize,
    adjacent: f64,
    chart: Chart,
    by_bin: bool,
}

impl Report {
    #[allow(clippy::too_many_arguments)]
    pub(in crate::ace) fn new(
        name: String,
        codes: Vec<f64>,
        start: f64,
        duration: f64,
        k: usize,
        mean: f64,
        phasor: Complex64,
        power: Vec<f64>,
        metrics: [f64; 5],
        spur_bin: usize,
        adjacent: f64,
    ) -> Self {
        Self {
            name,
            codes,
            start,
            duration,
            k,
            mean,
            phasor,
            power,
            metrics,
            spur_bin,
            adjacent,
            chart: Chart::Spectrum,
            by_bin: false,
        }
    }
    pub(in crate::ace) fn select(&mut self, mode: &str, index: &str) -> Result<(), String> {
        let chart = match mode {
            "samples" => Chart::Samples,
            "error" => Chart::Error,
            "spectrum" => Chart::Spectrum,
            _ => return Err("unknown ADC chart".into()),
        };
        let by_bin = match index {
            "1" => true,
            "0" => false,
            _ => return Err("expected boolean bin axis".into()),
        };
        self.chart = chart;
        self.by_bin = by_bin;
        Ok(())
    }
    fn rows(&self) -> [(&'static str, f64, &'static str); 13] {
        let n = self.codes.len() as f64;
        [
            ("Samples", n, ""),
            ("Sample rate", n / self.duration, "Hz"),
            ("Fundamental bin", self.k as f64, ""),
            ("Fundamental", self.k as f64 / self.duration, "Hz"),
            ("DC offset", self.mean, ""),
            ("Fitted amplitude", self.phasor.norm(), "code"),
            ("SNR", self.metrics[2], "dB"),
            ("THD", self.metrics[3], "dBc"),
            ("SINAD", self.metrics[1], "dB"),
            ("SFDR", self.metrics[4], "dBc"),
            ("Largest spur", self.spur_bin as f64 / self.duration, "Hz"),
            ("ENOB", self.metrics[0], "bit"),
            ("Adjacent power", self.adjacent, "dBc"),
        ]
    }
    fn svg(&self) -> String {
        let n = self.codes.len();
        let plot_width = 584.;
        let plot_height = 350.;
        let left = 76.;
        let top = 80.;
        let bottom = top + plot_height;
        let series: Vec<Vec<f64>> = if self.chart == Chart::Spectrum {
            vec![self.power.iter().map(|v| v.max(-180.)).collect()]
        } else {
            let fit: Vec<_> = (0..n)
                .map(|j| {
                    let (sin, cos) =
                        (std::f64::consts::TAU * self.k as f64 * j as f64 / n as f64).sin_cos();
                    self.mean + self.phasor.re * cos - self.phasor.im * sin
                })
                .collect();
            if self.chart == Chart::Samples {
                vec![self.codes.clone(), fit]
            } else {
                vec![self.codes.iter().zip(fit).map(|(a, b)| a - b).collect()]
            }
        };
        let (mut lo, mut hi) = (f64::INFINITY, f64::NEG_INFINITY);
        for &y in series.iter().flatten().filter(|v| v.is_finite()) {
            lo = lo.min(y);
            hi = hi.max(y)
        }
        if self.chart == Chart::Spectrum {
            hi = hi.max(0.);
            lo = lo.min(hi - 10.)
        } else if hi <= lo {
            lo -= 0.5;
            hi += 0.5
        }
        let (title, x0, x1, unit) = match self.chart {
            Chart::Spectrum if self.by_bin => ("Power spectrum (dBc)", 0., (n / 2) as f64, "bin"),
            Chart::Spectrum => (
                "Power spectrum (dBc)",
                0.,
                (n / 2) as f64 / self.duration,
                "Hz",
            ),
            Chart::Samples => (
                "Samples and fitted fundamental (code)",
                self.start,
                self.start + self.duration * (n - 1) as f64 / n as f64,
                "s",
            ),
            Chart::Error => (
                "Sampling error (code)",
                self.start,
                self.start + self.duration * (n - 1) as f64 / n as f64,
                "s",
            ),
        };
        let esc = self
            .name
            .replace('&', "&amp;")
            .replace('<', "&lt;")
            .replace('>', "&gt;");
        let mut doc = format!(
            r##"<svg xmlns="http://www.w3.org/2000/svg" width="1000" height="500" font-family="sans-serif" font-size="13"><rect width="1000" height="500" fill="#fff"/><text x="24" y="30" font-size="20" font-weight="bold">ADC · {esc}</text><text x="{left}" y="60">{title}</text>"##
        );
        for i in 0..=4 {
            let t = i as f64 / 4.;
            let x = left + t * plot_width;
            let y = bottom - t * plot_height;
            write!(doc,r##"<path d="M{x},{top}v{plot_height} M{left},{y}h{plot_width}" fill="none" stroke="#d5dbe1"/><text x="{x}" y="451" text-anchor="middle">{}</text><text x="70" y="{}" text-anchor="end">{}</text>"##,general(x0+t*(x1-x0),5),y+4.,general(lo+t*(hi-lo),5)).unwrap();
        }
        let colors = ["#127763", "#b56617"];
        for (s, color) in series.iter().zip(colors) {
            let last = s.len() - 1;
            let x = |i: usize| left + plot_width * i as f64 / last as f64;
            let y = |v: f64| bottom - plot_height * (v - lo) / (hi - lo);
            let mut path = String::new();
            // Preserve both extrema in each horizontal pixel bucket when records are long.
            let chunk = s.len().div_ceil(plot_width as usize);
            for (b, part) in s.chunks(chunk).enumerate() {
                let offset = b * chunk;
                let (mut min, mut max) = (0, 0);
                for (j, v) in part.iter().enumerate() {
                    if *v < part[min] {
                        min = j
                    }
                    if *v > part[max] {
                        max = j
                    }
                }
                let mut indices = vec![0, min, max, part.len() - 1];
                indices.sort_unstable();
                indices.dedup();
                for j in indices {
                    write!(
                        path,
                        "{}{:.2},{:.2}",
                        if path.is_empty() { 'M' } else { 'L' },
                        x(offset + j),
                        y(part[j])
                    )
                    .unwrap();
                }
            }
            write!(
                doc,
                r#"<path d="{path}" fill="none" stroke="{color}" stroke-width="1.7"/>"#
            )
            .unwrap();
        }
        write!(doc,r##"<text x="368" y="477" text-anchor="middle">{unit}</text><text x="700" y="60" font-size="15" font-weight="bold">Measurement results</text>"##).unwrap();
        for (i, (label, value, unit)) in self.rows().iter().enumerate() {
            let y = 90 + i * 25;
            write!(doc,r##"<text x="700" y="{y}" fill="#384555">{label}</text><text x="976" y="{y}" text-anchor="end">{} {unit}</text>"##,general(*value,7)).unwrap();
        }
        doc.push_str("</svg>");
        doc
    }
    pub(in crate::ace) fn dump(&self, path: &Path, kind: &str) -> Result<(), String> {
        let ext = kind.to_ascii_lowercase();
        if !matches!(ext.as_str(), "jpg" | "png" | "bmp") {
            return Err("ADC image format must be jpg, png or bmp".into());
        }
        crate::export::write_svg_image(path, &self.svg(), &ext)
    }
}
