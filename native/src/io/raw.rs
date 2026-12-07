use super::*;
use std::borrow::Cow;

struct Cursor<'a> {
    data: &'a [u8],
    pos: usize,
    wide: bool,
}
impl<'a> Cursor<'a> {
    fn line(&mut self) -> Result<Option<Cow<'a, str>>, String> {
        if self.pos == self.data.len() {
            return Ok(None);
        }
        let start = self.pos;
        if self.wide {
            let mut units = Vec::new();
            while self.pos < self.data.len() {
                let pair = self
                    .data
                    .get(self.pos..self.pos + 2)
                    .ok_or("Truncated UTF-16 RAW header")?;
                self.pos += 2;
                let ch = u16::from_le_bytes([pair[0], pair[1]]);
                if ch == 10 {
                    break;
                }
                units.push(ch);
            }
            String::from_utf16(&units)
                .map(|s| Some(Cow::Owned(s)))
                .map_err(|_| "Malformed UTF-16 RAW header".into())
        } else {
            let end = self.data[start..]
                .iter()
                .position(|&b| b == b'\n')
                .map_or(self.data.len(), |k| start + k);
            self.pos = (end + 1).min(self.data.len());
            Ok(Some(Cow::Borrowed(text(&self.data[start..end])?)))
        }
    }
    fn at_boundary(&self, n: usize) -> bool {
        let Some(rest) = self.data.get(n..) else {
            return false;
        };
        if rest.is_empty() {
            return true;
        }
        if self.wide {
            let mut bytes = rest
                .chunks_exact(2)
                .take(64)
                .map(|p| u16::from_le_bytes([p[0], p[1]]));
            let header = String::from_utf16_lossy(&bytes.by_ref().collect::<Vec<_>>());
            header
                .trim_start()
                .to_ascii_lowercase()
                .starts_with("title:")
                || rest.len() <= 128 && header.trim().is_empty()
        } else {
            let next = rest
                .iter()
                .position(|b| !b.is_ascii_whitespace())
                .unwrap_or(rest.len());
            next == rest.len()
                || rest
                    .get(next..next + 6)
                    .is_some_and(|s| s.eq_ignore_ascii_case(b"title:"))
        }
    }
}

#[derive(Default)]
struct Header {
    title: String,
    command: String,
    flags: String,
    vars: Vec<(String, String)>,
    width: usize,
    points: usize,
}
enum Mode {
    Ascii,
    Binary,
}
fn header(r: &mut Cursor) -> Result<Option<(Header, Mode)>, String> {
    let mut h = Header::default();
    let mut declaring = false;
    let mut started = false;
    while let Some(line) = r.line()? {
        let mut line = line.trim();
        if line.is_empty() {
            continue;
        }
        started = true;
        if let Some((key, v)) = line.split_once(':') {
            let v = v.trim();
            match key.trim().to_ascii_lowercase().as_str() {
                "binary" => return Ok(Some((h, Mode::Binary))),
                "values" => return Ok(Some((h, Mode::Ascii))),
                "variables" => {
                    declaring = true;
                    line = v;
                    if line.is_empty() {
                        continue;
                    }
                }
                "plotname" => {
                    h.title = v.to_owned();
                    continue;
                }
                "command" => {
                    h.command = v.to_ascii_lowercase();
                    continue;
                }
                "flags" => {
                    h.flags = v.to_ascii_lowercase();
                    continue;
                }
                "no. points" => {
                    h.points = v.parse().map_err(|_| "Invalid RAW point count")?;
                    continue;
                }
                "no. variables" => {
                    h.width = v.parse().map_err(|_| "Invalid RAW variable count")?;
                    continue;
                }
                _ if !declaring => continue,
                _ => {}
            }
        }
        if !declaring {
            return Err("Invalid RAW header field".into());
        }
        let mut fields = line.split_ascii_whitespace();
        if fields.next().and_then(|v| v.parse::<usize>().ok()) != Some(h.vars.len()) {
            return Err("Inconsistent RAW variable index".into());
        }
        let name = fields.next().ok_or("Unnamed RAW variable")?;
        let kind = fields.next().ok_or("RAW variable without type")?;
        h.vars.push((name.to_string(), kind.to_ascii_lowercase()));
    }
    if started {
        Err("Missing RAW data section".into())
    } else {
        Ok(None)
    }
}

