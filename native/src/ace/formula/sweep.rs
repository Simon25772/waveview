use super::{binary, function, number, Calc, Trace, Value};
pub(super) fn apply<'a>(
    op: &str,
    rows: Vec<(Vec<(String, f64)>, Value<'a>)>,
    args: Vec<Value<'a>>,
) -> Calc<'a> {
    if rows.is_empty() {
        return Err("empty sweep family".into());
    }
    match op {
        "sweepavg" | "sweepmin" | "sweepmax" if args.is_empty() => {
            let n = rows.len();
            let operator = match op {
                "sweepmin" => "min",
                "sweepmax" => "max",
                _ => "+",
            };
            let mut it = rows.into_iter().map(|(_, v)| v);
            let mut acc = it.next().unwrap();
            for v in it {
                acc = binary(operator, acc, v)?;
            }
            if op == "sweepavg" {
                acc = acc.map(|v| v / n as f64)?;
            }
            Ok(acc)
        }
        "trace" if args.len() == 1 => {
            let Value::Symbol(spec) = &args[0] else {
                return Err("trace needs a quoted parameter=value".into());
            };
            let mut requested = vec![];
            for item in spec.split(',') {
                let (key, v) = item
                    .trim()
                    .split_once('=')
                    .ok_or("expected parameter=value")?;
                requested.push((key.trim(), number(v)?));
            }
            rows.into_iter()
                .find(|(p, _)| {
                    requested.iter().all(|(k, v)| {
                        p.iter()
                            .any(|(name, n)| name == k && (*v - *n).abs() <= n.abs() * 1e-8)
                    })
                })
                .map(|(_, v)| v)
                .ok_or_else(|| "no matching sweep condition".into())
        }
        "parametric" | "swapsweep" => {
            let Some(Value::Symbol(key)) = args.first() else {
                return Err("sweep parameter name required".into());
            };
            let at = match (op, args.get(1)) {
                ("swapsweep", Some(Value::Real(x))) if args.len() == 2 => Some(*x),
                ("parametric", None) => None,
                _ => return Err("invalid sweep coordinate".into()),
            };
            let mut points = Vec::new();
            for (params, v) in rows {
                let x = params
                    .iter()
                    .find(|(k, _)| k == key)
                    .ok_or("sweep parameter not found")?
                    .1;
                let y =
                    match (at, v) {
                        (None, Value::Real(v)) => v,
                        (Some(t), Value::Wave(w)) => w.at(t),
                        _ => return Err(
                            "expected per-sweep scalars for parametric or waveforms for swapsweep"
                                .into(),
                        ),
                    };
                points.push((x, y));
            }
            points.sort_by(|a, b| a.0.total_cmp(&b.0));
            let (x, y): (Vec<_>, Vec<_>) = points.into_iter().unzip();
            Ok(Value::Wave(Trace {
                x: x.into(),
                y: y.into(),
                unit: "parameter",
            }))
        }
        _ => {
            let mut mapped = Vec::new();
            for (p, v) in rows {
                let mut a = vec![v];
                for v in &args {
                    a.push(match v {
                        Value::Family(f) => f
                            .iter()
                            .find(|(key, _)| *key == p)
                            .ok_or("sweep conditions differ")?
                            .1
                            .clone(),
                        v => v.clone(),
                    });
                }
                mapped.push((p, function(op, a)?));
            }
            Ok(Value::Family(mapped))
        }
    }
}
