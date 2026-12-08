//! Expand named equation macros as expressions; quoted waveform names are preserved.
use std::{
    collections::{BTreeMap, HashSet},
    path::Path,
};

#[derive(Clone)]
struct Definition {
    args: Option<Vec<String>>,
    body: String,
}
#[derive(Default)]
pub(super) struct Macros(BTreeMap<String, Definition>);
fn ident(s: &str) -> bool {
    let mut b = s.bytes();
    b.next()
        .is_some_and(|c| c == b'_' || c.is_ascii_alphabetic())
        && b.all(|c| c == b'_' || c.is_ascii_alphanumeric())
}
fn arguments(s: &str) -> Result<(Vec<&str>, usize), String> {
    let mut depth = 0;
    let mut quote = None;
    let mut start = 1;
    let mut args = Vec::new();
    for (i, c) in s.char_indices().skip(1) {
        if let Some(q) = quote {
            if c == q {
                quote = None
            }
            continue;
        }
        match c {
            '\'' | '"' => quote = Some(c),
            '(' => depth += 1,
            ')' if depth == 0 => {
                if start < i || !args.is_empty() {
                    args.push(s[start..i].trim())
                }
                return Ok((args, i + 1));
            }
            ')' => depth -= 1,
            ',' if depth == 0 => {
                args.push(s[start..i].trim());
                start = i + 1
            }
            _ => (),
        }
    }
    Err("unclosed macro call".into())
}
impl Macros {
    pub(super) fn load(&mut self, p: &Path) -> Result<(), String> {
        let text = std::fs::read_to_string(p).map_err(|e| e.to_string())?;
        let mut updates = BTreeMap::new();
        for (i, line) in text.trim_start_matches('\u{feff}').lines().enumerate() {
            let line = line.trim();
            if line.is_empty() || line.starts_with('#') {
                continue;
            }
            let (lhs, body) = line
                .split_once('=')
                .ok_or_else(|| format!("missing '=' on macro line {}", i + 1))?;
            let lhs = lhs.trim();
            let body = body.trim();
            let mut args = None;
            let name = if let Some((name, rest)) = lhs.split_once('(') {
                let params = rest.strip_suffix(')').ok_or("unclosed macro signature")?;
                let values: Vec<String> = if params.trim().is_empty() {
                    Vec::new()
                } else {
                    params.split(',').map(|p| p.trim().to_owned()).collect()
                };
                if values.len() > 64
                    || values.iter().any(|s| !ident(s))
                    || values.iter().collect::<HashSet<_>>().len() != values.len()
                {
                    return Err("invalid or duplicate macro parameters".into());
                }
                args = Some(values);
                name.trim()
            } else {
                lhs
            };
            if !ident(name) || body.is_empty() || body.len() > 4096 {
                return Err(format!("invalid definition on macro line {}", i + 1));
            }
            updates.insert(
                name.into(),
                Definition {
                    args,
                    body: body.into(),
                },
            );
        }
        self.0.extend(updates);
        Ok(())
    }
    pub(super) fn expand(&self, s: &str) -> Result<String, String> {
        if self.0.is_empty() {
            return Ok(s.to_owned());
        }
        self.scan(s, &BTreeMap::new(), &mut Vec::new(), 0)
    }
    fn scan(
        &self,
        s: &str,
        params: &BTreeMap<String, String>,
        stack: &mut Vec<String>,
        depth: usize,
    ) -> Result<String, String> {
        if depth >= 64 {
            return Err("macro nesting limit exceeded".into());
        }
        let mut rest = s;
        let mut out = String::new();
        while let Some(c) = rest.chars().next() {
            if out.len() > 1024 * 1024 {
                return Err("expanded macro exceeds 1 MiB".into());
            }
            if c == '\'' || c == '"' {
                let n = rest[1..].find(c).ok_or("unclosed quoted operand")? + 2;
                out.push_str(&rest[..n]);
                rest = &rest[n..];
                continue;
            }
            if !(c == '_' || c.is_ascii_alphabetic()) {
                out.push(c);
                rest = &rest[c.len_utf8()..];
                continue;
            }
            let n = rest
                .bytes()
                .take_while(|c| *c == b'_' || c.is_ascii_alphanumeric())
                .count();
            let name = &rest[..n];
            rest = &rest[n..];
            if let Some(value) = params.get(name) {
                out.push('(');
                out.push_str(value);
                out.push(')');
                continue;
            }
            let Some(def) = self.0.get(name) else {
                out.push_str(name);
                continue;
            };
            let mut inputs = BTreeMap::new();
            if let Some(formals) = &def.args {
                let call = rest.trim_start();
                if !call.starts_with('(') {
                    out.push_str(name);
                    continue;
                }
                let (args, consumed) = arguments(call)?;
                if args.len() != formals.len() {
                    return Err(format!("macro {name} expects {} arguments", formals.len()));
                }
                for (formal, actual) in formals.iter().zip(args) {
                    inputs.insert(formal.clone(), self.scan(actual, params, stack, depth + 1)?);
                }
                rest = &call[consumed..];
            }
            if stack.len() >= 24 || stack.iter().any(|v| v == name) {
                return Err(format!("cyclic or deeply nested macro {name}"));
            }
            stack.push(name.to_owned());
            let value = self.scan(&def.body, &inputs, stack, depth + 1)?;
            stack.pop();
            out.push('(');
            out.push_str(&value);
            out.push(')');
        }
        Ok(out)
    }
}
