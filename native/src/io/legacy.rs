use super::{Dataset, LogicSamples, Signal, Values};
use flate2::read::MultiGzDecoder;
use serde::Deserialize;
use serde_json::Value;
use std::collections::{HashMap, HashSet};
use std::{
    fs::File,
    io::{BufRead, BufReader, Read, Seek, SeekFrom},
    path::Path,
    sync::Arc,
};
use zip::ZipArchive;

#[derive(Debug, Clone, serde::Serialize, Deserialize)]
pub struct LegacyView {
    pub left: f64,
    pub right: f64,
    pub cursors: [Option<f64>; 2],
    pub selected: Vec<usize>,
    #[serde(default)]
    pub log: bool,
    #[serde(default)]
    pub overlay: bool,
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub group_lanes: Vec<(usize, usize)>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub radix: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub rf: Option<crate::session::RfView>,
}

#[derive(Debug, Clone)]
pub struct LegacySession {
    pub datasets: Vec<Dataset>,
    pub active: usize,
    pub views: Vec<LegacyView>,
}

#[derive(Deserialize)]
struct Document {
    version: usize,
    active: usize,
    runs: Vec<Run>,
    #[serde(default)]
    columns: Vec<(String, usize)>,
}

#[derive(Deserialize)]
struct Run {
    name: String,
    unit: String,
    start: f64,
    end: f64,
    view: LegacyView,
    #[serde(default)]
    axes: Vec<Vec<f64>>,
    traces: Vec<(String, String, usize, Value)>,
    #[serde(default)]
    port_impedances: Vec<f64>,
}

// Touchstone titles abbreviate a common reference to a single number. WVS stores one value per port.
fn workspace_references(title: &str, signals: &[Signal]) -> Vec<f64> {
    let refs = crate::analysis::rf::port_references(title).unwrap_or_default();
    if refs.len() != 1 {
        return refs;
    }
    let ports = signals
        .iter()
        .filter_map(|s| {
            if s.name == "Γopt · 幅值" {
                return Some(2);
            }
            let (parameter, rest) = s.name.split_once('(')?;
            if !matches!(parameter, "S" | "Y" | "Z" | "H" | "G") {
                return None;
            }
            let (indices, _) = rest.split_once(") · ")?;
            let (a, b) = indices.split_once(',')?;
            let n = a.parse::<usize>().ok()?.max(b.parse().ok()?);
            (1..=32).contains(&n).then_some(n)
        })
        .max()
        .unwrap_or(1);
    vec![refs[0]; ports]
}
fn workspace_title(name: String, signals: &[Signal], refs: &[f64]) -> Result<String, String> {
    if refs.len() > 32 || refs.iter().any(|z| !z.is_finite() || *z <= 0.0) {
        return Err("Invalid WVS port reference impedances".into());
    }
    if refs.is_empty() || workspace_references(&name, signals) == refs {
        return Ok(name);
    }
    let base = if crate::analysis::rf::port_references(&name).is_some() {
        name.rsplit_once('·')
            .map_or(name.as_str(), |(base, _)| base)
            .trim_end()
    } else {
        &name
    };
    let z = refs
        .iter()
        .map(ToString::to_string)
        .collect::<Vec<_>>()
        .join("/");
    Ok(format!("{base} · {z} Ω"))
}

enum Column {
    Axis(Arc<[f64]>),
    Samples(Option<Values>),
}

fn err(e: impl std::fmt::Display) -> String {
    e.to_string()
}

fn logic(word: &str, kind: &str, into: &mut LogicSamples) -> Result<(), String> {
    if word.is_empty()
        || kind == "digital" && word.len() != 1
        || !word.bytes().all(|b| b"01xz".contains(&b))
    {
        return Err("Invalid saved logic value".into());
    }
    into.push_str(word);
    Ok(())
}