#[derive(Default)]
struct Col {
    re: Vec<f64>,
    im: Vec<f64>,
}
fn decode_pair(buf: &[u8], size: usize) -> (f64, f64) {
    match size {
        4 => (f32::from_le_bytes(buf[..4].try_into().unwrap()) as f64, 0.),
        8 => (f64::from_le_bytes(buf[..8].try_into().unwrap()), 0.),
        16 => (
            f64::from_le_bytes(buf[..8].try_into().unwrap()),
            f64::from_le_bytes(buf[8..16].try_into().unwrap()),
        ),
        _ => unreachable!(),
    }
}
fn binary(r: &mut Cursor, h: &Header, cols: &mut [Col], cx: bool, lt: bool) -> Result<(), String> {
    let mixed = if cx || h.flags.contains("double") {
        [false, false]
    } else {
        [lt, !lt]
    };
    for mixed_width in mixed {
        let widths: Vec<usize> = (0..h.width)
            .map(|i| {
                if cx {
                    16
                } else if i > 0 && mixed_width {
                    4
                } else {
                    8
                }
            })
            .collect();
        let stride = widths.iter().sum::<usize>();
        let Some(size) = stride.checked_mul(h.points) else {
            return Err("RAW dimensions overflow".into());
        };
        let Some(end) = size.checked_add(r.pos) else {
            return Err("RAW dimensions overflow".into());
        };
        if end > r.data.len() {
            continue;
        }
        let padding = lt && r.data.len() - end <= stride && r.data[end..].iter().all(|b| *b == 0);
        if !padding && !r.at_boundary(end) {
            continue;
        }
        let body = &r.data[r.pos..end];
        if h.flags.contains("fastaccess") {
            let mut offset = 0;
            for (col, width) in cols.iter_mut().zip(widths) {
                let length = h.points * width;
                for chunk in body[offset..offset + length].chunks_exact(width) {
                    let (a, b) = decode_pair(chunk, width);
                    col.re.push(a);
                    if cx {
                        col.im.push(b)
                    }
                }
                offset += length;
            }
        } else {
            for row in body.chunks_exact(stride) {
                let mut offset = 0;
                for (col, &width) in cols.iter_mut().zip(&widths) {
                    let (a, b) = decode_pair(&row[offset..], width);
                    col.re.push(a);
                    if cx {
                        col.im.push(b)
                    }
                    offset += width;
                }
            }
        }
        r.pos = if padding { r.data.len() } else { end };
        return Ok(());
    }
    Err("Unsupported or truncated binary RAW layout".into())
}

fn ascii(r: &mut Cursor, h: &Header, cols: &mut [Col], cx: bool) -> Result<(), String> {
    let mut i = 0;
    let mut slot = 0;
    while i < h.points {
        let line = r.line()?.ok_or("Truncated ASCII RAW data")?;
        // Some exporters insert whitespace before or after the comma of a complex pair.
        let trimmed = line.trim().trim_matches(|c| c == '(' || c == ')');
        let joined;
        let line = if cx && trimmed.contains(',') && trimmed.contains(char::is_whitespace) {
            joined = trimmed
                .split(',')
                .map(str::trim)
                .collect::<Vec<_>>()
                .join(",");
            &joined
        } else {
            trimmed
        };
        for field in line.split_ascii_whitespace() {
            if i == h.points {
                return Err("Excess ASCII RAW values".into());
            }
            if slot == 0 {
                if field.parse::<usize>().ok() != Some(i) {
                    return Err(format!("Unexpected RAW point index at {i}"));
                }
            } else {
                let s = field.trim_matches(|c| c == '(' || c == ')');
                let (real, imag) = s.split_once(',').unwrap_or((s, "0"));
                let col = &mut cols[slot - 1];
                col.re.push(number(real)?);
                if cx {
                    col.im.push(number(imag)?)
                } else if real != s {
                    return Err("Complex value in real RAW data".into());
                }
            }
            slot += 1;
            if slot == h.width + 1 {
                slot = 0;
                i += 1;
            }
        }
    }
    Ok(())
}

