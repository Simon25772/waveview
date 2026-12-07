use super::{analog, complex, number, Dataset};
use std::{borrow::Cow, collections::HashMap, sync::Arc};

pub(super) struct Trace {
    pub name: String,
    pub complex: bool,
    pub re: Vec<f64>,
    pub im: Vec<f64>,
}
impl Trace {
    pub fn new(name: String, complex: bool) -> Self {
        Self {
            name,
            complex,
            re: Vec::new(),
            im: Vec::new(),
        }
    }
}

pub(super) fn finish(
    name: String,
    unit: String,
    mut x: Vec<f64>,
    mut traces: Vec<Trace>,
) -> Result<Vec<Dataset>, String> {
    if x.is_empty() || x.iter().any(|v| !v.is_finite()) || traces.is_empty() {
        return Err("Empty PSF sweep or invalid coordinates".into());
    }
    let descending = x[0] > x[x.len() - 1];
    if descending {
        x.reverse()
    }
    if x.windows(2).any(|v| v[0] > v[1]) {
        return Err("Nonmonotonic PSF sweep".into());
    }
    let x: Arc<[f64]> = x.into();
    let mut signals = Vec::new();
    for t in &mut traces {
        if t.re.len() != x.len() || t.complex && t.im.len() != x.len() {
            return Err("Incomplete PSF waveform".into());
        }
        if descending {
            t.re.reverse();
            t.im.reverse()
        }
    }
    for t in traces {
        if t.complex {
            signals.extend(complex(&t.name, &x, t.re, t.im));
        } else {
            signals.push(analog(t.name, &x, t.re));
        }
    }
    Ok(vec![Dataset {
        name,
        unit,
        signals,
    }])
}

pub(super) struct Lex<'a>(pub(super) &'a str);
impl<'a> Lex<'a> {
    fn next(&mut self) -> Result<Option<&'a str>, String> {
        let src = self.0.trim_start_matches(|c: char| c.is_ascii_whitespace());
        if src.is_empty() {
            self.0 = src;
            return Ok(None);
        }
        let bytes = src.as_bytes();
        let len = match bytes[0] {
            b'(' | b')' => 1,
            b'"' => {
                let mut i = 1;
                while i < bytes.len() {
                    let b = bytes[i];
                    i += 1;
                    if b == b'"' {
                        break;
                    }
                    if b == b'\\' {
                        i += 1
                    }
                }
                if i > bytes.len() || bytes[i - 1] != b'"' || i == 1 {
                    return Err("Unterminated quoted PSF name".into());
                }
                i
            }
            _ => bytes
                .iter()
                .position(|b| b.is_ascii_whitespace() || b"()\"".contains(b))
                .unwrap_or(bytes.len()),
        };
        self.0 = &src[len..];
        Ok(Some(&src[..len]))
    }
    pub(super) fn required(&mut self) -> Result<&'a str, String> {
        self.next()?.ok_or_else(|| "Truncated PSF record".into())
    }
}
pub(super) fn unquote(token: &str) -> Result<Cow<'_, str>, String> {
    let t = token
        .strip_prefix('"')
        .and_then(|s| s.strip_suffix('"'))
        .ok_or("Expected quoted PSF name")?;
    if !t.contains('\\') {
        return Ok(Cow::Borrowed(t));
    }
    let mut txt = String::new();
    let mut chars = t.chars();
    while let Some(c) = chars.next() {
        txt.push(if c == '\\' {
            chars.next().ok_or("Invalid PSF name escape")?
        } else {
            c
        });
    }
    Ok(Cow::Owned(txt))
}

