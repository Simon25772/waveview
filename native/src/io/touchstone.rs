use super::*;

enum Section {
    Legacy,
    Header,
    Reference,
    Network,
    Noise,
    Info,
    End,
}

fn port_pairs(n: usize, shape: &str, order: &str) -> Vec<(usize, usize)> {
    if n == 2 && shape == "full" && order == "21_12" {
        return vec![(1, 1), (2, 1), (1, 2), (2, 2)];
    }
    (1..=n)
        .flat_map(|i| (1..=n).map(move |j| (i, j)))
        .filter(|(i, j)| match shape {
            "lower" => i >= j,
            "upper" => i <= j,
            _ => true,
        })
        .collect()
}
fn frequency(axis: &mut Vec<f64>, f: f64) -> Result<(), String> {
    if !f.is_finite() || f < 0. || axis.last().is_some_and(|last| f <= *last) {
        return Err("Touchstone frequencies must increase".into());
    }
    axis.push(f);
    Ok(())
}

pub(super) fn read(data: &str, ext: &str) -> Result<Vec<Dataset>, String> {
    let mut ports = ext
        .strip_prefix('s')
        .and_then(|s| s.strip_suffix('p'))
        .and_then(|s| s.parse::<usize>().ok())
        .unwrap_or(0);
    let mut section = Section::Legacy;
    let mut version2 = false;
    let mut factor = 1e9;
    let mut parameter = "S";
    let mut form = "MA";
    let mut impedance = 50.;
    let mut references = Vec::new();
    let mut shape = "full".to_string();
    let mut order = "21_12".to_string();
    let mut declared = None;
    let mut noise_count = None;
    let mut has_ports = false;
    let mut has_order = false;
    let mut pairs = Vec::new();
    let mut pending = Vec::<f64>::new();
    let mut columns = Vec::<(Vec<f64>, Vec<f64>)>::new();
    let mut axis = Vec::new();
    let mut noise_axis = Vec::new();
    let mut noise = vec![Vec::new(); 4];
    for line in data.lines() {
        let line = line.split('!').next().unwrap().trim();
        if line.is_empty() {
            continue;
        }
        if matches!(section, Section::Info) {
            if line.eq_ignore_ascii_case("[End Information]") {
                section = Section::Header
            }
            continue;
        }
        if let Some(s) = line.strip_prefix('#') {
            if !axis.is_empty() {
                return Err("Repeated Touchstone options after data".into());
            }
            let upper = s.to_ascii_uppercase();
            let mut fields = upper.split_ascii_whitespace();
            while let Some(token) = fields.next() {
                match token {
                    "HZ" => factor = 1.,
                    "KHZ" => factor = 1e3,
                    "MHZ" => factor = 1e6,
                    "GHZ" => factor = 1e9,
                    "RI" => form = "RI",
                    "MA" => form = "MA",
                    "DB" => form = "DB",
                    "S" => parameter = "S",
                    "Z" => parameter = "Z",
                    "Y" => parameter = "Y",
                    "H" => parameter = "H",
                    "G" => parameter = "G",
                    "R" => {
                        let values = fields.by_ref().map(number).collect::<Result<Vec<_>, _>>()?;
                        if values.is_empty() || values.iter().any(|x| !x.is_finite() || *x <= 0.) {
                            return Err("Invalid Touchstone reference impedance".into());
                        }
                        impedance = values[0];
                        if values.len() > 1 {
                            references = values
                        }
                    }
                    _ => return Err(format!("Unsupported Touchstone option {token}")),
                }
            }
            continue;
        }
        if let Some(keyword) = line.strip_prefix('[') {
            if !pending.is_empty() {
                return Err("Interrupted Touchstone record".into());
            }
            let (key, arg) = keyword
                .split_once(']')
                .ok_or("Malformed Touchstone keyword")?;
            let arg = arg.trim().to_ascii_lowercase();
            match key.to_ascii_lowercase().as_str() {
                "version" => {
                    if arg != "1.0" && arg != "2.0" {
                        return Err("Unsupported Touchstone version".into());
                    }
                    version2 = arg == "2.0";
                    section = Section::Header;
                }
                _ if !version2 => {
                    return Err("Touchstone 2.0 keyword outside version 2.0 header".into())
                }
                "number of ports" => {
                    ports = arg.parse().map_err(|_| "Invalid port count")?;
                    has_ports = true;
                }
                "number of frequencies" => {
                    declared = Some(
                        arg.parse::<usize>()
                            .map_err(|_| "Invalid frequency count")?,
                    )
                }
                "number of noise frequencies" => {
                    noise_count = Some(arg.parse::<usize>().map_err(|_| "Invalid noise count")?)
                }
                "two-port data order" => {
                    if arg != "21_12" && arg != "12_21" {
                        return Err("Invalid port order".into());
                    }
                    order = arg;
                    has_order = true;
                }
                "matrix format" => {
                    if !["full", "upper", "lower"].contains(&arg.as_str()) {
                        return Err("Unsupported matrix shape".into());
                    }
                    shape = arg;
                }
                "reference" => {
                    references = arg
                        .split_ascii_whitespace()
                        .map(number)
                        .collect::<Result<_, _>>()?;
                    section = Section::Reference;
                }
                "begin information" => section = Section::Info,
                "network data" => section = Section::Network,
                "noise data" => section = Section::Noise,
                "end" => section = Section::End,
                _ => return Err(format!("Unsupported Touchstone keyword: {key}")),
            }
            continue;
        }
        if !(1..=32).contains(&ports) {
            return Err("Touchstone requires 1–32 ports".into());
        }
        let values = line
            .split_ascii_whitespace()
            .map(number)
            .collect::<Result<Vec<_>, _>>()?;
        if values.iter().any(|v| !v.is_finite()) {
            return Err("Nonfinite Touchstone data".into());
        }
        match section {
            Section::Reference => {
                references.extend(values);
                continue;
            }
            Section::Header if has_ports && declared.is_some() => section = Section::Network,
            Section::Header | Section::End => {
                return Err("Unexpected data outside Touchstone network".into())
            }
            _ => {}
        }
        if pairs.is_empty() {
            pairs = port_pairs(ports, &shape, &order);
            columns = vec![(vec![], vec![]); pairs.len()]
        }
        if matches!(section, Section::Legacy)
            && ports == 2
            && pending.is_empty()
            && values.len() == 5
            && axis.last().is_some_and(|x| values[0] * factor <= *x)
        {
            section = Section::Noise;
        }
        let noisy = matches!(section, Section::Noise);
        let width = if noisy { 5 } else { 1 + 2 * pairs.len() };
        pending.extend(values);
        if pending.len() > width {
            return Err("Extra Touchstone data fields".into());
        }
        if pending.len() != width {
            continue;
        }
        if noisy {
            if ports != 2 || axis.is_empty() || pending[2] < 0. || pending[4] < 0. {
                return Err("Invalid two-port noise block".into());
            }
            frequency(&mut noise_axis, pending[0] * factor)?;
            for (i, col) in noise.iter_mut().enumerate() {
                col.push(pending[i + 1] * if i == 3 && !version2 { impedance } else { 1. })
            }
        } else {
            frequency(&mut axis, pending[0] * factor)?;
            for (i, ((re, im), &pair)) in columns.iter_mut().zip(&pairs).enumerate() {
                let a = pending[1 + 2 * i];
                let b = pending[2 + 2 * i];
                let (a, b) = if form == "RI" {
                    (a, b)
                } else {
                    let mag = if form == "DB" {
                        10_f64.powf(a / 20.)
                    } else {
                        a
                    };
                    if mag < 0. {
                        return Err("Negative Touchstone magnitude".into());
                    }
                    let (sin, cos) = b.to_radians().sin_cos();
                    (mag * cos, mag * sin)
                };
                let scale = if version2 {
                    1.
                } else {
                    match (parameter, pair) {
                        ("Z", _) | ("H", (1, 1)) | ("G", (2, 2)) => impedance,
                        ("Y", _) | ("H", (2, 2)) | ("G", (1, 1)) => 1. / impedance,
                        _ => 1.,
                    }
                };
                re.push(a * scale);
                im.push(b * scale);
            }
        }
        pending.clear();
    }
    if !pending.is_empty() || axis.is_empty() {
        return Err("Incomplete Touchstone samples".into());
    }
    if version2
        && (!has_ports
            || declared != Some(axis.len())
            || ports == 2 && !has_order
            || noise_count.unwrap_or(0) != noise_axis.len())
    {
        return Err("Inconsistent Touchstone declarations".into());
    }
    if references.is_empty() {
        references = vec![impedance; ports]
    }
    if references.len() != ports || references.iter().any(|v| !v.is_finite() || *v <= 0.) {
        return Err("Invalid port impedances".into());
    }
    let z = if references.iter().all(|r| *r == references[0]) {
        references[0].to_string()
    } else {
        references
            .iter()
            .map(ToString::to_string)
            .collect::<Vec<_>>()
            .join("/")
    };
    let x: Arc<[f64]> = axis.into();
    let mut signals = Vec::new();
    for ((i, j), (re, im)) in pairs.into_iter().zip(columns) {
        let db = re
            .iter()
            .zip(&im)
            .map(|(r, s)| 20. * r.hypot(*s).log10())
            .collect();
        let deg = re
            .iter()
            .zip(&im)
            .map(|(r, s)| s.atan2(*r).to_degrees())
            .collect();
        for (suffix, data) in [("dB", db), ("相位 °", deg), ("Re", re), ("Im", im)] {
            if shape != "full" && i != j {
                signals.push(analog(
                    format!("{parameter}({j},{i}) · {suffix}"),
                    &x,
                    data.clone(),
                ));
            }
            signals.push(analog(format!("{parameter}({i},{j}) · {suffix}"), &x, data));
        }
    }
    let mut out = vec![Dataset {
        name: format!("{parameter} 参数 · {z} Ω"),
        unit: "Hz".into(),
        signals,
    }];
    if !noise_axis.is_empty() {
        let x = noise_axis.into();
        let names = ["Fmin · dB", "Γopt · 幅值", "Γopt · 相位 °", "Rn · Ω"];
        let signals = names
            .into_iter()
            .zip(noise)
            .map(|(n, y)| analog(n.into(), &x, y))
            .collect();
        out.push(Dataset {
            name: format!("噪声参数 · {z} Ω"),
            unit: "Hz".into(),
            signals,
        });
    }
    Ok(out)
}
