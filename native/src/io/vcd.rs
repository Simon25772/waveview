use super::*;
use std::collections::HashMap;

struct Column {
    x: Vec<f64>,
    y: Values,
    bits: usize,
}

pub(super) fn read(data: &str, name: String) -> Result<Vec<Dataset>, String> {
    let mut tok = data.split_ascii_whitespace();
    let mut scopes = Vec::new();
    let mut declared = false;
    let mut codes = HashMap::new();
    let mut columns = Vec::<Column>::new();
    let mut aliases = Vec::<(String, usize)>::new();
    let mut unit = "ticks";
    let mut tick = 0_u64;
    let mut scale = 1.;
    while let Some(t) = tok.next() {
        if t.starts_with('$') {
            if matches!(
                t,
                "$dumpvars" | "$dumpall" | "$dumpon" | "$dumpoff" | "$end"
            ) {
                continue;
            }
            let mut args = Vec::new();
            loop {
                let a = tok
                    .next()
                    .ok_or_else(|| format!("Missing $end after {t}"))?;
                if a == "$end" {
                    break;
                }
                if matches!(t, "$scope" | "$var" | "$timescale") {
                    args.push(a)
                }
            }
            match t {
                "$scope" => scopes.push(*args.get(1).ok_or("Malformed VCD scope")?),
                "$upscope" => {
                    scopes.pop().ok_or("Unbalanced VCD $upscope")?;
                }
                "$timescale" => {
                    let s = args.concat();
                    let i = s
                        .find(|c: char| !c.is_ascii_digit())
                        .ok_or("Missing VCD time unit")?;
                    scale = match &s[..i] {
                        "1" => 1.,
                        "10" => 10.,
                        "100" => 100.,
                        _ => return Err("Unsupported VCD timescale".into()),
                    };
                    unit = match &s[i..] {
                        "s" => "s",
                        "ms" => "ms",
                        "us" => "us",
                        "ns" => "ns",
                        "ps" => "ps",
                        "fs" => "fs",
                        _ => return Err("Unknown VCD time unit".into()),
                    };
                }
                "$var" => {
                    if args.len() < 4 {
                        return Err("Malformed VCD variable".into());
                    }
                    let width = args[1]
                        .parse::<usize>()
                        .map_err(|_| "Invalid VCD signal width")?;
                    if !(1..=1_000_000).contains(&width) {
                        return Err("Invalid VCD signal width".into());
                    }
                    let real = matches!(args[0], "real" | "realtime" | "shortreal");
                    let idx = *codes.entry(args[2]).or_insert_with(|| {
                        let idx = columns.len();
                        columns.push(Column {
                            x: Vec::new(),
                            y: if real {
                                Values::analog(vec![])
                            } else {
                                Values::Logic(LogicSamples::default())
                            },
                            bits: width,
                        });
                        idx
                    });
                    if columns[idx].bits != width
                        || matches!(columns[idx].y, Values::Analog(_)) != real
                    {
                        return Err("Conflicting VCD variable aliases".into());
                    }
                    let mut label = scopes.join(".");
                    if !label.is_empty() {
                        label.push('.')
                    }
                    for part in &args[3..] {
                        label.push_str(part)
                    }
                    aliases.push((label, idx));
                }
                "$enddefinitions" => declared = true,
                _ => {}
            }
            continue;
        }
        if let Some(s) = t.strip_prefix('#') {
            let n = s.parse::<u64>().map_err(|_| "Invalid VCD time")?;
            if n < tick {
                return Err("VCD times must be nondecreasing".into());
            }
            tick = n;
            continue;
        }
        if !declared {
            continue;
        }
        let prefix = t.as_bytes()[0].to_ascii_lowercase();
        let (code, value) = match prefix {
            b'0' | b'1' | b'x' | b'z' => (&t[1..], &t[..1]),
            b'b' | b'r' => (tok.next().ok_or("Missing VCD identifier")?, &t[1..]),
            _ => return Err(format!("Unsupported VCD change: {t}")),
        };
        let Some(&index) = codes.get(code) else {
            continue;
        };
        let col = &mut columns[index];
        match &mut col.y {
            Values::Analog(y) => Arc::make_mut(y).push(if prefix == b'r' {
                number(value)?
            } else {
                f64::NAN
            }),
            Values::Logic(y) => {
                if value.is_empty()
                    || !value.bytes().all(|b| b"01xXzZ".contains(&b))
                    || value.len() > col.bits
                {
                    return Err("Invalid VCD bit vector".into());
                }
                if value.len() == col.bits && !value.contains(['X', 'Z']) {
                    y.push_str(value);
                    col.x.push(tick as f64 * scale);
                    continue;
                }
                let mut bits = String::with_capacity(col.bits);
                let pad = match value.as_bytes()[0].to_ascii_lowercase() {
                    b'x' => 'x',
                    b'z' => 'z',
                    _ => '0',
                };
                for _ in value.len()..col.bits {
                    bits.push(pad)
                }
                bits.extend(value.bytes().map(|b| b.to_ascii_lowercase() as char));
                y.push(bits);
            }
        }
        col.x.push(tick as f64 * scale);
    }
    if !declared || aliases.is_empty() {
        return Err("Missing VCD declarations".into());
    }
    let mut sources: Vec<Option<(Arc<[f64]>, Values)>> = columns
        .into_iter()
        .map(|c| Some((c.x.into(), c.y)))
        .collect();
    let mut remaining = vec![0; sources.len()];
    for (_, i) in &aliases {
        remaining[*i] += 1
    }
    let signals = aliases
        .into_iter()
        .map(|(name, i)| {
            remaining[i] -= 1;
            let (x, y) = if remaining[i] == 0 {
                sources[i].take().unwrap()
            } else {
                sources[i].as_ref().unwrap().clone()
            };
            Signal { name, x, y }
        })
        .collect();
    Ok(vec![Dataset {
        name,
        unit: unit.into(),
        signals,
    }])
}
