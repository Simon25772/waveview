const STATEYE_EXPORT: &str = r#"if {[catch {
    set f [sx_open_sim_file_read [lindex [glob source.stet*] 0]]
    sx_export_precision 17
    set out [open stateye.dat w]
    puts $out WVS_STATEYE_1
    set found 0
    for {set w [sx_first_wave $f]} {$w ne "NULL"} {set w [sx_next_wave $w]} {
        set name [sx_get_name $w]
        if {![regexp -nocase {^(stateye|ber)-[0-9]+$} $name]} {continue}
        sx_export_data matrix.dat $name
        puts $out [list MATRIX $name]
        set src [open matrix.dat r]; fcopy $src $out; close $src
        puts $out ""; incr found
    }
    close $out
    if {!$found} {error "no stateye voltage/time matrix"}
} why]} {puts stderr $why; exit 1}
exit
"#;
const OCEAN_EXPORT: &str = r#"
openResults(getWorkingDir())
out = outfile("trace-data.tsv" "w")
foreach(res results()
  selectResult(res)
  foreach(name outputs()
    wave = getData(name)
    when(drIsWaveform(wave)
      xv = drGetWaveformXVec(wave)
      yv = drGetWaveformYVec(wave)
      n = drVectorLength(xv)
      when(n > 0 && numberp(drGetElem(yv 0))
        fprintf(out "TRACE\t%s\t%L\n" name res)
        for(i 0 n - 1
          fprintf(out "POINT\t%.17g\t%.17g\n" drGetElem(xv i) drGetElem(yv i))
        )
        fprintf(out "END\n")
      )
    )
  )
)
close(out)
exit()
"#;
const WDF_EXPORT: &str = r#"if {[catch {
    set dataFile [lindex [glob source.*] 0]
    if {[file extension $dataFile] eq ".wdf"} {
        sx_open_wdf $dataFile
    } else {
        set handle [sx_open_sim_file_read $dataFile]
        sx_current_sim_file $handle
    }
    sx_export_precision 17
    sx_export_data trace-table.dat * -radix binary
} reason]} {
    puts stderr $reason
    exit 1
}
exit
"#;
use super::{analog, hdl, table, vcd, Dataset};
use std::{
    collections::HashMap,
    env,
    ffi::OsStr,
    fs,
    io::{Read, Seek, SeekFrom},
    path::{Path, PathBuf},
    process::{Command, Stdio},
    sync::Arc,
    time::{Duration, Instant},
};
fn error(e: impl std::fmt::Display) -> String {
    e.to_string()
}
pub(crate) fn exe(name: &str) -> Result<PathBuf, String> {
    let mut dirs: Vec<_> = env::var_os("PATH")
        .map(|v| env::split_paths(&v).collect())
        .unwrap_or_default();
    let vendor = match name {
        "fsdb2vcd" => Some(("VERDI_HOME", "bin")),
        "vpd2vcd" => Some(("VCS_HOME", "bin")),
        "wv" => Some(("WAVEVIEW_HOME", "bin")),
        "ocean" => Some(("CDS_INST_DIR", "tools/dfII/bin")),
        _ => None,
    };
    if let Some((var, subdir)) = vendor {
        if let Some(dir) = env::var_os(var) {
            dirs.push(PathBuf::from(dir).join(subdir))
        }
    }
    if let Some(home) = env::var_os("HOME") {
        dirs.push(PathBuf::from(home).join("Library/Application Support/Waveform Studio/bin"))
    }
    for d in dirs {
        let p = d.join(format!("{name}{}", env::consts::EXE_SUFFIX));
        if p.is_file() {
            return Ok(p);
        }
    }
    Err(format!(
        "此格式需要本机安装的 {name} 转换器，请将其加入 PATH。"
    ))
}

fn run<I, S>(tool: &str, root: &Path, args: I, stdin: Option<&Path>) -> Result<(), String>
where
    I: IntoIterator<Item = S>,
    S: AsRef<OsStr>,
{
    let log = root.join("converter.log");
    let stderr = fs::File::create(&log).map_err(error)?;
    let input = if let Some(p) = stdin {
        Stdio::from(fs::File::open(p).map_err(error)?)
    } else {
        Stdio::null()
    };
    let mut child = Command::new(exe(tool)?)
        .args(args)
        .current_dir(root)
        .stdin(input)
        .stdout(Stdio::null())
        .stderr(stderr)
        .spawn()
        .map_err(error)?;
    let start = Instant::now();
    loop {
        if let Some(status) = child.try_wait().map_err(error)? {
            if status.success() {
                return Ok(());
            }
            let mut f = fs::File::open(&log).map_err(error)?;
            let len = f.metadata().map_err(error)?.len();
            f.seek(SeekFrom::Start(len.saturating_sub(8192)))
                .map_err(error)?;
            let mut message = Vec::new();
            f.read_to_end(&mut message).map_err(error)?;
            return Err(format!(
                "{tool} 转换失败 ({status}): {}",
                String::from_utf8_lossy(&message).trim()
            ));
        }
        if start.elapsed() > Duration::from_secs(600) {
            let _ = child.kill();
            let _ = child.wait();
            return Err(format!("{tool} 转换超时"));
        }
        std::thread::sleep(Duration::from_millis(25));
    }
}

