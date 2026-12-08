use std::path::Path;
use std::sync::Arc;

mod liberty;
mod line_model;
mod logic;
mod psf;
mod psfbin;
pub use logic::LogicSamples;
mod ade;
mod characterization;
mod citi;
mod convert;
pub(crate) use convert::exe as converter_path;
pub(crate) use table::engineering;
mod csdf;
mod csv;
mod hdl;
mod hspice;
mod legacy;
mod mat;
mod raw;
mod scope;
pub use mat::write_mat;
mod spice_table;
mod stimulus;
mod table;
mod touchstone;
mod vcd;
mod writers;
pub use writers::write_traces;
mod vector;
pub use legacy::{read_legacy_session, write_portable_session, LegacyView};

#[derive(Debug, Clone)]
pub enum Values {
    Analog(Arc<Vec<f64>>),
    Logic(LogicSamples),
}

impl Values {
    pub fn analog(values: Vec<f64>) -> Self {
        Self::Analog(Arc::new(values))
    }
}

#[derive(Debug, Clone)]
pub struct Signal {
    pub name: String,
    pub x: Arc<[f64]>,
    pub y: Values,
}

#[derive(Debug, Clone)]
pub struct Dataset {
    pub name: String,
    pub unit: String,
    pub signals: Vec<Signal>,
}

/// Read the sweep conditions encoded in the plot titles emitted by the waveform readers.
pub fn sweep_parameters(title: &str) -> Vec<(String, f64)> {
    let Some((_, text)) = title.rsplit_once(" · ") else {
        return vec![];
    };
    text.split(',')
        .map(|field| {
            let (k, v) = field.trim().split_once('=')?;
            Some((k.to_owned(), v.parse().ok()?))
        })
        .collect::<Option<_>>()
        .unwrap_or_default()
}

