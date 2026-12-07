use super::*;

const END: &[u8] = b"$&%#";

fn marker(data: &[u8]) -> Option<usize> {
    data.windows(END.len()).position(|w| w == END)
}
fn blocks(data: &[u8], little: bool) -> Result<Vec<&[u8]>, String> {
    let integer = |raw: &[u8]| {
        let b = raw.try_into().unwrap();
        if little {
            u32::from_le_bytes(b)
        } else {
            u32::from_be_bytes(b)
        }
    };
    let mut rest = data;
    let mut result = Vec::new();
    while !rest.is_empty() {
        if rest.len() < 20 || integer(&rest[..4]) != 4 || integer(&rest[8..12]) != 4 {
            return Err("Invalid HSPICE frame header".into());
        }
        let len = integer(&rest[12..16]) as usize;
        let end = 16usize
            .checked_add(len)
            .ok_or("Invalid HSPICE frame size")?;
        let tail = rest
            .get(end..)
            .filter(|tail| tail.len() >= 4)
            .ok_or("Truncated HSPICE frame")?;
        if integer(&tail[..4]) as usize != len {
            return Err("HSPICE frame length mismatch".into());
        }
        result.push(&rest[16..end]);
        rest = &tail[4..];
    }
    Ok(result)
}
struct Binary<'a> {
    blocks: std::vec::IntoIter<&'a [u8]>,
    current: &'a [u8],
    little: bool,
}
impl Binary<'_> {
    fn read(&mut self, bytes: usize) -> Result<Option<f64>, String> {
        let mut buffer = [0; 8];
        let mut offset = 0;
        while offset < bytes {
            if self.current.is_empty() {
                if let Some(next) = self.blocks.next() {
                    self.current = next;
                    continue;
                }
                if offset == 0 {
                    return Ok(None);
                }
                return Err("Truncated HSPICE number".into());
            }
            let n = (bytes - offset).min(self.current.len());
            let (part, next) = self.current.split_at(n);
            buffer[offset..offset + n].copy_from_slice(part);
            self.current = next;
            offset += n;
        }
        let value = if bytes == 4 {
            let b = buffer[..4].try_into().unwrap();
            (if self.little {
                f32::from_le_bytes(b)
            } else {
                f32::from_be_bytes(b)
            }) as f64
        } else if self.little {
            f64::from_le_bytes(buffer)
        } else {
            f64::from_be_bytes(buffer)
        };
        Ok(Some(value))
    }
}
enum Source<'a> {
    Binary(Binary<'a>),
    Ascii(&'a [u8]),
}
impl Source<'_> {
    fn read(&mut self, bytes: usize) -> Result<Option<f64>, String> {
        match self {
            Source::Binary(b) => b.read(bytes),
            Source::Ascii(rest) => {
                let pos = rest
                    .iter()
                    .position(|c| !c.is_ascii_whitespace())
                    .unwrap_or(rest.len());
                *rest = &rest[pos..];
                if rest.is_empty() {
                    return Ok(None);
                }
                let exp = rest
                    .iter()
                    .take(48)
                    .position(|c| b"EeDd".contains(c))
                    .ok_or("Malformed HSPICE ASCII number")?;
                let raw = rest.get(..exp + 4).ok_or("Truncated HSPICE exponent")?;
                if !matches!(raw[exp + 1], b'+' | b'-')
                    || !raw[exp + 2..].iter().all(u8::is_ascii_digit)
                {
                    return Err("Malformed HSPICE exponent".into());
                }
                let value = number(text(raw)?)?;
                *rest = &rest[exp + 4..];
                Ok(Some(value))
            }
        }
    }
    fn required(&mut self, bytes: usize) -> Result<f64, String> {
        self.read(bytes)?
            .ok_or_else(|| "Truncated HSPICE data".into())
    }
}

