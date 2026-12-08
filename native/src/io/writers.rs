//! Interchange output for simulation tools, with streaming multi-signal VCD event ordering.
use super::{Dataset, Signal, Values};
use crate::{analysis, session};
use std::{
    cmp::Reverse,
    collections::BinaryHeap,
    io::{self, Write},
    path::Path,
};
fn invalid(msg: &str) -> io::Error {
    io::Error::new(io::ErrorKind::InvalidInput, msg)
}
fn time_unit(unit: &str) -> bool {
    matches!(
        unit,
        "s" | "ks" | "ms" | "us" | "µs" | "μs" | "ns" | "ps" | "fs" | "as"
    )
}
fn pwl(out: &mut impl Write, signal: &Signal, unit: &str) -> io::Result<()> {
    let Values::Analog(y) = &signal.y else {
        return Err(invalid("PWL 需要模拟信号"));
    };
    if !time_unit(unit) || signal.x.is_empty() || signal.x[0] < 0. {
        return Err(invalid("PWL 需要非负时间轴"));
    }
    writeln!(out, "* Waveform Studio voltage stimulus\nVstim out 0 PWL(")?;
    for (&x, &y) in signal.x.iter().zip(y.iter()) {
        if !y.is_finite() {
            return Err(invalid("PWL 幅值必须为有限值"));
        }
        writeln!(out, "+ {:.17e} {:.17e}", x * analysis::scale(unit), y)?;
    }
    writeln!(out, "+ )")
}
fn vcd(out: &mut impl Write, signals: &[&Signal], unit: &str) -> io::Result<()> {
    let factor = if unit == "ticks" {
        1.
    } else if time_unit(unit) {
        writeln!(out, "$timescale 1 fs $end")?;
        analysis::scale(unit) * 1e15
    } else {
        return Err(invalid("VCD 需要时间轴"));
    };
    let ticks = |t: f64| {
        let v = (t * factor).round();
        if t < 0. || !v.is_finite() || v >= u64::MAX as f64 {
            Err(invalid("VCD 时间戳超出范围"))
        } else {
            Ok(v as u64)
        }
    };
    writeln!(out, "$scope module traces $end")?;
    let mut pending = BinaryHeap::new();
    for (i, s) in signals.iter().enumerate() {
        let name: String = s
            .name
            .chars()
            .map(|c| {
                if c.is_ascii_alphanumeric() || matches!(c, '_' | '$') {
                    c
                } else {
                    '_'
                }
            })
            .collect();
        let (kind, width) = match &s.y {
            Values::Analog(_) => ("real", 64),
            Values::Logic(v) => ("wire", v.iter().map(str::len).max().unwrap_or(1)),
        };
        writeln!(out, "$var {kind} {width} id{i} s{i}_{name} $end")?;
        if let Some(&t) = s.x.first() {
            pending.push(Reverse((ticks(t)?, i, 0usize)));
        }
    }
    writeln!(out, "$upscope $end\n$enddefinitions $end")?;
    let mut previous = None;
    while let Some(Reverse((t, i, j))) = pending.pop() {
        if previous != Some(t) {
            writeln!(out, "#{t}")?;
            previous = Some(t);
        }
        match &signals[i].y {
            Values::Analog(v) => writeln!(out, "r{} id{i}", v[j])?,
            Values::Logic(v) => {
                let bits = &v[j];
                if bits.len() == 1 {
                    writeln!(out, "{bits}id{i}")?;
                } else {
                    writeln!(out, "b{bits} id{i}")?;
                }
            }
        }
        if let Some(&next) = signals[i].x.get(j + 1) {
            pending.push(Reverse((ticks(next)?, i, j + 1)));
        }
    }
    Ok(())
}
fn raw(out: &mut impl Write, signals: &[&Signal], unit: &str) -> io::Result<()> {
    let grid = &signals[0].x;
    if grid.is_empty() {
        return Err(invalid("RAW 需要非空采样网格"));
    }
    let mut columns = Vec::with_capacity(signals.len());
    for s in signals {
        let Values::Analog(v) = &s.y else {
            return Err(invalid("混合信号请使用 VCD 或数据表导出"));
        };
        if !std::sync::Arc::ptr_eq(&s.x, grid) && &*s.x != &**grid {
            return Err(invalid("RAW 的信号必须共享采样网格"));
        }
        if s.name.contains(['\n', '\r']) {
            return Err(invalid("信号名不能包含换行符"));
        }
        columns.push(v);
    }
    let axis = if time_unit(unit) {
        "time"
    } else if matches!(unit, "Hz" | "kHz" | "MHz" | "GHz" | "THz") {
        "frequency"
    } else {
        "sweep"
    };
    let plot = match axis {
        "time" => "Transient Analysis",
        "frequency" => "AC Analysis",
        _ => "DC Transfer Characteristic",
    };
    writeln!(out,"Title: Waveform Studio\nPlotname: {plot}\nFlags: real double\nNo. Variables: {}\nNo. Points: {}\nVariables:\n0 {axis} {axis}",signals.len()+1,grid.len())?;
    for (i, s) in signals.iter().enumerate() {
        writeln!(
            out,
            "{} {} voltage",
            i + 1,
            s.name.replace(char::is_whitespace, "_")
        )?;
    }
    writeln!(out, "Binary:")?;
    let k = analysis::scale(unit);
    for (i, t) in grid.iter().enumerate() {
        out.write_all(&(t * k).to_le_bytes())?;
        for c in &columns {
            out.write_all(&c[i].to_le_bytes())?;
        }
    }
    Ok(())
}
pub fn write_traces(
    path: &Path,
    data: &Dataset,
    selected: &[usize],
    kind: &str,
) -> Result<(), String> {
    let signals: Vec<_> = selected
        .iter()
        .map(|&i| data.signals.get(i).ok_or("信号不存在"))
        .collect::<Result<_, _>>()?;
    if signals.is_empty() {
        return Err("请选择信号".into());
    }
    session::atomic_write(path, |out| match kind {
        "vcd" => vcd(out, &signals, &data.unit),
        "raw" => raw(out, &signals, &data.unit),
        "pwl" if signals.len() == 1 => pwl(out, signals[0], &data.unit),
        "pwl" => Err(invalid("PWL 文件需要选中一个模拟信号")),
        _ => Err(invalid("未知输出格式")),
    })
}
#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn simulator_formats_round_trip() {
        let d = Dataset {
            name: "demo".into(),
            unit: "ns".into(),
            signals: vec![Signal {
                name: "v(a)".into(),
                x: vec![0., 1., 3.].into(),
                y: Values::analog(vec![0., 1., 0.]),
            }],
        };
        let dir = tempfile::tempdir().unwrap();
        for ext in ["pwl", "vcd", "raw"] {
            let p = dir.path().join(format!("stim.{ext}"));
            write_traces(&p, &d, &[0], ext).unwrap();
            let ds = crate::io::load(&p).unwrap();
            let s = &ds[0].signals[0];
            let Values::Analog(y) = &s.y else { panic!() };
            assert_eq!(y.as_slice(), &[0., 1., 0.]);
            assert!((s.x[2] * analysis::scale(&ds[0].unit) - 3e-9).abs() < 1e-22);
        }
    }
}