fn stage(src: &Path, dest: &Path) -> Result<(), String> {
    // Vendor tools require an isolated results directory with the original filenames.
    #[cfg(unix)]
    {
        std::os::unix::fs::symlink(src, dest).map_err(error)
    }
    #[cfg(not(unix))]
    {
        fs::copy(src, dest).map(|_| ()).map_err(error)
    }
}

fn ocean(data: &str) -> Result<Vec<Dataset>, String> {
    let mut ids = HashMap::new();
    let mut plots = Vec::<Dataset>::new();
    let mut current = None;
    let mut points = Vec::<(f64, f64)>::new();
    for line in data.lines() {
        let parts: Vec<_> = line.split('\t').collect();
        match parts.as_slice() {
            ["TRACE", name, analysis] if current.is_none() => current = Some((*name, *analysis)),
            ["POINT", x, y] if current.is_some() => {
                let x = super::number(x)?;
                let y = super::number(y)?;
                if !x.is_finite() {
                    return Err("Invalid OCEAN coordinate".into());
                }
                points.push((x, y));
            }
            ["END"] if current.is_some() && !points.is_empty() => {
                let (name, analysis) = current.take().unwrap();
                if points.windows(2).any(|r| r[0].0 > r[1].0) {
                    points.sort_by(|a, b| a.0.total_cmp(&b.0))
                }
                let (x, y): (Vec<_>, Vec<_>) = points.drain(..).unzip();
                let plot = *ids.entry(analysis).or_insert_with(|| {
                    let i = plots.len();
                    let unit = match analysis {
                        "tran" => "s",
                        "ac" | "noise" => "Hz",
                        _ => "sweep",
                    };
                    plots.push(Dataset {
                        name: analysis.into(),
                        unit: unit.into(),
                        signals: vec![],
                    });
                    i
                });
                plots[plot]
                    .signals
                    .push(analog(name.into(), &Arc::from(x), y));
            }
            _ => return Err("Malformed OCEAN export".into()),
        }
    }
    if plots.is_empty() || current.is_some() {
        return Err("Incomplete OCEAN scalar waveform export".into());
    }
    Ok(plots)
}

pub(super) fn read(path: &Path, ext: &str) -> Result<Vec<Dataset>, String> {
    let path = fs::canonicalize(path).map_err(error)?;
    let tmp = tempfile::tempdir().map_err(error)?;
    let root = tmp.path();
    let name = path
        .file_name()
        .unwrap_or_default()
        .to_string_lossy()
        .into_owned();
    match ext {
        "fsdb" | "vpd" => {
            let out = root.join("waves.vcd");
            let mut args = vec![path.as_os_str()];
            let tool = if ext == "fsdb" {
                args.push(OsStr::new("-o"));
                "fsdb2vcd"
            } else {
                "vpd2vcd"
            };
            args.push(out.as_os_str());
            run(tool, root, args, None)?;
            vcd::read(&fs::read_to_string(out).map_err(error)?, name)
        }
        "wdb" => {
            let out = root.join("waves.fst");
            run(
                "wdbcvt",
                root,
                [
                    OsStr::new("-in"),
                    path.as_os_str(),
                    OsStr::new("-fst"),
                    out.as_os_str(),
                ],
                None,
            )?;
            let mut plots = hdl::read(&out)?;
            for d in &mut plots {
                d.name = name.clone();
            }
            Ok(plots)
        }
        "psfxl" => {
            let main = path.with_extension("");
            let log = path.with_file_name("logFile");
            if !main.is_file() || !log.is_file() {
                return Err("PSFXL 需要同一目录的 PSF 主文件和 Spectre logFile。".into());
            }
            let mut sig = main.as_os_str().to_os_string();
            sig.push(".sig");
            let sig = PathBuf::from(sig);
            for p in [&path, &main, &log, &sig] {
                if p.is_file() {
                    stage(p, &root.join(p.file_name().unwrap()))?
                }
            }
            let script = root.join("export.ocn");
            fs::write(&script, OCEAN_EXPORT).map_err(error)?;
            run("ocean", root, ["-nograph"], Some(&script))?;
            ocean(&fs::read_to_string(root.join("trace-data.tsv")).map_err(error)?)
        }
        ext if ext
            .strip_prefix("stet")
            .is_some_and(|n| !n.is_empty() && n.bytes().all(|b| b.is_ascii_digit())) =>
        {
            stage(&path, &root.join(format!("source.{ext}")))?;
            fs::write(root.join("export.tcl"), STATEYE_EXPORT).map_err(error)?;
            run("wv", root, ["-ace_no_gui", "export.tcl"], None)?;
            stat_eye(&fs::read_to_string(root.join("stateye.dat")).map_err(error)?)
        }
        "wdf" => {
            stage(&path, &root.join("source.wdf"))?;
            fs::write(root.join("export.tcl"), WDF_EXPORT).map_err(error)?;
            run("wv", root, ["-ace_no_gui", "export.tcl"], None)?;
            table::read(
                &fs::read_to_string(root.join("trace-table.dat")).map_err(error)?,
                name,
            )
        }
        _ => Err(format!("Unsupported converter format {ext}")),
    }
}

