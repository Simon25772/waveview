use super::{
    formula::{self, digital},
    number, Answer, Samples, State,
};
use crate::analysis;
use rustfft::{num_complex::Complex64, FftPlanner};
use std::collections::{BTreeMap, BTreeSet};
impl State {
    pub(super) fn convert_command(&mut self, op: &str, name: &str, args: &[&str]) -> Answer {
        let key = self.resolve_waves(name)?.remove(0);
        let w = self.wave(&key)?;
        let mut options = BTreeMap::new();
        for word in args {
            let (k, v) = word.split_once('=').ok_or("expected key=value option")?;
            let allowed = if op == "sx_a2d" {
                ["vl", "vh", "ts", "start", "bits", "vth"].as_slice()
            } else {
                ["vl", "vh", "ts", "start"].as_slice()
            };
            if !allowed.contains(&k) || options.insert(k, number(v)?).is_some() {
                return Err(format!("invalid converter option {k}"));
            }
        }
        let get = |k| options.get(k).copied();
        let (lo, hi) = (get("vl").unwrap_or(0.0), get("vh").unwrap_or(1.0));
        let source_name = w.name.clone();
        let x = w.x();
        let factor = w.factor();
        let start = get("start")
            .or_else(|| x.first().map(|t| t * factor))
            .ok_or("empty waveform")?;
        let stop = *x.last().unwrap() * factor;
        if op == "sx_a2d" {
            let bits = get("bits").unwrap_or(1.0);
            if bits.fract() != 0.0 || bits > 1.0 && (get("vl").is_none() || get("vh").is_none()) {
                return Err("multibit A/D needs an integer width and low/high levels".into());
            }
            let single = get("vth").or_else(|| {
                (bits == 1.0 && get("vl").is_none() && get("vh").is_none()).then_some(0.0)
            });
            let tr = formula::Trace::from_wave(w)?;
            let wave = digital::quantize(
                &tr,
                lo,
                hi,
                bits as usize,
                get("ts"),
                start,
                stop,
                single,
                false,
            )?;
            let unit = wave.unit.to_string();
            let (xs, ys, width) = wave.finish();
            self.publish(
                &format!("A2D({source_name})"),
                unit,
                Samples::Logic(xs, ys),
                width,
                None,
            )
        } else {
            let formula::Value::Logic(wave) = self.formula_value(&key)? else {
                return Err("D/A needs a logic signal".into());
            };
            let tr = digital::reconstruct(&wave, lo, hi, get("ts"), start, stop, true)?;
            let unit = tr.unit.to_owned();
            let samples = Samples::Analog(tr.x.into_owned(), tr.y.into_owned());
            self.publish(&format!("D2A({source_name})"), unit, samples, 0, None)
        }
    }
    pub(super) fn adc_noise(&mut self, name: &str, opts: &[&str]) -> Answer {
        let mut fields = BTreeMap::new();
        let mut params = opts.iter().copied();
        while let Some(k) = params.next() {
            let v = match k {
                "-measdata" | "-userf" | "-usestop" | "-byrange" | "-notcodevalue" => "1",
                "-numpts" | "-start" | "-fclk" | "-fin" | "-finnum" | "-stop" | "-thd" | "-snr"
                | "-sampletype" | "-fftwinfnt" | "-numbits" | "-codemax" | "-codemin"
                | "-sigtype" => params.next().ok_or("missing ADC setting")?,
                _ => return Err(format!("unknown ADC option {k}")),
            };
            if fields.insert(k, v).is_some() {
                return Err(format!("duplicate option {k}"));
            }
        }
        let get = |k, d| fields.get(k).copied().unwrap_or(d);
        let n = get("-numpts", "16384")
            .parse::<usize>()
            .map_err(|_| "invalid FFT length")?;
        if !(32..=262144).contains(&n) || !n.is_power_of_two() {
            return Err("ADC needs a power-of-two length of 32 through 262144".into());
        }
        if !get("-sigtype", "sine").eq_ignore_ascii_case("sine")
            || !get("-sampletype", "coherent").eq_ignore_ascii_case("coherent")
            || !get("-fftwinfnt", "rect").to_lowercase().starts_with("rec")
        {
            return Err("expected coherent sine input and rectangular window".into());
        }
        let key = self.resolve_waves(name)?.remove(0);
        let w = self.wave(&key)?;
        let samples = w.analog().ok_or("ADC requires analog input")?;
        let mut fs = number(get("-fclk", "1"))?;
        if fs <= 0.0 || samples.is_empty() {
            return Err("invalid ADC sampling rate or input".into());
        }
        let factor = w.factor();
        let (v, duration, start_time) = if fields.contains_key("-measdata") {
            let start = get("-start", "0")
                .parse::<usize>()
                .map_err(|_| "invalid ADC sample index")?;
            let data = samples
                .get(start..start.checked_add(n).ok_or("sample index overflow")?)
                .ok_or("ADC sample range outside source")?;
            let t = &w.x()[start..start + n];
            let dt = (t[n - 1] - t[0]) * factor / (n - 1) as f64;
            if dt <= 0.0
                || t.windows(2)
                    .any(|p| ((p[1] - p[0]) * factor - dt).abs() > 1e-5 * dt)
            {
                return Err("ADC input needs uniform sample times".into());
            }
            (data.to_vec(), n as f64 * dt, t[0] * factor)
        } else {
            let start = fields
                .get("-start")
                .map(|v| number(v))
                .transpose()?
                .unwrap_or(w.x()[0] * factor);
            if fields.contains_key("-usestop") {
                let end = fields
                    .get("-stop")
                    .map(|v| number(v))
                    .transpose()?
                    .unwrap_or(w.x()[samples.len() - 1] * factor);
                if end <= start {
                    return Err("invalid ADC interval".into());
                }
                fs = n as f64 / (end - start);
            }
            let v = (0..n)
                .map(|i| {
                    analysis::interpolate(w.x(), samples, (start + i as f64 / fs) / factor)
                        .unwrap_or(f64::NAN)
                })
                .collect();
            (v, n as f64 / fs, start)
        };
        if v.iter().any(|v| !v.is_finite()) {
            return Err("invalid ADC sample".into());
        }
        let (low, high) = if fields.contains_key("-byrange") {
            (
                number(fields.get("-codemin").ok_or("missing minimum code")?)?,
                number(fields.get("-codemax").ok_or("missing maximum code")?)?,
            )
        } else {
            let bits = get("-numbits", "6")
                .parse::<u32>()
                .map_err(|_| "invalid ADC width")?;
            if !(1..=32).contains(&bits) {
                return Err("invalid ADC width".into());
            }
            (0.0, ((1u64 << bits) - 1) as f64)
        };
        if low >= high {
            return Err("ADC code range is empty".into());
        }
        let (a, b) = v
            .iter()
            .fold((f64::INFINITY, f64::NEG_INFINITY), |(a, b), &v| {
                (a.min(v), b.max(v))
            });
        if a == b {
            return Err("constant ADC input".into());
        }
        let mut buf: Vec<_> = v
            .iter()
            .map(|v| {
                if fields.contains_key("-notcodevalue") {
                    (low + ((v - a) / (b - a) * (high - low + 1.0)).floor()).min(high)
                } else {
                    (v + 0.5).floor().clamp(low, high)
                }
            })
            .map(Complex64::from)
            .collect();
        let codes: Vec<_> = buf.iter().map(|z| z.re).collect();
        let mean = buf.iter().sum::<Complex64>() / n as f64;
        for v in &mut buf {
            *v -= mean;
        }
        FftPlanner::new().plan_fft_forward(n).process(&mut buf);
        let end = n / 2;
        let k = if let Some(bin) = fields.get("-finnum") {
            bin.parse().map_err(|_| "invalid fundamental index")?
        } else if let Some(freq) = fields.get("-fin") {
            let f = number(freq)? * duration;
            if (f.round() - f).abs() > 1e-5 {
                return Err("noncoherent fundamental".into());
            }
            f.round() as usize
        } else {
            (1..end)
                .max_by(|a, b| buf[*a].norm_sqr().total_cmp(&buf[*b].norm_sqr()))
                .unwrap()
        };
        if k == 0 || k >= end {
            return Err("invalid fundamental bin".into());
        }
        let p = |j: usize| buf[j].norm_sqr() * if j == end { 0.5 } else { 1.0 };
        let group = |n_harm: usize| {
            if n_harm > n {
                return Err("too many ADC harmonics");
            }
            let mut harm = BTreeSet::new();
            for h in 2..=n_harm {
                let j = (k * h) % n;
                let j = j.min(n - j);
                if j == 0 || j == k || !harm.insert(j) {
                    return Err("overlapping harmonic bins");
                }
            }
            let noise = (1..=end)
                .filter(|i| *i != k && !harm.contains(i))
                .map(p)
                .sum::<f64>();
            let distortion = harm.into_iter().map(p).sum::<f64>();
            Ok((noise, distortion))
        };
        let order = get("-thd", "8").parse().map_err(|_| "invalid THD order")?;
        let noise_order = get("-snr", "8").parse().map_err(|_| "invalid SNR order")?;
        let (noise, dist) = group(order)?;
        let snr_noise = if order == noise_order {
            noise
        } else {
            group(noise_order)?.0
        };
        let spur = (1..=end).filter(|i| *i != k).map(p).fold(0.0, f64::max);
        let fund = p(k);
        if fund == 0.0 {
            return Err("no signal at fundamental".into());
        }
        let db = |a: f64, b: f64| 10.0 * (a.log10() - b.log10());
        let sinad = db(fund, noise + dist);
        let metrics = [
            (sinad - 1.76) / 6.02,
            sinad,
            db(fund, snr_noise),
            db(dist, fund),
            db(fund, spur),
        ];
        let spur_bin = (1..=end)
            .filter(|i| *i != k)
            .min_by(|a, b| p(*b).total_cmp(&p(*a)))
            .unwrap();
        let adjacent = [k - 1, k + 1]
            .into_iter()
            .filter(|&j| {
                j > 0
                    && j <= end
                    && !(2..=order).any(|h| {
                        let bin = h * k % n;
                        bin.min(n - bin) == j
                    })
            })
            .map(p)
            .sum();
        self.adc_report = Some(super::measure_cmds::adc::Report::new(
            w.name.clone(),
            codes,
            start_time,
            duration,
            k,
            mean.re,
            buf[k] * (2. / n as f64),
            (0..=end)
                .map(|i| db(if i == 0 { p(i) * 0.5 } else { p(i) }, fund))
                .collect(),
            metrics,
            spur_bin,
            db(adjacent, fund),
        ));
        Ok(metrics
            .iter()
            .map(|v| format!("{v:.6}"))
            .collect::<Vec<_>>()
            .join(" "))
    }
}
