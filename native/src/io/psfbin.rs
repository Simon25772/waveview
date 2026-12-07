use super::psf::{finish, Trace};
use super::Dataset;
use std::collections::HashMap;

struct Reader<'a> {
    data: &'a [u8],
    p: usize,
}
impl<'a> Reader<'a> {
    fn take(&mut self, n: usize) -> Result<&'a [u8], String> {
        let end = self.p.checked_add(n).ok_or("PSF offset overflow")?;
        let result = self.data.get(self.p..end).ok_or("Truncated binary PSF")?;
        self.p = end;
        Ok(result)
    }
    fn u32(&mut self) -> Result<u32, String> {
        Ok(u32::from_be_bytes(self.take(4)?.try_into().unwrap()))
    }
    fn peek(&self) -> Option<u32> {
        Some(u32::from_be_bytes(
            self.data.get(self.p..)?.get(..4)?.try_into().ok()?,
        ))
    }
    fn f64(&mut self) -> Result<f64, String> {
        Ok(f64::from_be_bytes(self.take(8)?.try_into().unwrap()))
    }
    fn string(&mut self) -> Result<&'a str, String> {
        let n = self.u32()? as usize;
        let raw = self.take(n)?;
        self.take((4 - n % 4) % 4)?;
        std::str::from_utf8(raw).map_err(|e| e.to_string())
    }
    fn expect(&mut self, k: u32) -> Result<(), String> {
        let tag = self.u32()?;
        if tag == k {
            Ok(())
        } else {
            Err(format!(
                "Invalid PSF section {} (expected {k}, found {tag})",
                self.p - 4
            ))
        }
    }
    fn container(&mut self, k: u32) -> Result<usize, String> {
        self.expect(k)?;
        let offset = self.u32()? as usize;
        let end = offset
            .checked_sub(if k == 21 { 4 } else { 0 })
            .ok_or("Invalid PSF offset")?;
        if end < self.p || end > self.data.len() {
            return Err("PSF section outside file".into());
        }
        Ok(end)
    }
    fn end(&self, end: usize) -> Result<(), String> {
        if self.p == end {
            Ok(())
        } else {
            Err("Invalid PSF section boundary".into())
        }
    }
    fn props(&mut self) -> Result<HashMap<&'a str, &'a str>, String> {
        let mut strings = HashMap::new();
        while let Some(k @ 33..=35) = self.peek() {
            self.take(4)?;
            let key = self.string()?;
            match k {
                33 => {
                    strings.insert(key, self.string()?);
                }
                34 => {
                    self.take(4)?;
                }
                _ => {
                    self.take(8)?;
                }
            }
        }
        Ok(strings)
    }
    fn index(&mut self) -> Result<(), String> {
        self.expect(19)?;
        let len = self.u32()? as usize;
        self.take(len)?;
        Ok(())
    }
    fn type_decl(&mut self, types: &mut HashMap<u32, u32>, level: u32) -> Result<(), String> {
        if level > 32 {
            return Err("PSF type nesting exceeds supported depth".into());
        }
        self.expect(16)?;
        let id = self.u32()?;
        self.string()?;
        self.u32()?;
        let kind = self.u32()?;
        if kind == 16 {
            while self.peek() != Some(18) {
                self.type_decl(types, level + 1)?;
            }
            self.expect(18)?;
        } else if !matches!(kind, 1 | 2 | 3 | 5 | 11 | 12) {
            return Err("Unknown PSF data type".into());
        }
        self.props()?;
        types.insert(id, kind);
        Ok(())
    }
}
struct Channel {
    id: u32,
    name: String,
    kind: u32,
    unit: String,
}
fn channel(
    r: &mut Reader,
    types: &HashMap<u32, u32>,
    id: u32,
    name: String,
) -> Result<Channel, String> {
    let kind = *types.get(&r.u32()?).ok_or("Undeclared PSF type")?;
    let props = r.props()?;
    let unit = props.get("units").copied().unwrap_or(&name).to_owned();
    Ok(Channel {
        id,
        name,
        kind,
        unit,
    })
}
fn declarations(
    r: &mut Reader,
    types: &HashMap<u32, u32>,
    decls: &mut Vec<Channel>,
    groups: &mut HashMap<u32, Vec<usize>>,
    level: u32,
) -> Result<(), String> {
    if level > 32 {
        return Err("PSF group nesting exceeds supported depth".into());
    }
    let tag = r.u32()?;
    let id = r.u32()?;
    let name = r.string()?.to_owned();
    match tag {
        16 => decls.push(channel(r, types, id, name)?),
        17 => {
            let start = decls.len();
            let n = r.u32()?;
            for _ in 0..n {
                declarations(r, types, decls, groups, level + 1)?;
            }
            r.props()?;
            groups.insert(id, (start..decls.len()).collect());
        }
        _ => return Err("Expected PSF channel declaration".into()),
    }
    Ok(())
}