pub fn load(path: &Path) -> Result<Vec<Dataset>, String> {
    let ext = path
        .extension()
        .and_then(|s| s.to_str())
        .unwrap_or("")
        .to_ascii_lowercase();
    if let Some(name) = path.file_name().and_then(|s| s.to_str()) {
        if name.eq_ignore_ascii_case("logFile") || name.eq_ignore_ascii_case("runObjFile") {
            return ade::read(path, name.eq_ignore_ascii_case("logFile"))
                .map_err(|e| format!("{}: {e}", path.display()));
        }
    }
    if ext == "gz" {
        let tmp = tempfile::tempdir().map_err(|e| e.to_string())?;
        let filename = path.file_stem().ok_or("Missing compressed file name")?;
        let dest = tmp.path().join(filename);
        let decompress = || -> std::io::Result<()> {
            let source = std::fs::File::open(path)?;
            let mut gzip = flate2::read::MultiGzDecoder::new(std::io::BufReader::new(source));
            let mut target = std::io::BufWriter::new(std::fs::File::create(&dest)?);
            std::io::copy(&mut gzip, &mut target)?;
            std::io::Write::flush(&mut target)
        };
        decompress().map_err(|e| format!("{}: {e}", path.display()))?;
        return load(&dest).map_err(|e| format!("{}: {e}", path.display()));
    }
    if matches!(ext.as_str(), "wdb" | "vpd" | "fsdb" | "psfxl" | "wdf")
        || ext
            .strip_prefix("stet")
            .is_some_and(|v| !v.is_empty() && v.bytes().all(|b| b.is_ascii_digit()))
    {
        return convert::read(path, &ext).map_err(|e| format!("{}: {e}", path.display()));
    }
    if matches!(ext.as_str(), "fst" | "ghw") {
        return hdl::read(path).map_err(|e| format!("{}: {e}", path.display()));
    }
    if ext == "raw" {
        return raw::read_path(path).map_err(|e| format!("{}: {e}", path.display()));
    }
    if ext == "wvs" {
        return read_legacy_session(path).map(|session| session.datasets);
    }
    let bytes = std::fs::read(path).map_err(|e| format!("{}: {e}", path.display()))?;
    let name = path
        .file_name()
        .map_or_else(String::new, |s| s.to_string_lossy().into_owned());
    let suffix = ext.trim_start_matches(|c: char| c.is_ascii_alphabetic());
    let prefix = &ext[..ext.len() - suffix.len()];
    let result = if ext == "info" {
        psf::operating_points(text(&bytes)?)
    } else if ext == "annotate" {
        spice_table::variation(text(&bytes)?)
    } else if prefix == "ic" && suffix.parse::<usize>().is_ok() {
        spice_table::saved_op(
            text(&bytes)?,
            path.file_stem()
                .unwrap_or_default()
                .to_string_lossy()
                .into_owned(),
        )
    } else if ext == "wzo" {
        line_model::wzo(text(&bytes)?)
    } else if matches!(ext.as_str(), "rlc" | "rlgc") {
        line_model::rlgc(text(&bytes)?)
    } else if matches!(ext.as_str(), "vec" | "vector") {
        vector::read(text(&bytes)?, name)
    } else if ext == "lib" {
        liberty::read(text(&bytes)?)
    } else if ext == "ibs" {
        characterization::ibis(text(&bytes)?)
    } else if ext == "wsf"
        || bytes[..bytes.len().min(224)]
            .windows(12)
            .any(|s| s.eq_ignore_ascii_case(b"\"WSFversion\""))
    {
        characterization::wsf(text(&bytes)?, name)
    } else if bytes
        .get(..16)
        .is_some_and(|v| v.eq_ignore_ascii_case(b";! output_format"))
    {
        table::indexed_out(text(&bytes)?)
    } else if ext == "mat" {
        mat::read(&bytes)
    } else if matches!(ext.as_str(), "sp" | "cir" | "pwl") || bytes.starts_with(b"#format stimulus")
    {
        stimulus::read(text(&bytes)?)
    } else if ext == "wfm" {
        scope::tek(
            &bytes,
            path.file_stem()
                .unwrap_or_default()
                .to_string_lossy()
                .into_owned(),
        )
    } else if ext == "trc" {
        scope::lecroy(
            &bytes,
            path.file_stem()
                .unwrap_or_default()
                .to_string_lossy()
                .into_owned(),
        )
    } else if ext == "bin" {
        scope::keysight(&bytes)
    } else if matches!(ext.as_str(), "csdf" | "csd") || bytes.starts_with(b"#H") {
        csdf::read(text(&bytes)?)
    } else if matches!(ext.as_str(), "cti" | "citi") || bytes.starts_with(b"CITIFILE") {
        citi::read(text(&bytes)?)
    } else if !suffix.is_empty()
        && suffix.bytes().all(|b| b.is_ascii_digit())
        && matches!(prefix, "ma" | "mt" | "ms" | "mct" | "mc")
        || ext == "mt"
        || path
            .file_stem()
            .and_then(|s| s.to_str())
            .is_some_and(|s| s.to_ascii_lowercase().ends_with(".mt"))
            && (ext == "all" || ext.trim_start_matches('a').parse::<usize>().is_ok())
    {
        spice_table::measure(text(&bytes)?)
    } else if matches!(ext.as_str(), "print" | "lis")
        || prefix == "printpn"
        || ext == "out"
            && bytes[..bytes.len().min(512)]
                .windows(6)
                .any(|w| w.eq_ignore_ascii_case(b"PSpice"))
    {
        spice_table::print(text(&bytes)?)
    } else if matches!(
        ext.as_str(),
        "dat" | "txt" | "out" | "table" | "tbl" | "prn"
    ) || bytes.starts_with(b"#format ")
    {
        table::read(text(&bytes)?, name)
    } else if ext == "raw" || bytes.starts_with(b"Title:") {
        raw::read(&bytes)
    } else if bytes.len() >= 12 && &bytes[bytes.len() - 12..bytes.len() - 4] == b"Clarissa" {
        psfbin::read(&bytes, name)
    } else if ext == "psf"
        || bytes
            .get(..128.min(bytes.len()))
            .is_some_and(|b| b.starts_with(b"HEADER") || b.starts_with(b"\xef\xbb\xbfHEADER"))
    {
        let src = text(&bytes)?;
        psf::read(src, name).or_else(|e| {
            if matches!(ext.as_str(), "psfascii" | "dc") {
                psf::operating_points(src)
            } else {
                Err(e)
            }
        })
    } else if ext == "vcd" {
        vcd::read(text(&bytes)?, name)
    } else if matches!(ext.as_str(), "csv" | "tsv") {
        csv::read(text(&bytes)?, name, if ext == "csv" { ',' } else { '\t' })
    } else if (!suffix.is_empty()
        && suffix.bytes().all(|c| c.is_ascii_digit())
        && matches!(prefix, "tr" | "ac" | "sw" | "hb" | "pn"))
        || bytes.starts_with(b"\x04\0\0\0")
    {
        hspice::read(&bytes, prefix)
    } else if ext == "ts" || ext.starts_with('s') && ext.ends_with('p') {
        touchstone::read(text(&bytes)?, &ext)
    } else {
        Err(format!("Unsupported waveform format: {ext}"))
    };
    result.map_err(|e| format!("{}: {e}", path.display()))
}

fn text(bytes: &[u8]) -> Result<&str, String> {
    std::str::from_utf8(bytes.strip_prefix(b"\xef\xbb\xbf").unwrap_or(bytes))
        .map_err(|e| format!("Invalid UTF-8: {e}"))
}

fn number(s: &str) -> Result<f64, String> {
    s.parse()
        .or_else(|_| {
            if s.contains(['d', 'D']) {
                s.replace(['d', 'D'], "e").parse().map_err(|_| ())
            } else {
                Err(())
            }
        })
        .map_err(|_| format!("Invalid number: {s}"))
}

fn analog(name: String, x: &Arc<[f64]>, y: Vec<f64>) -> Signal {
    Signal {
        name,
        x: Arc::clone(x),
        y: Values::analog(y),
    }
}

// Materialize the same named Cartesian and polar channels as the original viewer.
fn complex(name: &str, x: &Arc<[f64]>, re: Vec<f64>, im: Vec<f64>) -> Vec<Signal> {
    let mag = re.iter().zip(&im).map(|(a, b)| a.hypot(*b)).collect();
    let deg = re
        .iter()
        .zip(&im)
        .map(|(a, b)| b.atan2(*a).to_degrees())
        .collect();
    [("Re", re), ("Im", im), ("幅值", mag), ("相位 °", deg)]
        .into_iter()
        .map(|(suffix, v)| analog(format!("{name} · {suffix}"), x, v))
        .collect()
}

#[cfg(test)]
mod tests;