pub(super) fn read(data: &str, mut title: String) -> Result<Vec<Dataset>, String> {
    let mut types = HashMap::new();
    let mut groups = HashMap::<String, Vec<usize>>::new();
    let mut traces = Vec::new();
    let mut axis = String::new();
    let mut unit = String::new();
    let mut section = "";
    let mut depth: isize = 0;
    let mut group = String::new();
    let mut pending = 0usize;
    let mut offset = 0;
    for record in data.split_inclusive('\n') {
        offset += record.len();
        let line = record.trim();
        if line.is_empty() {
            continue;
        }
        if depth == 0
            && matches!(
                line,
                "HEADER" | "TYPE" | "SWEEP" | "TRACE" | "VALUE" | "END"
            )
        {
            section = line;
            if line == "VALUE" {
                break;
            }
            continue;
        }
        let mut words = Lex(line);
        let mut tokens = Vec::new();
        while let Some(s) = words.next()? {
            tokens.push(s)
        }
        let old_depth = depth;
        for t in &tokens {
            match *t {
                "(" => depth += 1,
                ")" => depth -= 1,
                _ => {}
            }
            if depth < 0 {
                return Err("Unbalanced PSF declaration".into());
            }
        }
        if old_depth > 0 {
            if section == "SWEEP" && tokens.len() >= 2 && tokens[0] == "\"units\"" {
                unit = unquote(tokens[1])?.into_owned();
            }
            continue;
        }
        if tokens.len() < 2 {
            return Err("Incomplete PSF declaration".into());
        }
        let key = unquote(tokens[0])?.into_owned();
        let target = tokens[1];
        match section {
            "HEADER" if key == "analysis name" => title = unquote(target)?.into_owned(),
            "HEADER" => {}
            "TYPE" => {
                types.insert(key, target);
            }
            "SWEEP" => {
                if !axis.is_empty() {
                    return Err("Expected a single PSF sweep".into());
                }
                axis = key;
            }
            "TRACE" if target == "GROUP" => {
                if pending != 0 || groups.contains_key(&key) {
                    return Err("Invalid PSF group".into());
                }
                pending = tokens
                    .get(2)
                    .ok_or("Missing PSF group size")?
                    .parse()
                    .map_err(|_| "Invalid PSF group size")?;
                if pending == 0 {
                    return Err("Empty PSF group".into());
                }
                group = key;
                groups.insert(group.clone(), Vec::new());
            }
            "TRACE" => {
                let ty = types
                    .get(unquote(target)?.as_ref())
                    .ok_or("Undeclared PSF type")?;
                let cx = match *ty {
                    "COMPLEX" => true,
                    "FLOAT" | "INT" | "LONG" | "BYTE" => false,
                    _ => return Err("Unsupported PSF trace type".into()),
                };
                if pending > 0 {
                    groups
                        .get_mut(&group)
                        .ok_or("Missing PSF group")?
                        .push(traces.len());
                    pending -= 1;
                } else if groups.insert(key.clone(), vec![traces.len()]).is_some() {
                    return Err("Duplicate PSF trace name".into());
                }
                traces.push(Trace::new(key, cx));
            }
            _ => return Err("Expected PSF ASCII header".into()),
        }
    }
    if section != "VALUE" || depth != 0 || axis.is_empty() || traces.is_empty() || pending != 0 {
        return Err("Missing PSF waveform definitions".into());
    }
    if unit.is_empty() {
        unit = axis.clone()
    }
    let mut words = Lex(&data[offset..]);
    let mut x = Vec::new();
    let mut n_recorded = 0;
    loop {
        let s = words.required()?;
        if s == "END" {
            if n_recorded != traces.len() || words.next()?.is_some() {
                return Err("Incomplete final PSF sweep".into());
            }
            break;
        }
        let key = unquote(s)?;
        if key == axis {
            if !x.is_empty() && n_recorded != traces.len() {
                return Err("Incomplete PSF sweep point".into());
            }
            x.push(number(words.required()?)?);
            n_recorded = 0;
        } else {
            for &i in groups.get(key.as_ref()).ok_or("Unknown PSF trace group")? {
                let t = &mut traces[i];
                if t.re.len() >= x.len() {
                    return Err("Duplicate PSF trace value".into());
                }
                if t.complex {
                    if words.required()? != "(" {
                        return Err("Expected PSF complex pair".into());
                    }
                    t.re.push(number(words.required()?)?);
                    t.im.push(number(words.required()?)?);
                    if words.required()? != ")" {
                        return Err("Unterminated PSF complex pair".into());
                    }
                } else {
                    t.re.push(number(words.required()?)?)
                }
                n_recorded += 1;
            }
        }
    }
    finish(title, unit, x, traces)
}