pub(super) fn read(data: &[u8], default_name: String) -> Result<Vec<Dataset>, String> {
    if data.len() < 12 || &data[data.len() - 12..data.len() - 4] != b"Clarissa" {
        return Err("Missing classic PSF signature".into());
    }
    let mut r = Reader { p: 0, data };
    let layout = r.u32()?;
    if !matches!(layout, 512 | 768 | 1024) {
        return Err("Unsupported classic PSF layout".into());
    }
    let end = r.container(21)?;
    let hdr = r.props()?;
    r.end(end)?;
    let title = hdr
        .get("analysis name")
        .map(|s| s.to_string())
        .unwrap_or(default_name);
    r.expect(1)?;
    let end = r.container(21)?;
    let defs = r.container(22)?;
    let mut types = HashMap::new();
    while r.p < defs {
        r.type_decl(&mut types, 0)?
    }
    r.end(defs)?;
    r.index()?;
    r.end(end)?;
    r.expect(2)?;
    let end = r.container(21)?;
    let mut sweeps = Vec::new();
    let mut groups = HashMap::new();
    while r.p < end {
        declarations(&mut r, &types, &mut sweeps, &mut groups, 0)?
    }
    r.end(end)?;
    if sweeps.len() != 1 || sweeps[0].kind != 11 {
        return Err("Expected one double-precision PSF sweep".into());
    }
    r.expect(3)?;
    let end = r.container(21)?;
    let defs = r.container(22)?;
    let mut channels = Vec::new();
    while r.p < defs {
        declarations(&mut r, &types, &mut channels, &mut groups, 0)?
    }
    r.end(defs)?;
    r.index()?;
    r.end(end)?;
    let mut traces = Vec::new();
    let mut ids = HashMap::new();
    for channel in channels {
        if channel.kind != 11 && !(layout != 1024 && channel.kind == 12) {
            return Err("Unsupported numeric PSF trace type".into());
        }
        ids.insert(channel.id, traces.len());
        traces.push(Trace::new(channel.name, channel.kind == 12));
    }
    if traces.is_empty() {
        return Err("No swept PSF traces".into());
    }
    let sweep = sweeps.remove(0);
    let mut axis = Vec::new();
    r.expect(4)?;
    let end = r.container(21)?;
    while r.p < end {
        let tag = r.u32()?;
        if layout == 1024 {
            if tag == 20 {
                let pad = r.u32()? as usize;
                r.take(pad)?;
                continue;
            }
            if tag != 16 {
                return Err("Invalid PSF window tag".into());
            }
            let counts = r.u32()?;
            let width = (counts >> 16) as usize;
            let n = (counts & 65535) as usize;
            if n > width {
                return Err("Invalid PSF window length".into());
            }
            let last = traces.len();
            for (i, vals) in std::iter::once(&mut axis)
                .chain(traces.iter_mut().map(|t| &mut t.re))
                .enumerate()
            {
                for _ in 0..n {
                    vals.push(r.f64()?);
                }
                r.take((width - n) * 8)?;
                if i < last {
                    r.take(8)?;
                }
            }
            continue;
        }
        let id = r.u32()?;
        if id == sweep.id && tag == 16 {
            axis.push(r.f64()?);
            continue;
        }
        let single;
        let members = if tag == 16 {
            single = [*ids.get(&id).ok_or("Unknown PSF trace")?];
            single.as_slice()
        } else if layout == 768 && tag == 17 {
            groups.get(&id).ok_or("Unknown PSF trace group")?.as_slice()
        } else {
            return Err("Invalid PSF value record".into());
        };
        for &i in members {
            let t = traces.get_mut(i).ok_or("Invalid PSF group member")?;
            if layout == 768 && t.re.len() + 1 != axis.len() {
                return Err("Out-of-order PSF group record".into());
            }
            t.re.push(r.f64()?);
            if t.complex {
                t.im.push(r.f64()?)
            }
        }
    }
    r.end(end)?;
    r.expect(15)?;
    finish(title, sweep.unit, axis, traces)
}