pub(super) fn stat_eye(src: &str) -> Result<Vec<Dataset>, String> {
    let mut matrices = Vec::<(&str, Vec<(f64, Vec<f64>, Vec<f64>)>)>::new();
    for s in src.lines().map(str::trim) {
        if s.is_empty()
            || s == "WVS_STATEYE_1"
            || s.starts_with("#[")
            || s.to_ascii_lowercase().starts_with("#format 2dsweep y")
        {
            continue;
        }
        if let Some(name) = s.strip_prefix("MATRIX ") {
            let valid = name.rsplit_once('-').is_some_and(|(family, id)| {
                matches!(family.to_ascii_lowercase().as_str(), "stateye" | "ber")
                    && id.parse::<usize>().is_ok()
            });
            if !valid || matrices.iter().any(|(key, _)| *key == name) {
                return Err("Invalid HSPICE StatEye matrix name".into());
            }
            matrices.push((name, vec![]));
            continue;
        }
        let (name, sweeps) = matrices
            .last_mut()
            .ok_or("Missing StatEye matrix declaration")?;
        if let Some(volts) = s.strip_prefix("#sweep ") {
            let v = super::number(volts.trim())?;
            if !v.is_finite() || sweeps.iter().any(|(k, _, _)| *k == v) {
                return Err("Invalid StatEye voltage coordinate".into());
            }
            sweeps.push((v, vec![], vec![]));
            continue;
        }
        let row: Vec<_> = s.split_whitespace().collect();
        if row.len() != 2 {
            return Err("Invalid StatEye row".into());
        }
        if row[0].eq_ignore_ascii_case("time") {
            if row[1] != *name {
                return Err("Mismatched StatEye matrix header".into());
            }
            continue;
        }
        let (_, axis, y) = sweeps
            .last_mut()
            .ok_or("Missing StatEye voltage coordinate")?;
        let t = super::number(row[0])?;
        let v = super::number(row[1])?;
        if !t.is_finite() || axis.last().is_some_and(|&prev| t <= prev) || !(0.0..=1.0).contains(&v)
        {
            return Err("Invalid StatEye time or probability".into());
        }
        axis.push(t);
        y.push(v);
    }
    for (_, part) in &mut matrices {
        part.sort_by(|a, b| a.0.total_cmp(&b.0));
    }
    let first = matrices
        .first()
        .and_then(|m| m.1.first())
        .ok_or("No StatEye samples")?;
    let axis: Arc<[f64]> = first.1.clone().into();
    if axis.len() < 2 {
        return Err("StatEye capture has no time interval".into());
    }
    let volts: Vec<_> = matrices[0].1.iter().map(|r| r.0).collect();
    let mut out: Vec<_> = volts
        .iter()
        .map(|y| Dataset {
            name: format!("StatEye · Y={y}"),
            unit: "s".into(),
            signals: vec![],
        })
        .collect();
    for (name, rows) in matrices {
        if rows.len() != volts.len() {
            return Err("Different StatEye voltage grids".into());
        }
        for (i, (v, x, y)) in rows.into_iter().enumerate() {
            if volts[i] != v || *axis != *x {
                return Err("Different StatEye sweep grids".into());
            }
            out[i].signals.push(analog(name.into(), &axis, y));
        }
    }
    Ok(out)
}