pub(super) fn operating_points(src: &str) -> Result<Vec<Dataset>, String> {
    let mut tokens = Lex(src);
    let mut fields = Vec::new();
    while let Some(word) = tokens.next()? {
        fields.push(word)
    }
    let mut t = fields.iter().copied().peekable();
    let mut title = "Spectre OP".to_string();
    if t.next() != Some("HEADER") {
        return Err("Missing PSF operating point header".into());
    }
    while t.peek() != Some(&"TYPE") {
        let w = t.next().ok_or("Missing PSF operating point declarations")?;
        if w == "\"analysis name\"" {
            title = format!(
                "Spectre OP · {}",
                unquote(t.next().ok_or("Missing PSF analysis name")?)?
            );
        }
    }
    t.next();
    fn props<'a>(t: &mut std::iter::Peekable<impl Iterator<Item = &'a str>>) -> Result<(), String> {
        if t.next_if_eq(&"PROP").is_some() {
            if t.next() != Some("(") {
                return Err("Expected PSF property list".into());
            }
            let mut depth = 1;
            while depth > 0 {
                match t.next().ok_or("Unclosed PSF properties")? {
                    "(" => depth += 1,
                    ")" => depth -= 1,
                    _ => {}
                }
            }
        }
        Ok(())
    }
    fn ty<'a>(t: &mut std::iter::Peekable<impl Iterator<Item = &'a str>>) -> Result<(), String> {
        let numeric = |w: &str| matches!(w, "FLOAT" | "DOUBLE" | "INT" | "LONG" | "BYTE");
        if !t.next().is_some_and(numeric) {
            return Err("Unsupported PSF scalar type".into());
        }
        while t.next_if(|w| numeric(w)).is_some() {}
        props(t)
    }
    let mut kinds = HashMap::<String, Vec<String>>::new();
    while t.peek() != Some(&"VALUE") {
        let name = unquote(t.next().ok_or("Missing PSF values")?)?.into_owned();
        let mut labels = Vec::new();
        if t.next_if_eq(&"STRUCT").is_some() {
            if t.next() != Some("(") {
                return Err("Expected PSF struct fields".into());
            }
            while t.peek() != Some(&")") {
                let label = unquote(t.next().ok_or("Truncated PSF structure")?)?.into_owned();
                ty(&mut t)?;
                labels.push(label);
            }
            t.next();
            props(&mut t)?;
        } else {
            ty(&mut t)?;
            labels.push(name.clone())
        }
        if labels.is_empty() || kinds.insert(name, labels).is_some() {
            return Err("Invalid PSF type declaration".into());
        }
    }
    t.next();
    let mut signals = Vec::new();
    let x = Arc::from([0.]);
    let mut seen = std::collections::HashSet::new();
    while t.peek() != Some(&"END") {
        let instance = unquote(t.next().ok_or("Missing end of PSF data")?)?;
        let kind = unquote(t.next().ok_or("Missing PSF data type")?)?;
        if !seen.insert(instance.clone()) {
            return Err("Duplicate PSF instance property group".into());
        }
        let grouped = t.next_if_eq(&"(").is_some();
        for label in kinds.get(kind.as_ref()).ok_or("Unknown PSF value type")? {
            let y = number(t.next().ok_or("Missing PSF scalar value")?)?;
            signals.push(analog(format!("{instance}.{label}"), &x, vec![y]));
        }
        if grouped && t.next() != Some(")") {
            return Err("Unclosed PSF instance data".into());
        }
        props(&mut t)?;
    }
    if signals.is_empty() {
        return Err("No PSF operating-point values".into());
    }
    Ok(vec![Dataset {
        name: title,
        unit: "sample".into(),
        signals,
    }])
}