pub(super) fn read(data: &[u8]) -> Result<Vec<Dataset>, String> {
    let wide = data.starts_with(&[0xff, 0xfe]) || data.starts_with(b"T\0i\0t\0l\0e\0:");
    let pos = if data.starts_with(&[0xff, 0xfe]) {
        2
    } else if data.starts_with(b"\xef\xbb\xbf") {
        3
    } else {
        0
    };
    let mut r = Cursor { data, pos, wide };
    let mut out = Vec::new();
    while let Some((h, mode)) = header(&mut r)? {
        if h.points == 0
            || h.vars.len() != h.width
            || h.width == 0
            || h.flags.contains("unpadded")
            || h.points
                .checked_mul(h.width)
                .is_none_or(|n| n > r.data.len() - r.pos)
        {
            return Err("Invalid RAW dimensions or flags".into());
        }
        let cx = h.flags.split_ascii_whitespace().any(|s| s == "complex");
        let lt = r.wide || h.command.contains("ltspice");
        let mut cols: Vec<Col> = (0..h.width)
            .map(|_| Col {
                re: Vec::with_capacity(h.points),
                im: if cx {
                    Vec::with_capacity(h.points)
                } else {
                    Vec::new()
                },
            })
            .collect();
        match mode {
            Mode::Binary => binary(&mut r, &h, &mut cols, cx, lt)?,
            Mode::Ascii => ascii(&mut r, &h, &mut cols, cx)?,
        }
        finish_plot(h, cols, cx, lt, &mut out)?;
    }
    if out.is_empty() {
        return Err("No RAW plots".into());
    }
    Ok(out)
}

fn finish_plot(
    mut h: Header,
    mut cols: Vec<Col>,
    cx: bool,
    lt: bool,
    out: &mut Vec<Dataset>,
) -> Result<(), String> {
    let discrete = h.width == 1 || h.title.to_ascii_lowercase().contains("operating point");
    let (mut axis, unit) = if discrete {
        (
            (0..h.points).map(|n| n as f64).collect(),
            "sample".to_string(),
        )
    } else {
        let (name, kind) = h.vars.remove(0);
        let mut x = cols.remove(0).re;
        if kind == "time" && (lt || h.flags.contains("forward")) {
            for t in &mut x {
                *t = t.abs()
            }
        }
        let unit = match kind.as_str() {
            "time" => "s",
            "frequency" => "Hz",
            "voltage" => "V",
            "current" => "A",
            _ => name.as_str(),
        };
        (x, unit.to_string())
    };
    if axis.iter().any(|x| !x.is_finite()) {
        return Err("Invalid RAW coordinate".into());
    }
    let mut ranges = Vec::new();
    let mut start = 0;
    let mut dir = 0;
    for i in 1..axis.len() {
        let delta = if axis[i] > axis[i - 1] {
            1
        } else if axis[i] < axis[i - 1] {
            -1
        } else {
            0
        };
        if h.flags.contains("stepped") && axis[i] == axis[start] && (delta != 0 || dir == 0)
            || delta != 0 && dir != 0 && delta != dir
        {
            ranges.push((start, i, dir));
            start = i;
            dir = 0
        } else if delta != 0 {
            dir = delta
        }
    }
    ranges.push((start, h.points, dir));
    let single = ranges.len() == 1;
    if h.title.is_empty() {
        h.title = "SPICE RAW".into()
    }
    for (k, (start, end, dir)) in ranges.into_iter().enumerate() {
        let mut x = if single {
            std::mem::take(&mut axis)
        } else {
            axis[start..end].to_vec()
        };
        if dir < 0 {
            x.reverse()
        }
        let x: Arc<[f64]> = x.into();
        let mut signals = Vec::with_capacity(cols.len());
        for ((name, _), col) in h.vars.iter().zip(&mut cols) {
            let take = |v: &mut Vec<f64>| {
                let mut z = if single {
                    std::mem::take(v)
                } else {
                    v[start..end].to_vec()
                };
                if dir < 0 {
                    z.reverse()
                }
                z
            };
            let re = take(&mut col.re);
            if cx {
                signals.extend(complex(name, &x, re, take(&mut col.im)))
            } else {
                signals.push(analog(name.to_owned(), &x, re))
            }
        }
        let name = if single {
            h.title.clone()
        } else {
            format!("{} · #{}", h.title, k + 1)
        };
        out.push(Dataset {
            name,
            unit: unit.clone(),
            signals,
        });
    }
    Ok(())
}

