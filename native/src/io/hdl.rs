use super::{Dataset, LogicSamples, Signal, Values};
use std::{collections::HashSet, path::Path, sync::Arc};
use wellen::{SignalValue, TimescaleUnit};

pub(super) fn read(path: &Path) -> Result<Vec<Dataset>, String> {
    let mut wave = wellen::simple::read(path).map_err(|e| e.to_string())?;
    let hierarchy = wave.hierarchy();
    let (unit, factor) = if let Some(ts) = hierarchy.timescale() {
        let (unit, scale) = match ts.unit {
            TimescaleUnit::Seconds => ("s", 1.),
            TimescaleUnit::MilliSeconds => ("ms", 1.),
            TimescaleUnit::MicroSeconds => ("us", 1.),
            TimescaleUnit::NanoSeconds => ("ns", 1.),
            TimescaleUnit::PicoSeconds => ("ps", 1.),
            TimescaleUnit::FemtoSeconds => ("fs", 1.),
            TimescaleUnit::AttoSeconds => ("s", 1e-18),
            TimescaleUnit::ZeptoSeconds => ("s", 1e-21),
            TimescaleUnit::Unknown => ("ticks", 1.),
        };
        (unit, scale * ts.factor as f64)
    } else {
        ("ticks", 1.)
    };
    let vars: Vec<_> = hierarchy
        .iter_vars()
        .map(|v| (v.full_name(hierarchy), v.signal_ref(), v.is_real()))
        .collect();
    let mut seen = HashSet::new();
    let ids: Vec<_> = vars
        .iter()
        .filter_map(|(_, id, _)| seen.insert(*id).then_some(*id))
        .collect();
    wave.load_signals(&ids);
    let mut signals = Vec::new();
    for (name, id, real) in vars {
        let s = wave.get_signal(id).ok_or("Missing HDL signal data")?;
        let mut x = Vec::new();
        let mut y = if real {
            Values::analog(Vec::new())
        } else {
            Values::Logic(LogicSamples::default())
        };
        for (at, value) in s.iter_changes() {
            x.push(
                *wave
                    .time_table()
                    .get(at as usize)
                    .ok_or("Invalid HDL time reference")? as f64
                    * factor,
            );
            match (&mut y, value) {
                (Values::Analog(v), SignalValue::Real(value)) => Arc::make_mut(v).push(value),
                (Values::Logic(v), SignalValue::String(label)) => v.push_str(label),
                (Values::Logic(v), bits) if bits.bits().is_some() => {
                    let mut label = bits.to_string().into_bytes();
                    for b in &mut label {
                        *b = match b.to_ascii_lowercase() {
                            b'u' | b'w' | b'-' => b'x',
                            b'h' => b'1',
                            b'l' => b'0',
                            b => b,
                        };
                    }
                    v.push_str(std::str::from_utf8(&label).map_err(|e| e.to_string())?);
                }
                _ => return Err("Invalid HDL sample type".into()),
            }
        }
        signals.push(Signal {
            name,
            x: x.into(),
            y,
        });
    }
    if signals.iter().all(|s| s.x.is_empty()) {
        return Err("No HDL changes".into());
    }
    Ok(vec![Dataset {
        name: path
            .file_name()
            .unwrap_or_default()
            .to_string_lossy()
            .into_owned(),
        unit: unit.into(),
        signals,
    }])
}