fn json_values(data: Value, kind: &str) -> Result<Values, String> {
    let Value::Array(data) = data else {
        return Err("Invalid saved signal".into());
    };
    match kind {
        "analog" => Ok(Values::analog(
            data.into_iter()
                .map(|v| match v {
                    Value::Null => Ok(f64::NAN),
                    Value::String(s) if matches!(s.as_str(), "nan" | "inf" | "-inf") => {
                        s.parse().map_err(err)
                    }
                    Value::Number(n) => n
                        .as_f64()
                        .ok_or_else(|| "Invalid saved analog value".into()),
                    _ => Err("Invalid saved analog value".into()),
                })
                .collect::<Result<_, _>>()?,
        )),
        "digital" | "bus" => {
            let mut samples = LogicSamples::default();
            for v in data {
                logic(
                    v.as_str().ok_or("Invalid saved logic state")?,
                    kind,
                    &mut samples,
                )?;
            }
            Ok(Values::Logic(samples))
        }
        _ => Err("Unknown saved signal type".into()),
    }
}

fn entry_id(v: &Value) -> Result<usize, String> {
    v.as_u64()
        .and_then(|v| usize::try_from(v).ok())
        .ok_or_else(|| "Invalid saved column ID".into())
}

fn read_column(
    file: zip::read::ZipFile<'_, File>,
    kind: &str,
    n: usize,
    axis: bool,
) -> Result<Column, String> {
    let bytes = file.size();
    let mut reader = BufReader::new(file);
    match kind {
        "double" => {
            if u64::try_from(n).ok().and_then(|n| n.checked_mul(8)) != Some(bytes) {
                return Err("Invalid saved double column size".into());
            }
            let mut v = Vec::with_capacity(n.min(1 << 20));
            let mut raw = vec![0u8; 65536];
            while v.len() < n {
                let bytes = &mut raw[..((n - v.len()).min(8192) * 8)];
                reader.read_exact(bytes).map_err(err)?;
                v.extend(
                    bytes
                        .chunks_exact(8)
                        .map(|b| f64::from_le_bytes(b.try_into().unwrap())),
                );
            }
            if !reader.fill_buf().map_err(err)?.is_empty() {
                return Err("Extra column data".into());
            }
            if axis {
                Ok(Column::Axis(v.into()))
            } else {
                Ok(Column::Samples(Some(Values::analog(v))))
            }
        }
        "digital" | "bus" if !axis => {
            let mut v = LogicSamples::default();
            if kind == "digital" {
                if bytes != n as u64 {
                    return Err("Invalid saved digital column size".into());
                }
                loop {
                    let buf = reader.fill_buf().map_err(err)?;
                    if buf.is_empty() {
                        break;
                    }
                    for &b in buf {
                        let s = match b {
                            b'0' => "0",
                            b'1' => "1",
                            b'x' => "x",
                            b'z' => "z",
                            _ => return Err("Invalid saved digital state".into()),
                        };
                        v.push_str(s);
                    }
                    let consumed = buf.len();
                    reader.consume(consumed);
                }
            } else {
                let mut line = String::new();
                loop {
                    line.clear();
                    if reader.read_line(&mut line).map_err(err)? == 0 {
                        break;
                    }
                    logic(
                        line.strip_suffix('\n').ok_or("Truncated bus state")?,
                        kind,
                        &mut v,
                    )?;
                }
            }
            if v.len() != n {
                return Err("Invalid saved logic sample count".into());
            }
            Ok(Column::Samples(Some(Values::Logic(v))))
        }
        _ => Err("Invalid saved column type".into()),
    }
}

