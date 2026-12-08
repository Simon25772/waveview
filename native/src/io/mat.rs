use super::{
    analog,
    scope::{bytes, uint},
    Dataset, LogicSamples, Signal, Values,
};
use serde::Deserialize;
use std::{collections::HashSet, io::Write, sync::Arc};
struct Matrix {
    name: String,
    r: usize,
    c: usize,
    re: Vec<f64>,
    im: Option<Vec<f64>>,
}
fn axis(raw: Vec<f64>) -> Result<Arc<[f64]>, String> {
    if raw.is_empty() || raw.iter().any(|v| !v.is_finite()) || raw.windows(2).any(|v| v[0] > v[1]) {
        Err("Invalid MAT waveform axis".into())
    } else {
        Ok(raw.into())
    }
}
fn matrices(d: &[u8]) -> Result<Vec<Matrix>, String> {
    let mut p = 0;
    let mut out = Vec::new();
    let mut names = HashSet::new();
    while p < d.len() {
        let h = bytes(d, p, 20)?;
        p += 20;
        let le = uint(h, 0, 4, true)? <= 52;
        let head = (0..5)
            .map(|i| uint(h, i * 4, 4, le).map(|n| n as usize))
            .collect::<Result<Vec<_>, _>>()?;
        let (kind, r, c, imag, len) = (head[0], head[1], head[2], head[3], head[4]);
        let prec = (kind % 1000) / 10;
        let mat = kind % 10;
        if kind / 1000 != usize::from(!le)
            || prec > 5
            || mat > 1
            || r > i32::MAX as usize
            || c == 0
            || c > i32::MAX as usize
            || imag > 1
            || !(2..=1024).contains(&len)
        {
            return Err("Expected MATLAB Level 4 IEEE dense numeric matrices".into());
        }
        let label = bytes(d, p, len)?;
        p += len;
        if label.last() != Some(&0) || !label[..len - 1].is_ascii() {
            return Err("Invalid MAT variable name".into());
        }
        let name = std::str::from_utf8(&label[..len - 1])
            .map_err(|e| e.to_string())?
            .to_owned();
        let count = r.checked_mul(c).ok_or("MAT dimensions overflow")?;
        let w = [8, 4, 4, 2, 2, 1][prec];
        let size = count
            .checked_mul(w)
            .and_then(|n| n.checked_mul(1 + imag))
            .ok_or("MAT dimensions overflow")?;
        let body = bytes(d, p, size)?;
        p += size;
        if mat == 1 {
            continue;
        }
        if !names.insert(name.clone()) {
            return Err("Duplicate MAT variable name".into());
        }
        let decode = |plane: usize| -> Result<Vec<f64>, String> {
            (0..count)
                .map(|i| {
                    let u = uint(body, (plane * count + i) * w, w, le)?;
                    Ok(match prec {
                        0 => f64::from_bits(u),
                        1 => f32::from_bits(u as u32) as f64,
                        2 => u as i32 as f64,
                        3 => u as i16 as f64,
                        _ => u as f64,
                    })
                })
                .collect()
        };
        out.push(Matrix {
            name,
            r,
            c,
            re: decode(0)?,
            im: if imag == 1 { Some(decode(1)?) } else { None },
        });
    }
    Ok(out)
}
fn project(
    name: &str,
    x: &Arc<[f64]>,
    re: Vec<f64>,
    im: Option<Vec<f64>>,
    signals: &mut Vec<Signal>,
) {
    if let Some(v) = im {
        signals.push(analog(format!("{name} · Re"), x, re));
        signals.push(analog(format!("{name} · Im"), x, v))
    } else {
        signals.push(analog(name.into(), x, re))
    }
}
#[derive(Deserialize)]
struct Metadata {
    format: String,
    version: usize,
    unit: String,
    start: f64,
    end: f64,
    signals: Vec<(String, String, String)>,
}
pub(super) fn read(d: &[u8]) -> Result<Vec<Dataset>, String> {
    let mut mats = matrices(d)?;
    if let Some(i) = mats.iter().position(|m| m.name == "waveform_info") {
        let meta = mats.remove(i);
        if meta.r.min(meta.c) != 1
            || meta.im.is_some()
            || meta.re.iter().any(|v| *v != (*v as u8) as f64)
        {
            return Err("Invalid Waveform Studio MAT metadata".into());
        }
        let raw: Vec<u8> = meta.re.into_iter().map(|v| v as u8).collect();
        let spec: Metadata = serde_json::from_slice(&raw).map_err(|e| e.to_string())?;
        if spec.format != "waveform-studio"
            || spec.version != 1
            || !spec.start.is_finite()
            || !spec.end.is_finite()
            || spec.start > spec.end
            || spec.signals.is_empty()
        {
            return Err("Invalid Waveform Studio MAT metadata".into());
        }
        let mut signals = Vec::new();
        for (key, name, kind) in spec.signals {
            let m = mats
                .iter()
                .find(|m| m.name == key)
                .ok_or("MAT signal matrix missing")?;
            if m.im.is_some() || m.c < 2 || kind != "bus" && m.c != 2 {
                return Err("Invalid MAT signal columns".into());
            }
            let x = if m.r == 0 {
                Arc::from([])
            } else {
                axis(m.re[..m.r].to_vec())?
            };
            if x.first().is_some_and(|v| *v < spec.start) || x.last().is_some_and(|v| *v > spec.end)
            {
                return Err("MAT axis outside saved bounds".into());
            }
            let y = match kind.as_str() {
                "analog" => Values::analog(m.re[m.r..].to_vec()),
                "digital" | "bus" => {
                    let mut bits = LogicSamples::default();
                    for j in 0..m.r {
                        let mut word = String::new();
                        for k in 1..m.c {
                            word.push(match m.re[k * m.r + j] {
                                0. => '0',
                                1. => '1',
                                2. => 'x',
                                3. => 'z',
                                _ => return Err("Invalid MAT logic value".into()),
                            })
                        }
                        bits.push(word);
                    }
                    Values::Logic(bits)
                }
                _ => return Err("Unsupported MAT signal type".into()),
            };
            signals.push(Signal { name, x, y });
        }
        return Ok(vec![Dataset {
            name: "MAT".into(),
            unit: spec.unit,
            signals,
        }]);
    }
    if let Some(i) = mats.iter().position(|m| {
        m.r.min(m.c) == 1
            && m.im.is_none()
            && matches!(
                m.name.to_ascii_lowercase().as_str(),
                "time" | "t" | "f" | "freq" | "frequency" | "x"
            )
    }) {
        let coord = mats.remove(i);
        let x = axis(coord.re)?;
        let mut signals = Vec::new();
        for m in mats {
            let transposed = if m.r == x.len() {
                false
            } else if m.c == x.len() {
                true
            } else {
                continue;
            };
            let n = if transposed { m.r } else { m.c };
            for j in 0..n {
                let label = if n == 1 {
                    m.name.clone()
                } else {
                    format!("{}[{}]", m.name, j + 1)
                };
                let col = |v: &[f64]| {
                    if transposed {
                        v.iter().skip(j).step_by(m.r).copied().collect()
                    } else {
                        v[j * m.r..(j + 1) * m.r].to_vec()
                    }
                };
                project(
                    &label,
                    &x,
                    col(&m.re),
                    m.im.as_deref().map(col),
                    &mut signals,
                );
            }
        }
        if signals.is_empty() {
            return Err("No MAT signals match the coordinate axis".into());
        }
        let unit = match coord.name.to_ascii_lowercase().as_str() {
            "time" | "t" => "s",
            "x" => "x",
            _ => "Hz",
        };
        return Ok(vec![Dataset {
            name: coord.name,
            unit: unit.into(),
            signals,
        }]);
    }
    let mut out = Vec::new();
    for m in mats {
        if m.r == 0 {
            continue;
        }
        let mut signals = Vec::new();
        let unit;
        if m.r.min(m.c) == 1 {
            unit = "index";
            let x: Arc<[f64]> = (0..m.re.len()).map(|i| i as f64).collect::<Vec<_>>().into();
            project(&m.name, &x, m.re, m.im, &mut signals)
        } else {
            unit = "x";
            let x = axis(m.re[..m.r].to_vec())?;
            if m.im
                .as_ref()
                .is_some_and(|p| p[..m.r].iter().any(|v| *v != 0.))
            {
                return Err("Complex MAT axis".into());
            }
            for j in 1..m.c {
                let label = if m.c == 2 {
                    m.name.clone()
                } else {
                    format!("{}[{}]", m.name, j + 1)
                };
                let a = j * m.r;
                let b = a + m.r;
                project(
                    &label,
                    &x,
                    m.re[a..b].to_vec(),
                    m.im.as_ref().map(|v| v[a..b].to_vec()),
                    &mut signals,
                );
            }
        }
        out.push(Dataset {
            name: m.name,
            unit: unit.into(),
            signals,
        })
    }
    if out.is_empty() {
        return Err("No numeric MAT matrices".into());
    }
    Ok(out)
}
fn header(w: &mut impl Write, name: &str, n: usize, cols: usize, ty: i32) -> std::io::Result<()> {
    for v in [
        ty,
        i32::try_from(n).map_err(std::io::Error::other)?,
        i32::try_from(cols).map_err(std::io::Error::other)?,
        0,
        (name.len() + 1) as i32,
    ] {
        w.write_all(&v.to_le_bytes())?
    }
    w.write_all(name.as_bytes())?;
    w.write_all(&[0])
}
pub fn write_mat(mut out: impl Write, data: &Dataset, selected: &[usize]) -> std::io::Result<()> {
    use std::io::{Error, ErrorKind};
    let bad = |reason: &str| Error::new(ErrorKind::InvalidData, reason.to_owned());
    if selected.is_empty() {
        return Err(bad("No MAT signals selected"));
    }
    let (mut start, mut end) = (f64::INFINITY, f64::NEG_INFINITY);
    let mut metadata = Vec::new();
    for (i, &id) in selected.iter().enumerate() {
        let s = data
            .signals
            .get(id)
            .ok_or_else(|| bad("Unknown MAT signal"))?;
        let key: String = format!(
            "s{}_{}",
            i + 1,
            s.name
                .chars()
                .map(|c| if c.is_ascii_alphanumeric() || c == '_' {
                    c
                } else {
                    '_'
                })
                .collect::<String>()
        )
        .chars()
        .take(63)
        .collect();
        if let (Some(&a), Some(&b)) = (s.x.first(), s.x.last()) {
            start = start.min(a);
            end = end.max(b)
        }
        let (kind, width, n) = match &s.y {
            Values::Analog(v) => ("analog", 1, v.len()),
            Values::Logic(v) => {
                let width = v.max_width();
                (if width == 1 { "digital" } else { "bus" }, width, v.len())
            }
        };
        if n != s.x.len() {
            return Err(bad("Inconsistent MAT waveform length"));
        }
        header(&mut out, &key, n, 1 + width, 0)?;
        for t in s.x.iter() {
            out.write_all(&t.to_le_bytes())?
        }
        match &s.y {
            Values::Analog(v) => {
                for y in v.iter() {
                    out.write_all(&y.to_le_bytes())?
                }
            }
            Values::Logic(v) => {
                for bit in 0..width {
                    for value in v.iter() {
                        let pad = width - value.len();
                        let c = if bit < pad {
                            value
                                .as_bytes()
                                .first()
                                .copied()
                                .filter(|b| b"xz".contains(b))
                                .unwrap_or(b'0')
                        } else {
                            value.as_bytes()[bit - pad]
                        };
                        let num = b"01xz"
                            .iter()
                            .position(|v| *v == c)
                            .ok_or_else(|| bad("Unsupported MAT logic word"))?
                            as f64;
                        out.write_all(&num.to_le_bytes())?;
                    }
                }
            }
        }
        metadata.push((key, &s.name, kind));
    }
    if !start.is_finite() {
        start = 0.;
        end = 0.;
    }
    let json=serde_json::to_vec(&serde_json::json!({"format":"waveform-studio","version":1,"start":start,"end":end,"unit":data.unit,"signals":metadata})).map_err(Error::other)?;
    header(&mut out, "waveform_info", json.len(), 1, 50)?;
    out.write_all(&json)
}