pub(super) fn read(data: &[u8], extension: &str) -> Result<Vec<Dataset>, String> {
    let little = data.starts_with(&[4, 0, 0, 0]);
    let (header, mut source) = if little || data.starts_with(&[0, 0, 0, 4]) {
        let mut iter = blocks(data, little)?.into_iter();
        let mut header = Vec::new();
        loop {
            let start = header.len().saturating_sub(END.len() - 1);
            header.extend(iter.next().ok_or("Missing HSPICE header marker")?);
            if let Some(i) = marker(&header[start..]) {
                header.truncate(start + i);
                break;
            }
        }
        (
            header,
            Source::Binary(Binary {
                blocks: iter,
                current: &[],
                little,
            }),
        )
    } else {
        let i = marker(data).ok_or("Missing HSPICE header marker")?;
        (
            data[..i]
                .iter()
                .copied()
                .filter(|b| !matches!(*b, b'\r' | b'\n'))
                .collect(),
            Source::Ascii(&data[i + END.len()..]),
        )
    };
    let field = |a, b| -> Result<usize, String> {
        text(header.get(a..b).ok_or("Truncated HSPICE header")?)?
            .trim()
            .parse()
            .map_err(|_| "Malformed HSPICE header dimensions".into())
    };
    let n = field(0, 4)? + field(4, 8)?;
    let p = field(8, 12)?;
    let version = field(16, 24)?;
    if !matches!(version, 9601 | 2001 | 2013) || n < 2 {
        return Err("Unsupported HSPICE POST layout".into());
    }
    let s = String::from_utf8_lossy(&header);
    let tokens: Vec<_> = s.split_ascii_whitespace().collect();
    let begin = tokens
        .len()
        .checked_sub(2 * n + p)
        .ok_or("Missing HSPICE variable declarations")?;
    let codes = tokens[begin..begin + n]
        .iter()
        .map(|s| s.parse::<i32>().map_err(|_| "Bad HSPICE variable type"))
        .collect::<Result<Vec<_>, _>>()?;
    let names: Vec<_> = tokens[begin + n..]
        .iter()
        .map(|s| {
            let extra = s
                .matches('(')
                .count()
                .saturating_sub(s.matches(')').count());
            format!("{s}{}", ")".repeat(extra))
        })
        .collect();
    let mut parameters = &names[n..];
    if extension == "hb" && parameters.first().is_some_and(|s| s == "sweep") {
        parameters = &parameters[1..]
    }
    let ac = extension == "ac"
        || matches!(
            names[0].to_ascii_uppercase().as_str(),
            "FREQ" | "FREQUENCY" | "HERTZ"
        );
    let (caption, unit) = if ac {
        ("AC Analysis", "Hz")
    } else if extension == "tr" || names[0].eq_ignore_ascii_case("TIME") {
        ("Transient Analysis", "s")
    } else {
        ("DC Sweep", names[0].as_str())
    };
    let coord = if version == 9601 { 4 } else { 8 };
    let val = if version == 2001 { 8 } else { 4 };
    let mut out = Vec::new();
    while let Some(start) = source.read(if parameters.is_empty() { coord } else { val })? {
        let mut name = caption.to_string();
        let mut x = start;
        if !parameters.is_empty() {
            let mut args = Vec::new();
            for (j, parm) in parameters.iter().enumerate() {
                let v = if j == 0 { start } else { source.required(val)? };
                if !v.is_finite() {
                    return Err("Invalid sweep parameter".into());
                }
                args.push(format!("{parm}={v}"));
            }
            name.push_str(" · ");
            name.push_str(&args.join(", "));
            x = source.required(coord)?;
        }
        let mut axis = Vec::new();
        let mut cols = vec![(Vec::new(), Vec::new()); n - 1];
        while (x - 1e30).abs() > 1e24 || !x.is_finite() {
            if !x.is_finite() {
                return Err("Nonfinite HSPICE coordinate".into());
            }
            axis.push(x);
            for (j, (real, imag)) in cols.iter_mut().enumerate() {
                real.push(source.required(val)?);
                if ac && codes[j + 1] % 7 == 1 {
                    imag.push(source.required(val)?)
                }
            }
            x = source.required(coord)?;
        }
        if axis.is_empty() {
            return Err("Empty HSPICE sweep".into());
        }
        if axis.windows(2).any(|v| v[0] > v[1]) {
            let mut order: Vec<_> = (0..axis.len()).collect();
            order.sort_by(|&a, &b| axis[a].total_cmp(&axis[b]));
            let reorder = |v: &[f64]| order.iter().map(|&i| v[i]).collect();
            axis = reorder(&axis);
            for (real, imag) in &mut cols {
                *real = reorder(real);
                if !imag.is_empty() {
                    *imag = reorder(imag)
                }
            }
        }
        let axis = Arc::from(axis);
        let mut signals = Vec::new();
        for (label, (real, imag)) in names[1..n].iter().zip(cols) {
            if imag.is_empty() {
                signals.push(analog(label.clone(), &axis, real))
            } else {
                signals.extend(complex(label, &axis, real, imag))
            }
        }
        out.push(Dataset {
            name,
            unit: unit.into(),
            signals,
        });
    }
    if out.is_empty() {
        return Err("No HSPICE sweeps".into());
    }
    if out.len() > 1 && parameters.is_empty() {
        for (i, d) in out.iter_mut().enumerate() {
            d.name.push_str(&format!(" · #{}", i + 1))
        }
    }
    Ok(out)
}
