use super::{Calc, Trace, Value};
use crate::analysis::rf::{self, circles};
use crate::io::Signal;
use rustfft::num_complex::Complex64 as C;

fn curve<'a>(data: circles::Curve) -> Value<'a> {
    let r = Trace {
        x: data.x.into(),
        y: data.re.into(),
        unit: data.unit,
    };
    if data.im.iter().all(|v| *v == 0.0) {
        return Value::Wave(r);
    }
    let i = Trace {
        x: r.x.clone(),
        y: data.im.into(),
        unit: r.unit,
    };
    Value::ComplexWave(r, i)
}
pub(super) fn direct<'a>(op: &str, first: Value<'a>, mut args: Vec<Value<'a>>) -> Calc<'a> {
    let frequency = args.pop().ok_or("missing circle frequency")?.scalar()?;
    let target = if op.starts_with("stabc") {
        None
    } else {
        Some(args.pop().ok_or("missing circle target")?.scalar()?)
    };
    if args.len() != 3 {
        return Err("four S-parameters and a frequency are required".into());
    }
    let mut ports = [C::default(); 4];
    for (dest, v) in ports.iter_mut().zip(std::iter::once(first).chain(args)) {
        *dest = match v {
            Value::ComplexWave(re, im) if re.unit == "Hz" && im.unit == "Hz" => {
                C::new(re.at(frequency), im.at(frequency))
            }
            Value::Wave(re) if re.unit == "Hz" => C::new(re.at(frequency), 0.0),
            _ => {
                return Err("circle inputs must be network waveforms with a frequency axis".into())
            }
        };
    }
    Ok(curve(circles::direct(op, ports, target, frequency)?))
}

pub(crate) fn rf_value<'a>(
    title: &str,
    inputs: impl Iterator<Item = &'a Signal>,
    op: &str,
    args: &[f64],
) -> Calc<'a> {
    let source: Vec<_> = inputs.collect();
    if circles::is_noise(op) || op.starts_with("nc_") {
        let reference = rf::references(title).unwrap_or([50.0; 2])[0];
        let data = circles::NoiseInputs::from_signals(source, reference)?;
        if circles::is_noise(op) {
            return Ok(curve(circles::noise(&data, op, args)?));
        }
        return Ok(family(
            circles::family(None, Some(&data), op, args)?,
            op,
            args,
        ));
    }
    let net = rf::channels_from_signals(title, source)?;
    if circles::is_family(op) {
        return Ok(family(
            circles::family(Some(&net), None, op, args)?,
            op,
            args,
        ));
    }
    let (r, i) = rf::evaluate(net.source, net.refs, net.columns, op, args)?;
    let real = Trace {
        x: net.axis.into(),
        y: r.into(),
        unit: "Hz",
    };
    if i.iter().all(|n| *n == 0.0) {
        return Ok(Value::Wave(real));
    }
    let imag = Trace {
        x: net.axis.into(),
        y: i.into(),
        unit: "Hz",
    };
    Ok(Value::ComplexWave(real, imag))
}
fn family<'a>(curves: Vec<circles::Curve>, op: &str, args: &[f64]) -> Value<'a> {
    let varying_target = op.ends_with("_gain");
    let [start, _, step] = args[args.len() - 3..] else {
        unreachable!()
    };
    let mut rows = Vec::with_capacity(curves.len());
    for (i, c) in curves.into_iter().enumerate() {
        let varying = start + i as f64 * step;
        let mut params = vec![(
            "frequency".into(),
            if varying_target { args[0] } else { varying },
        )];
        if args.len() == 4 {
            params.push(("dB".into(), if varying_target { varying } else { args[0] }));
        }
        rows.push((params, curve(c)));
    }
    Value::Family(rows)
}
