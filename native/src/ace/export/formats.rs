use super::{exponential, write_error, Settings, Wave};
use std::{collections::HashSet, io::Write};
impl Settings {
    pub(super) fn matlab(
        &self,
        mut out: impl Write,
        waves: &[&Wave],
        names: &[String],
    ) -> Result<(), String> {
        if waves.iter().any(|w| w.width != 0) {
            return Err("MATLAB script export requires analog signals".into());
        }
        let axis = match waves[0].unit.as_str() {
            "Hz" | "kHz" | "MHz" | "GHz" | "THz" => "FREQ",
            "s" | "ms" | "µs" | "us" | "ns" | "ps" | "fs" => "TIME",
            other => other,
        };
        let mut labels = vec![axis.to_owned()];
        for n in names {
            let mut clean = String::new();
            for c in n.chars() {
                if c.is_ascii_alphanumeric() || c == '_' {
                    clean.push(c)
                } else {
                    clean.push_str("__")
                }
            }
            if !clean.starts_with(|c: char| c.is_ascii_alphabetic()) {
                clean.insert_str(0, "w_")
            }
            labels.push(clean)
        }
        if labels.iter().collect::<HashSet<_>>().len() != labels.len() {
            return Err("MATLAB identifier collision".into());
        }
        let grid = self.grid(waves, true, false)?;
        writeln!(out, "% Waveform Studio").map_err(write_error)?;
        for (i, label) in labels.iter().enumerate() {
            write!(out, "{label} = [").map_err(write_error)?;
            for &t in &grid {
                let value = if i == 0 {
                    t - self.offset
                } else {
                    self.value(waves[i - 1], t)?
                        .and_then(|x| x.parse().ok())
                        .unwrap_or(f64::NAN)
                };
                let text = if value.is_finite() {
                    exponential(value, self.precision)
                } else {
                    "NaN".into()
                };
                write!(out, " {text}").map_err(write_error)?;
            }
            writeln!(out, " ];").map_err(write_error)?;
        }
        Ok(())
    }
    pub(super) fn changes(
        &self,
        mut out: impl Write,
        kind: &str,
        waves: &[&Wave],
        names: &[String],
    ) -> Result<(), String> {
        if !matches!(
            waves[0].unit.as_str(),
            "s" | "ms" | "us" | "µs" | "μs" | "ns" | "ps" | "fs"
        ) {
            return Err("this export requires time-domain waveforms".into());
        }
        if names
            .iter()
            .any(|n| n.is_empty() || n.chars().any(char::is_whitespace))
        {
            return Err("signal labels must be nonempty and contain no whitespace".into());
        }
        let vcd = kind == "sx_export_vcd";
        if vcd {
            writeln!(out, "$timescale 1 fs $end\n$scope module top $end").map_err(write_error)?;
        } else {
            if waves.iter().any(|w| w.width > 1) {
                return Err("OUT supports analog and one-bit signals".into());
            }
            writeln!(out,";! output_format 5.3\n.time_resolution 1e-06\n.voltage_resolution 1.0\n.current_resolution 1.0\n.case S").map_err(write_error)?;
        }
        for (i, (n, w)) in names.iter().zip(waves).enumerate() {
            if vcd {
                let (typ, width) = if w.width == 0 {
                    ("real", 64)
                } else {
                    ("wire", w.width)
                };
                writeln!(out, "$var {typ} {width} id{i} {n} $end").map_err(write_error)?;
            } else {
                let typ = if w.width > 0 {
                    "l"
                } else if n.to_ascii_lowercase().starts_with("i(") {
                    "i"
                } else {
                    "v"
                };
                writeln!(out, ".index {n} {i} {typ}").map_err(write_error)?;
            }
        }
        if vcd {
            writeln!(out, "$upscope $end\n$enddefinitions $end").map_err(write_error)?
        }
        let mut previous = vec![None; waves.len()];
        for t in self.grid(waves, true, false)? {
            let tick = ((t - self.offset) * 1e15).round();
            if !tick.is_finite() || tick < 0. {
                return Err("invalid output timestamp".into());
            }
            writeln!(out, "{}{tick:.0}", if vcd { "#" } else { "" }).map_err(write_error)?;
            for (i, w) in waves.iter().enumerate() {
                let Some(value) = self.value(w, t)? else {
                    continue;
                };
                if previous[i].as_ref() == Some(&value) {
                    continue;
                }
                let line = if vcd {
                    match w.width {
                        0 => format!("r{value} id{i}"),
                        1 => format!("{value}id{i}"),
                        _ => format!("b{value} id{i}"),
                    }
                } else {
                    let val = if w.width == 0 {
                        exponential(
                            value.parse().map_err(|_| "invalid analog sample")?,
                            self.precision,
                        )
                    } else {
                        match value.as_str() {
                            "x" => "10",
                            "z" => "5",
                            v => v,
                        }
                        .to_owned()
                    };
                    format!("{i} {val}")
                };
                previous[i] = Some(value);
                writeln!(out, "{line}").map_err(write_error)?;
            }
        }
        Ok(())
    }
}