fn from_document(
    doc: Document,
    mut zip: Option<ZipArchive<File>>,
) -> Result<LegacySession, String> {
    let v2 = zip.is_some();
    if doc.version != if v2 { 2 } else { 1 } || doc.active >= doc.runs.len() {
        return Err("Unsupported or invalid WVS session".into());
    }
    let mut cols = Vec::new();
    let mut uses = HashMap::<usize, usize>::new();
    if let Some(archive) = &mut zip {
        let mut axes = HashSet::new();
        for r in &doc.runs {
            for (_, kind, x, y) in &r.traces {
                let id = entry_id(y)?;
                axes.insert(*x);
                let vtype = match kind.as_str() {
                    "analog" => "double",
                    "digital" => "digital",
                    "bus" => "bus",
                    _ => return Err("Invalid saved signal type".into()),
                };
                if doc.columns.get(id).is_none_or(|v| v.0 != vtype)
                    || doc.columns.get(*x).is_none_or(|v| v.0 != "double")
                {
                    return Err("Invalid saved column reference".into());
                }
                *uses.entry(id).or_default() += 1;
            }
        }
        for (i, (kind, n)) in doc.columns.iter().enumerate() {
            let entry = archive.by_name(&format!("columns/{i}")).map_err(err)?;
            cols.push(read_column(entry, kind, *n, axes.contains(&i))?);
        }
    }
    let mut datasets = Vec::new();
    let mut views = Vec::new();
    for run in doc.runs {
        if !run.start.is_finite()
            || !run.end.is_finite()
            || run.start > run.end
            || run.traces.is_empty()
            || run.view.selected.iter().any(|i| *i >= run.traces.len())
            || !run.view.left.is_finite()
            || !run.view.right.is_finite()
            || run.view.left >= run.view.right
            || run.view.cursors.iter().flatten().any(|v| !v.is_finite())
        {
            return Err("Invalid WVS run or view".into());
        }
        let local: Vec<Arc<[f64]>> = run.axes.into_iter().map(Arc::from).collect();
        let mut checked = HashSet::new();
        let mut signals = Vec::new();
        for (name, kind, axis, data) in run.traces {
            let x = if v2 {
                match &cols[axis] {
                    Column::Axis(v) => Arc::clone(v),
                    _ => return Err("Invalid saved axis".into()),
                }
            } else {
                Arc::clone(local.get(axis).ok_or("Invalid saved axis")?)
            };
            if checked.insert(axis)
                && (x
                    .iter()
                    .any(|v| !v.is_finite() || *v < run.start || *v > run.end)
                    || x.windows(2).any(|v| v[0] > v[1]))
            {
                return Err("Invalid saved waveform coordinates".into());
            }
            let y = if v2 {
                let id = entry_id(&data)?;
                let count = uses.get_mut(&id).ok_or("Invalid saved value column")?;
                *count -= 1;
                match &mut cols[id] {
                    Column::Axis(v) => Values::analog(v.to_vec()),
                    Column::Samples(value) => if *count == 0 {
                        value.take()
                    } else {
                        value.clone()
                    }
                    .ok_or("Missing saved samples")?,
                }
            } else {
                json_values(data, &kind)?
            };
            if x.len()
                != match &y {
                    Values::Analog(v) => v.len(),
                    Values::Logic(v) => v.len(),
                }
            {
                return Err("WVS signal length mismatch".into());
            }
            signals.push(Signal { name, x, y });
        }
        datasets.push(Dataset {
            name: workspace_title(run.name, &signals, &run.port_impedances)?,
            unit: run.unit,
            signals,
        });
        let mut view = run.view;
        crate::grouping::normalize_saved_lanes(
            &mut view.group_lanes,
            datasets.last().unwrap().signals.len(),
        )?;
        views.push(view);
    }
    Ok(LegacySession {
        datasets,
        active: doc.active,
        views,
    })
}

pub fn read_legacy_session(path: &Path) -> Result<LegacySession, String> {
    let read = || -> Result<LegacySession, String> {
        let mut file = File::open(path).map_err(err)?;
        let mut prefix = [0; 4];
        file.read_exact(&mut prefix).map_err(err)?;
        file.seek(SeekFrom::Start(0)).map_err(err)?;
        if &prefix == b"PK\x03\x04" {
            let mut zip = ZipArchive::new(file).map_err(err)?;
            let doc = serde_json::from_reader(BufReader::new(
                zip.by_name("workspace.json").map_err(err)?,
            ))
            .map_err(err)?;
            from_document(doc, Some(zip))
        } else {
            let file = BufReader::new(file);
            let doc = if prefix.starts_with(&[0x1f, 0x8b]) {
                serde_json::from_reader(BufReader::new(MultiGzDecoder::new(file)))
            } else {
                serde_json::from_reader(file)
            }
            .map_err(err)?;
            from_document(doc, None)
        }
    };
    read().map_err(|e| format!("{}: {e}", path.display()))
}

