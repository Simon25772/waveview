use super::{
    psf::{unquote, Lex},
    Dataset,
};
use std::{
    collections::{HashMap, HashSet},
    fs,
    path::{Path, PathBuf},
};

enum Field {
    Text(String),
    List(Vec<Field>),
}
impl Field {
    fn text(&self) -> Result<&str, String> {
        if let Self::Text(s) = self {
            Ok(s)
        } else {
            Err("Invalid ADE text field".into())
        }
    }
    fn list(&self) -> Result<&[Field], String> {
        if let Self::List(v) = self {
            Ok(v)
        } else {
            Err("Invalid ADE list field".into())
        }
    }
}
fn list(lex: &mut Lex, depth: usize) -> Result<Vec<Field>, String> {
    if depth > 4 {
        return Err("Unsupported ADE list nesting".into());
    }
    let mut out = Vec::new();
    loop {
        let w = lex.required()?;
        match w {
            ")" => return Ok(out),
            "(" => out.push(Field::List(list(lex, depth + 1)?)),
            q if q.starts_with('"') => out.push(Field::Text(unquote(q)?.into_owned())),
            v => out.push(Field::Text(v.into())),
        }
    }
}
struct Record {
    name: String,
    fields: Vec<Field>,
    props: HashMap<String, String>,
}
fn records(path: &Path, kind: &str) -> Result<Vec<Record>, String> {
    let data = fs::read_to_string(path).map_err(|e| e.to_string())?;
    let mut lex = Lex(data.trim_start_matches('\u{feff}'));
    if lex.required()? != "HEADER" {
        return Err("Missing ADE PSF ASCII header".into());
    }
    loop {
        if lex.required()? == "VALUE" {
            break;
        }
    }
    let mut token = lex.required()?;
    let mut out = Vec::new();
    while token != "END" {
        let name = unquote(token)?.into_owned();
        if unquote(lex.required()?)? != kind || lex.required()? != "(" {
            return Err("Invalid ADE record declaration".into());
        }
        let fields = list(&mut lex, 0)?;
        let mut props = HashMap::new();
        token = lex.required()?;
        if token == "PROP" {
            if lex.required()? != "(" {
                return Err("Invalid ADE property list".into());
            }
            let p = list(&mut lex, 0)?;
            if p.len() % 2 != 0 {
                return Err("Incomplete ADE properties".into());
            }
            for pair in p.chunks_exact(2) {
                props.insert(pair[0].text()?.into(), pair[1].text()?.into());
            }
            token = lex.required()?;
        }
        out.push(Record {
            name,
            fields,
            props,
        })
    }
    if out.is_empty() {
        return Err("Empty ADE catalog".into());
    }
    Ok(out)
}
fn result_file(p: &Path) -> bool {
    p.extension().and_then(|s| s.to_str()).is_some_and(|s| {
        matches!(
            s.to_ascii_lowercase().as_str(),
            "tran" | "ac" | "dc" | "info" | "psf" | "psfascii" | "psfbin" | "psfxl"
        )
    })
}
fn catalog(path: &Path) -> Result<Vec<PathBuf>, String> {
    let dir = path
        .canonicalize()
        .map_err(|e| e.to_string())?
        .parent()
        .ok_or("Missing ADE directory")?
        .to_owned();
    let mut out = Vec::new();
    for r in records(path, "analysisInst")? {
        if r.fields.len() < 3 {
            return Err("Incomplete ADE analysis record".into());
        }
        let format = r.fields[2].text()?.to_ascii_uppercase();
        if !matches!(format.as_str(), "PSF" | "PSFXL") {
            continue;
        }
        let local = dir.join(r.fields[1].text()?);
        if let Ok(mut p) = local.canonicalize() {
            if !p.starts_with(&dir) {
                return Err("Spectre catalog entry outside results directory".into());
            }
            if format == "PSFXL" && p.extension().is_none_or(|e| e != "psfxl") {
                let mut name = p.as_os_str().to_os_string();
                name.push(".psfxl");
                let sidecar = PathBuf::from(name);
                if sidecar.is_file() {
                    p = sidecar.canonicalize().map_err(|e| e.to_string())?;
                    if !p.starts_with(&dir) {
                        return Err("Spectre sidecar outside results directory".into());
                    }
                }
            }
            if result_file(&p) && p.is_file() && !out.contains(&p) {
                out.push(p)
            }
        }
    }
    Ok(out)
}
fn collect(paths: Vec<PathBuf>) -> Result<Vec<Dataset>, String> {
    let mut out = Vec::new();
    let mut failed = Vec::new();
    for p in paths {
        match super::load(&p) {
            Ok(d) => out.extend(d),
            Err(e) => failed.push(e),
        }
    }
    if out.is_empty() {
        return Err(failed
            .into_iter()
            .next()
            .unwrap_or_else(|| "No supported local ADE results".into()));
    }
    Ok(out)
}
pub(super) fn read(path: &Path, is_catalog: bool) -> Result<Vec<Dataset>, String> {
    if is_catalog {
        return collect(catalog(path)?);
    }
    let records = records(path, "runObject")?;
    let mut by_name = HashMap::new();
    let mut parents = HashSet::new();
    for (i, r) in records.iter().enumerate() {
        if r.fields.len() != 3 || by_name.insert(r.name.as_str(), i).is_some() {
            return Err("Invalid ADE run manifest".into());
        }
        for item in r.fields[0].list()?.iter().chain(r.fields[2].list()?.iter()) {
            item.text()?;
        }
        parents.insert(r.fields[1].text()?);
    }
    let dir = path.parent().ok_or("Missing ADE directory")?;
    let mut out = Vec::new();
    for rec in &records {
        let mut seen = HashSet::new();
        let mut cursor = rec;
        loop {
            if !seen.insert(cursor.name.as_str()) {
                return Err("Cycle in ADE run hierarchy".into());
            }
            let parent = cursor.fields[1].text()?;
            if parent.is_empty() {
                break;
            }
            cursor = &records[*by_name.get(parent).ok_or("Missing parent ADE run")?];
        }
        if parents.contains(rec.name.as_str()) {
            continue;
        }
        let mut paths = Vec::new();
        for field in rec.fields[0].list()? {
            let log = dir.join(field.text()?);
            if log
                .file_name()
                .is_some_and(|n| n.to_string_lossy().eq_ignore_ascii_case("logFile"))
            {
                paths.push(log)
            }
        }
        if paths.is_empty() && rec.fields[1].text()?.is_empty() {
            continue;
        }
        if let Some(base) = rec.props.get("dataDir") {
            paths.push(dir.join(base).join("psf/logFile"));
            paths.push(dir.join(base).join("logFile"));
        }
        let mut files = Vec::new();
        if paths.iter().any(|p| p.is_file()) {
            for p in paths.iter().filter(|p| p.is_file()) {
                for f in catalog(p)? {
                    if !files.contains(&f) {
                        files.push(f)
                    }
                }
            }
        } else {
            for p in &paths {
                if let Some(parent) = p.parent().filter(|p| p.is_dir()) {
                    let mut members = fs::read_dir(parent)
                        .map_err(|e| e.to_string())?
                        .filter_map(Result::ok)
                        .map(|e| e.path())
                        .filter(|f| f.is_file() && result_file(f))
                        .collect::<Vec<_>>();
                    members.sort();
                    for f in members {
                        if !files.contains(&f) {
                            files.push(f)
                        }
                    }
                }
            }
        }
        let mut plots = collect(files).map_err(|e| format!("ADE run {}: {e}", rec.name))?;
        for p in &mut plots {
            p.name = format!("{} · {}", p.name.replace(" · ", " / "), rec.name)
        }
        out.extend(plots)
    }
    if out.is_empty() {
        return Err("No readable ADE leaf runs".into());
    }
    Ok(out)
}
