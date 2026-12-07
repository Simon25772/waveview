use super::{analog, complex, number, table::engineering, Dataset};
use std::sync::Arc;
fn ports(n: usize) -> Result<Vec<(usize, usize)>, String> {
    if !(1..=256).contains(&n) {
        return Err("Expected 1–256 transmission line conductors".into());
    }
    Ok((1..=n)
        .flat_map(|row| (1..=row).map(move |col| (row, col)))
        .collect())
}
pub(super) fn rlgc(src: &str) -> Result<Vec<Dataset>, String> {
    let mut words = src
        .lines()
        .map(|l| l.split('*').next().unwrap_or(""))
        .flat_map(|s| s.split(|c: char| c.is_ascii_whitespace() || ",;()[]{}".contains(c)))
        .filter(|s| !s.is_empty());
    let pairs = ports(
        words
            .next()
            .and_then(|s| s.parse().ok())
            .ok_or("Invalid RLGC conductor count")?,
    )?;
    let mut vals = words.map(number).collect::<Result<Vec<_>, _>>()?;
    if vals.len() % pairs.len() != 0 || !(2..=6).contains(&(vals.len() / pairs.len())) {
        return Err("Expected 2–6 full triangular RLGC matrices".into());
    }
    vals.resize(6 * pairs.len(), 0.);
    let mut signals = Vec::new();
    let axis = Arc::from([0.]);
    for (key, col) in ["Lo", "Co", "Ro", "Go", "Rs", "Gd"]
        .into_iter()
        .zip(vals.chunks_exact(pairs.len()))
    {
        for (&(a, b), &y) in pairs.iter().zip(col) {
            signals.push(analog(format!("{key}({a},{b})"), &axis, vec![y]))
        }
    }
    Ok(vec![Dataset {
        name: "HSPICE RLGC".into(),
        unit: "sample".into(),
        signals,
    }])
}
pub(super) fn wzo(src: &str) -> Result<Vec<Dataset>, String> {
    let mut title = "HSPICE W-element Z0";
    let mut models = Vec::<(String, String)>::new();
    for l in src.lines().map(str::trim).filter(|l| !l.is_empty()) {
        if l.starts_with('*') {
            if l.to_ascii_lowercase()
                .contains("characteristic impedance matrix")
            {
                if let Some((_, t)) = l.split_once('[') {
                    if let Some((n, _)) = t.split_once(']') {
                        title = n
                    }
                }
            }
        } else if let Some(cont) = l.strip_prefix('+') {
            let data = &mut models.last_mut().ok_or("Missing WZO model")?.1;
            data.push(' ');
            data.push_str(cont.trim());
        } else {
            let mut fields = l.split_ascii_whitespace();
            if !fields
                .next()
                .is_some_and(|s| s.eq_ignore_ascii_case(".model"))
                || fields.next().is_none()
                || !fields.next().is_some_and(|w| w.eq_ignore_ascii_case("SP"))
            {
                return Err("Unsupported WZO model declaration".into());
            }
            models.push((title.into(), fields.collect::<Vec<_>>().join(" ")));
        }
    }
    let mut out = Vec::new();
    for (title, model) in models {
        let clean = model.replace('=', " = ");
        let mut t = clean.split_ascii_whitespace();
        let mut n = 0usize;
        let mut symmetric = false;
        let count = loop {
            let key = t
                .next()
                .ok_or("Missing WZO DATA field")?
                .to_ascii_uppercase();
            if t.next() != Some("=") {
                return Err("Invalid WZO field".into());
            }
            let val = t.next().ok_or("Missing WZO field value")?;
            match key.as_str() {
                "N" => n = val.parse().map_err(|_| "Invalid WZO size")?,
                "MATRIX" => symmetric = val.eq_ignore_ascii_case("symmetric"),
                "DATA" => break val.parse::<usize>().map_err(|_| "Invalid WZO row count")?,
                _ => {}
            }
        };
        let pairs = ports(n)?;
        if count == 0 || !symmetric {
            return Err("Only symmetric WZO matrices are supported".into());
        }
        let width = 2 * pairs.len() + 1;
        let vals = t.map(engineering).collect::<Result<Vec<_>, _>>()?;
        if count.checked_mul(width) != Some(vals.len()) {
            return Err("Invalid WZO table dimensions".into());
        }
        let mut rows: Vec<_> = vals.chunks_exact(width).collect();
        rows.sort_by(|a, b| a[0].total_cmp(&b[0]));
        let x: Arc<[f64]> = rows.iter().map(|r| r[0]).collect::<Vec<_>>().into();
        if x.iter().any(|f| !f.is_finite() || *f < 0.) || x.windows(2).any(|v| v[0] >= v[1]) {
            return Err("Invalid WZO frequency axis".into());
        }
        let mut signals = Vec::new();
        for (j, (a, b)) in pairs.into_iter().enumerate() {
            let re = rows.iter().map(|r| r[1 + 2 * j]).collect();
            let im = rows.iter().map(|r| r[2 + 2 * j]).collect();
            signals.extend(complex(&format!("Z0({a},{b})"), &x, re, im));
        }
        out.push(Dataset {
            name: title,
            unit: "Hz".into(),
            signals,
        });
    }
    if out.is_empty() {
        return Err("No WZO model found".into());
    }
    Ok(out)
}