/// Save a self-contained workspace with the same compressed v2 columns as v0.5.
pub fn write_portable_session(
    path: &Path,
    runs: &[(&Dataset, LegacyView)],
    active: usize,
) -> Result<(), String> {
    use std::io::{BufWriter, Write};
    use zip::{write::SimpleFileOptions, CompressionMethod, ZipWriter};
    if active >= runs.len() {
        return Err("Invalid active workspace run".into());
    }
    let parent = path
        .parent()
        .filter(|p| !p.as_os_str().is_empty())
        .unwrap_or(Path::new("."));
    let mut tmp = tempfile::NamedTempFile::new_in(parent).map_err(err)?;
    let compression = SimpleFileOptions::default()
        .compression_method(CompressionMethod::Deflated)
        .compression_level(Some(1))
        .large_file(true);
    let mut archive = ZipWriter::new(tmp.as_file_mut());
    let mut manifest = Vec::new();
    let mut descriptors = Vec::<(&str, usize)>::new();
    let mut axes = HashMap::<(*const f64, usize), usize>::new();
    let write_doubles = |v: &[f64], archive: &mut ZipWriter<&mut File>| -> Result<(), String> {
        let mut block = Vec::with_capacity(64 * 1024);
        for chunk in v.chunks(8192) {
            block.clear();
            for x in chunk {
                block.extend_from_slice(&x.to_le_bytes())
            }
            archive.write_all(&block).map_err(err)?;
        }
        Ok(())
    };
    for (d, view) in runs {
        if d.signals.is_empty()
            || view.selected.iter().any(|idx| *idx >= d.signals.len())
            || !view.left.is_finite()
            || !view.right.is_finite()
            || view.left >= view.right
            || view.cursors.iter().flatten().any(|v| !v.is_finite())
        {
            return Err("Invalid portable session view".into());
        }
        let mut traces = Vec::new();
        let (mut start, mut end) = (f64::INFINITY, f64::NEG_INFINITY);
        for s in &d.signals {
            let len = s.x.len();
            let key = (s.x.as_ptr(), len);
            let axis = if let Some(&i) = axes.get(&key) {
                i
            } else {
                if s.x.iter().any(|t| !t.is_finite()) || s.x.windows(2).any(|v| v[0] > v[1]) {
                    return Err(format!("Invalid waveform coordinates for {}", s.name));
                }
                let i = descriptors.len();
                archive
                    .start_file(format!("columns/{i}"), compression)
                    .map_err(err)?;
                write_doubles(&s.x, &mut archive)?;
                descriptors.push(("double", len));
                axes.insert(key, i);
                i
            };
            if let (Some(&a), Some(&b)) = (s.x.first(), s.x.last()) {
                start = start.min(a);
                end = end.max(b);
            }
            let data = descriptors.len();
            archive
                .start_file(format!("columns/{data}"), compression)
                .map_err(err)?;
            let (kind, ty) = match &s.y {
                Values::Analog(v) if v.len() == len => {
                    write_doubles(v, &mut archive)?;
                    ("analog", "double")
                }
                Values::Logic(v) if v.len() == len => {
                    let bus = v.max_width() > 1;
                    let mut output = BufWriter::with_capacity(128 * 1024, &mut archive);
                    for word in v.iter() {
                        if word.is_empty() || !word.as_bytes().iter().all(|b| b"01xz".contains(b)) {
                            return Err(format!(
                                "Signal {} contains a state outside the v0.5 four-state encoding",
                                s.name
                            ));
                        }
                        output.write_all(word.as_bytes()).map_err(err)?;
                        if bus {
                            output.write_all(b"\n").map_err(err)?
                        }
                    }
                    output.flush().map_err(err)?;
                    if bus {
                        ("bus", "bus")
                    } else {
                        ("digital", "digital")
                    }
                }
                _ => return Err(format!("Sample count mismatch for {}", s.name)),
            };
            descriptors.push((ty, len));
            traces.push(serde_json::json!([s.name, kind, axis, data]));
        }
        if !start.is_finite() {
            start = 0.;
            end = 0.;
        }
        manifest.push(
            serde_json::json!({"name":d.name,"unit":d.unit,"start":start,"end":end,"traces":traces,
            "view":view,
            "sweep_parameters":{},"port_impedances":workspace_references(&d.name, &d.signals),"carrier_magnitude":null}),
        );
    }
    archive
        .start_file("workspace.json", compression)
        .map_err(err)?;
    serde_json::to_writer(&mut archive,&serde_json::json!({"version":2,"columns":descriptors,"runs":manifest,"active":active,"basket":[]})).map_err(err)?;
    archive.finish().map_err(err)?;
    tmp.persist(path).map_err(err)?;
    Ok(())
}
