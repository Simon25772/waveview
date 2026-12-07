use super::{analog, complex, Dataset, LogicSamples, Signal, Values};
use std::sync::Arc;
pub(super) fn bytes(data: &[u8], off: usize, n: usize) -> Result<&[u8], String> {
    data.get(off..)
        .and_then(|s| s.get(..n))
        .ok_or_else(|| "Truncated binary waveform".into())
}
pub(super) fn uint(d: &[u8], off: usize, w: usize, le: bool) -> Result<u64, String> {
    let s = bytes(d, off, w)?;
    let mut buf = [0; 8];
    if le {
        buf[..w].copy_from_slice(s);
        Ok(u64::from_le_bytes(buf))
    } else {
        buf[8 - w..].copy_from_slice(s);
        Ok(u64::from_be_bytes(buf))
    }
}
fn u32(d: &[u8], p: usize, le: bool) -> Result<usize, String> {
    Ok(uint(d, p, 4, le)? as usize)
}
fn f64_(d: &[u8], p: usize, le: bool) -> Result<f64, String> {
    Ok(f64::from_bits(uint(d, p, 8, le)?))
}
fn f32_(d: &[u8], p: usize, le: bool) -> Result<f64, String> {
    Ok(f32::from_bits(uint(d, p, 4, le)? as u32) as f64)
}
fn text(d: &[u8]) -> String {
    String::from_utf8_lossy(d.split(|v| *v == 0).next().unwrap_or(d))
        .trim()
        .to_string()
}
fn coords(t: f64, dt: f64, n: usize) -> Result<Arc<[f64]>, String> {
    if n == 0
        || !t.is_finite()
        || !dt.is_finite()
        || dt <= 0.
        || !(t + (n - 1) as f64 * dt).is_finite()
    {
        return Err("Invalid scope timing".into());
    }
    Ok((0..n)
        .map(|i| t + (i as f64) * dt)
        .collect::<Vec<_>>()
        .into())
}
fn digital(name: String, x: Arc<[f64]>, raw: &[u8]) -> Signal {
    let mut words = LogicSamples::default();
    let mut labels = std::collections::HashMap::new();
    for &v in raw {
        let s = labels.entry(v).or_insert_with(|| format!("{v:08b}"));
        words.push_str(s)
    }
    Signal {
        name,
        x,
        y: Values::Logic(words),
    }
}
pub(super) fn tek(d: &[u8], fallback: String) -> Result<Vec<Dataset>, String> {
    let le = match bytes(d, 0, 2)? {
        [15, 15] => true,
        [240, 240] => false,
        _ => return Err("Unsupported Tektronix WFM byte order".into()),
    };
    let ver = match bytes(d, 2, 8)? {
        b":WFM#001" => 1,
        b":WFM#002" => 2,
        b":WFM#003" => 3,
        _ => return Err("Unsupported Tektronix WFM version".into()),
    };
    let fix = 838 - if ver < 3 { 16 } else { 0 } - if ver == 1 { 2 } else { 0 };
    let mut offset = u32(d, 16, le)?;
    let frames = u32(d, 72, le)?;
    if u32(d, 114, le)? != 1 || u32(d, 118, le)? != 1 || u32(d, 78, le)? == 3 {
        return Err("Unsupported multidimensional Tektronix WFM".into());
    }
    let dtype = u32(d, 122, le)?;
    let a = 168 - if ver == 1 { 2 } else { 0 };
    let b = 488 - if ver < 3 { 8 } else { 0 } - if ver == 1 { 2 } else { 0 };
    let label = text(bytes(d, 40, 32)?);
    let name = if label.is_empty() { fallback } else { label };
    let fmt = u32(d, a + 72, le)?;
    let storage = u32(d, a + 76, le)?;
    let iq = dtype == 2 && storage == 1 && frames == 0;
    if !matches!(dtype, 2 | 6) || fmt > 7 || ver < 3 && fmt >= 6 || storage != 0 && !iq {
        return Err("Unsupported Tektronix WFM sample encoding".into());
    }
    let w = [2, 4, 4, 8, 4, 8, 1, 1][fmt];
    if d[15] != w as u8 || dtype == 6 && w != 1 {
        return Err("Invalid Tektronix sample width".into());
    }
    let dt = f64_(d, b, le)?;
    let t = f64_(d, b + 8, le)?;
    let unit = text(bytes(d, b + 20, 20)?);
    let scale = f64_(d, a, le)?;
    let bias = f64_(d, a + 8, le)?;
    if frames > (d.len().saturating_sub(fix)) / 54 || offset < fix + frames * 54 {
        return Err("Invalid Tektronix frame directory".into());
    }
    let mut out = Vec::new();
    for i in 0..=frames {
        let desc = if i == 0 {
            fix - 30
        } else {
            fix + frames * 24 + (i - 1) * 30
        };
        let bounds = [10, 14, 18, 22, 26]
            .map(|k| u32(d, desc + k, le))
            .into_iter()
            .collect::<Result<Vec<_>, _>>()?;
        let (start, stop, end) = (bounds[1], bounds[2], bounds[4]);
        if bounds.windows(2).any(|a| a[0] > a[1])
            || start >= stop
            || start % w != 0
            || stop % w != 0
        {
            return Err("Invalid Tektronix WFM curve bounds".into());
        }
        let frame = bytes(d, offset, end)?;
        let raw = &frame[start..stop];
        offset += end;
        let n = raw.len() / w;
        let x = coords(t, dt, if iq { n / 2 } else { n })?;
        let signals = if dtype == 6 {
            vec![digital(name.clone(), x, raw)]
        } else {
            if iq {
                let meta = &d[offset..d.len().min(offset + 65536)];
                if n % 2 != 0 || !meta.windows(18).any(|s| s == b"IQ_centerFrequency") {
                    return Err("Missing Tektronix I/Q metadata".into());
                }
            }
            let mut re = Vec::new();
            let mut im = Vec::new();
            for j in 0..n {
                let u = uint(raw, j * w, w, le)?;
                let v = match fmt {
                    0 => u as i16 as f64,
                    1 => u as i32 as f64,
                    2 | 3 | 6 => u as f64,
                    4 => f32::from_bits(u as u32) as f64,
                    5 => f64::from_bits(u),
                    _ => u as i8 as f64,
                } * scale
                    + bias;
                if iq && j % 2 == 1 {
                    im.push(v)
                } else {
                    re.push(v)
                }
            }
            if iq {
                complex(&name, &x, re, im)
            } else {
                vec![analog(name.clone(), &x, re)]
            }
        };
        out.push(Dataset {
            name: if frames > 0 {
                format!("Tektronix WFM · #{}", i + 1)
            } else {
                "Tektronix WFM".into()
            },
            unit: if unit.is_empty() {
                "sample".into()
            } else {
                unit.clone()
            },
            signals,
        });
    }
    Ok(out)
}
pub(super) fn keysight(d: &[u8]) -> Result<Vec<Dataset>, String> {
    if bytes(d, 0, 2)? != b"AG" {
        return Err("Unsupported Keysight BIN header".into());
    }
    let size = u32(d, 4, true)?;
    let n = u32(d, 8, true)?;
    if n == 0 || !(size == 0 || size == d.len() || size == d.len() - 12) {
        return Err("Invalid Keysight BIN file size".into());
    }
    let mut pos = 12;
    let mut out = Vec::<Dataset>::new();
    let mut keys = Vec::new();
    for i in 0..n {
        let h = bytes(d, pos, 128)?;
        let len = u32(h, 0, true)?;
        let full = bytes(d, pos, len)?;
        pos += len;
        let kind = u32(h, 4, true)?;
        let buffers = u32(h, 8, true)?;
        let count = u32(h, 12, true)?;
        if len < 128
            || !matches!(kind, 1 | 2 | 3 | 6)
            || !(1..=3).contains(&buffers)
            || count == 0
            || count > d.len()
        {
            return Err("Unsupported Keysight BIN waveform".into());
        }
        let segment = if len >= 140 { u32(full, 136, true)? } else { 0 };
        let name = text(bytes(h, 112, 16)?);
        let name = if name.is_empty() {
            format!("CH{}", i + 1)
        } else {
            name
        };
        let unit = match u32(h, 48, true)? {
            1 => "V",
            2 => "s",
            4 => "A",
            5 => "dB",
            6 => "Hz",
            _ => "sample",
        };
        let x = coords(f64_(h, 40, true)?, f64_(h, 32, true)?, count)?;
        let idx = if let Some(i) = keys.iter().position(|key| *key == (segment, unit)) {
            i
        } else {
            keys.push((segment, unit));
            out.push(Dataset {
                name: if segment == 0 {
                    "Keysight BIN".into()
                } else {
                    format!("Keysight BIN · {segment}")
                },
                unit: unit.into(),
                signals: vec![],
            });
            out.len() - 1
        };
        for _ in 0..buffers {
            let header = bytes(d, pos, 12)?;
            let len = u32(header, 0, true)?;
            let ty = uint(header, 4, 2, true)?;
            let w = uint(header, 6, 2, true)? as usize;
            let n = u32(header, 8, true)?;
            if len < 12
                || !matches!(ty, 1 | 2 | 3 | 6)
                || w != if ty == 6 { 1 } else { 4 }
                || count.checked_mul(w) != Some(n)
            {
                return Err("Invalid Keysight sample buffer".into());
            }
            bytes(d, pos, len)?;
            pos += len;
            let raw = bytes(d, pos, n)?;
            pos += n;
            let label = match ty {
                2 => format!("{name} · max"),
                3 => format!("{name} · min"),
                _ => name.clone(),
            };
            out[idx].signals.push(if ty == 6 {
                digital(label, x.clone(), raw)
            } else {
                analog(
                    label,
                    &x,
                    raw.chunks_exact(4)
                        .map(|b| f32::from_le_bytes(b.try_into().unwrap()) as f64)
                        .collect(),
                )
            });
        }
    }
    Ok(out)
}
pub(super) fn lecroy(d: &[u8], fallback: String) -> Result<Vec<Dataset>, String> {
    let off = d[..64.min(d.len())]
        .windows(8)
        .position(|w| w == b"WAVEDESC")
        .ok_or("Missing LeCroy WAVEDESC")?;
    let d = &d[off..];
    let h = bytes(d, 0, 346)?;
    let le = match &h[34..36] {
        [1, 0] => true,
        [0, 0] => false,
        _ => return Err("Invalid LeCroy byte order".into()),
    };
    if text(&h[16..32]) != "LECROY_2_3" {
        return Err("Unsupported LeCroy descriptor".into());
    }
    let ty = uint(h, 32, 2, le)? as usize;
    let lens = (0..10)
        .map(|i| u32(h, 36 + i * 4, le))
        .collect::<Result<Vec<_>, _>>()?;
    let n = u32(h, 116, le)?;
    let first = u32(h, 124, le)?;
    let last = u32(h, 128, le)?;
    let seq = u32(h, 140, le)?.max(1);
    let frames = u32(h, 144, le)?.max(1);
    let kind = uint(h, 316, 2, le)?;
    if ty > 1
        || lens[0] < 346
        || first > last
        || last >= n
        || n % frames != 0
        || n.checked_mul(ty + 1) != Some(lens[6])
        || lens[4] != 0
        || lens[7] != 0
        || !matches!(kind, 0 | 1 | 7)
    {
        return Err("Unsupported LeCroy trace layout".into());
    }
    let gain = f32_(h, 156, le)?;
    let bias = f32_(h, 160, le)?;
    let dt = f32_(h, 176, le)?;
    let t0 = f64_(h, 180, le)?;
    let trg = bytes(d, lens[..3].iter().sum(), lens[3])?;
    if frames > 1 && trg.len() != 16 * frames {
        return Err("Invalid LeCroy trigger table".into());
    }
    let raw = bytes(d, lens[..6].iter().sum(), lens[6])?;
    let label = text(&h[96..112]);
    let label = if label.is_empty() { fallback } else { label };
    let unit = text(&h[244..292]);
    let unit = match unit.to_ascii_uppercase().as_str() {
        "S" => "s",
        "HZ" => "Hz",
        "" => "sample",
        _ => unit.as_str(),
    };
    let mut out = Vec::new();
    for i in 0..frames {
        let base = i * (n / frames);
        let a = first.max(base);
        let b = (last + 1).min(base + n / frames);
        if b <= a {
            continue;
        }
        let t = if trg.len() == 16 * frames {
            f64_(trg, 16 * i + 8, le)?
        } else {
            t0
        };
        let x = coords(t + (a - base) as f64 * dt, dt, b - a)?;
        let mut y = Vec::with_capacity(b - a);
        for j in a..b {
            let v = if ty == 0 {
                raw[j] as i8 as f64
            } else {
                uint(raw, j * 2, 2, le)? as i16 as f64
            };
            y.push(v * gain - bias)
        }
        out.push(Dataset {
            name: if frames > 1 {
                format!("LeCroy TRC · #{}", seq + i)
            } else {
                "LeCroy TRC".into()
            },
            unit: unit.into(),
            signals: vec![analog(label.clone(), &x, y)],
        });
    }
    Ok(out)
}