// Stream common single-plot binary RAW files in bounded batches. The general
// reader handles concatenated plots, padded records and encodings in full.
pub(super) fn read_path(path: &Path) -> Result<Vec<Dataset>, String> {
    use std::io::{Read, Seek, SeekFrom};
    let mut file = std::fs::File::open(path).map_err(|e| e.to_string())?;
    let file_len = file.metadata().map_err(|e| e.to_string())?.len();
    if file_len >= 4 * 1024 * 1024 {
        let mut prefix = Vec::new();
        (&mut file)
            .take(128 * 1024)
            .read_to_end(&mut prefix)
            .map_err(|e| e.to_string())?;
        let wide = prefix.starts_with(&[0xff, 0xfe]) || prefix.starts_with(b"T\0i\0t\0l\0");
        let mut cur = Cursor {
            data: &prefix,
            pos: if prefix.starts_with(&[0xff, 0xfe]) {
                2
            } else {
                0
            },
            wide,
        };
        if let Ok(Some((h, Mode::Binary))) = header(&mut cur) {
            if let Some(widths) = stream_widths(&h, file_len.saturating_sub(cur.pos as u64)) {
                file.seek(SeekFrom::Start(cur.pos as u64))
                    .map_err(|e| e.to_string())?;
                return stream_binary(&mut file, h, &widths, wide);
            }
        }
    }
    file.seek(SeekFrom::Start(0)).map_err(|e| e.to_string())?;
    let mut data = Vec::new();
    file.read_to_end(&mut data).map_err(|e| e.to_string())?;
    read(&data)
}

fn stream_widths(h: &Header, body_len: u64) -> Option<Vec<usize>> {
    if h.width == 0 || h.points == 0 || h.width != h.vars.len() || h.flags.contains("unpadded") {
        return None;
    }
    let complex = h.flags.split_ascii_whitespace().any(|s| s == "complex");
    for mixed in [false, true] {
        let widths: Vec<usize> = (0..h.width)
            .map(|i| {
                if complex {
                    16
                } else if i > 0 && mixed {
                    4
                } else {
                    8
                }
            })
            .collect();
        if (widths.iter().sum::<usize>() as u64).checked_mul(h.points as u64) == Some(body_len) {
            return Some(widths);
        }
    }
    None
}

fn stream_binary(
    file: &mut std::fs::File,
    h: Header,
    widths: &[usize],
    wide: bool,
) -> Result<Vec<Dataset>, String> {
    use std::io::Read;
    let cx = widths[0] == 16;
    let lt = wide || h.command.contains("ltspice");
    let mut cols: Vec<_> = (0..widths.len())
        .map(|_| Col {
            re: Vec::with_capacity(h.points),
            im: if cx {
                Vec::with_capacity(h.points)
            } else {
                Vec::new()
            },
        })
        .collect();
    let stride: usize = widths.iter().sum();
    let mut buf = vec![0u8; stride.max(512 * 1024)];
    if h.flags.contains("fastaccess") {
        for (&w, col) in widths.iter().zip(&mut cols) {
            let mut remaining = h.points;
            while remaining > 0 {
                let n = remaining.min(buf.len() / w);
                let chunk = &mut buf[..n * w];
                file.read_exact(chunk).map_err(|e| e.to_string())?;
                for bytes in chunk.chunks_exact(w) {
                    let (a, b) = decode_pair(bytes, w);
                    col.re.push(a);
                    if cx {
                        col.im.push(b)
                    }
                }
                remaining -= n;
            }
        }
    } else {
        let mut remaining = h.points;
        let all_double = widths.iter().all(|&w| w == 8);
        while remaining > 0 {
            let n = remaining.min(buf.len() / stride);
            let chunk = &mut buf[..n * stride];
            file.read_exact(chunk).map_err(|e| e.to_string())?;
            for row in chunk.chunks_exact(stride) {
                if all_double {
                    for (col, bytes) in cols.iter_mut().zip(row.chunks_exact(8)) {
                        col.re.push(f64::from_le_bytes(bytes.try_into().unwrap()))
                    }
                } else {
                    let mut offset = 0;
                    for (&w, col) in widths.iter().zip(&mut cols) {
                        let (a, b) = decode_pair(&row[offset..], w);
                        col.re.push(a);
                        if cx {
                            col.im.push(b)
                        }
                        offset += w;
                    }
                }
            }
            remaining -= n;
        }
    }
    let mut out = Vec::new();
    finish_plot(h, cols, cx, lt, &mut out)?;
    Ok(out)
}
