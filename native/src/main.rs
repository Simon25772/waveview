mod ace;
mod analysis;
mod browser;
mod compare;
mod demo;
mod export;
mod grouping;
#[cfg(feature = "desktop")]
mod gui;
mod io;
mod measurements;
mod pwl;
mod render;
mod session;
mod tools;
mod wdf_batch;
mod x11;

use std::path::{Path, PathBuf};
use std::time::Instant;

fn bench(path: &Path) -> Result<(), String> {
    let start = Instant::now();
    let sets = io::load(path)?;
    let opened = start.elapsed();
    let dataset = sets.first().ok_or("empty dataset")?;
    let signal = dataset.signals.first().ok_or("no signals")?;
    let (&left, &right) = signal.x.first().zip(signal.x.last()).ok_or("no samples")?;
    let start = Instant::now();
    let indices: Vec<_> = dataset
        .signals
        .iter()
        .map(render::TraceIndex::new)
        .collect();
    let indexed = start.elapsed();
    let start = Instant::now();
    let mut vertices = 0;
    let mut maximum = f64::NEG_INFINITY;
    for frame in 0..30 {
        let shift = (right - left) * (frame as f64) / 300.;
        for (s, index) in dataset.signals.iter().zip(&indices) {
            let points = index.visible(s, left + shift, right - shift, 1200);
            vertices += points.len();
            maximum = points.iter().fold(maximum, |peak, p| peak.max(p.y));
        }
    }
    println!(
        "{}",
        serde_json::json!({"traces":dataset.signals.len(),"samples_first":signal.x.len(),
        "open_seconds":opened.as_secs_f64(),"index_seconds":indexed.as_secs_f64(),"frames":30,
        "geometry_ms_per_frame":start.elapsed().as_secs_f64()*1000./30.,"vertices":vertices,
        "max_visible":maximum})
    );
    Ok(())
}

fn run() -> Result<(), String> {
    let mut args = std::env::args_os().skip(1);
    let mut paths = Vec::new();
    let mut use_x11 = false;
    let mut ace_script = None;
    let mut ace_gui = false;
    let mut perl = false;
    let mut console = false;
    let mut log = None;
    let mut view_session = None;
    let mut comparison = None;
    let mut fail_on_diff = false;
    let mut convert = false;
    let mut mode = None;
    let mut current_tol = None;
    let mut voltage_tol = None;
    let mut vendor_local = false;
    let mut vendor_host = None;
    let mut preferences = None;
    let mut argument = String::new();
    while let Some(arg) = args.next() {
        match arg.to_str() {
            Some("-version" | "--version" | "-V") => {
                println!("Waveform Studio Rust {}", env!("CARGO_PKG_VERSION"));
                return Ok(());
            }
            Some("-h" | "--help") => {
                println!("waveview-rust [--x11] [-console] [-wf FILE] [-x SESSION] [FILE ...]\nwaveview-rust (-ace_gui | -ace_no_gui | -ace_perl_gui | -ace_perl_no_gui) SCRIPT [-ace_cmd_arg ARG] [-spxrc FILE]\nwaveview-rust -compare RULE [REPORT.csv] [--fail-on-diff]\nwaveview-rust -c (--vendor-local | --vendor-ssh HOST) [-r 0|1|2] [-ri TOL] [-rv TOL] FILE ...\nwaveview-rust --bench FILE");
                return Ok(());
            }
            Some("-wf") => paths.push(PathBuf::from(
                args.next().ok_or("-wf requires a waveform file")?,
            )),
            Some("-x") => {
                view_session = Some(PathBuf::from(
                    args.next().ok_or("-x requires a session file")?,
                ))
            }
            Some("-console") => console = true,
            Some("-log") => {
                log = Some(PathBuf::from(
                    args.next().ok_or("-log requires a Tcl log file")?,
                ))
            }
            Some("-c") => convert = true,
            Some("-r") => {
                let raw = args.next().ok_or("-r requires a compression mode")?;
                mode = Some(
                    raw.to_str()
                        .ok_or("invalid mode")?
                        .parse::<u8>()
                        .map_err(|_| "invalid compression mode")?,
                );
            }
            Some("-ri") => {
                current_tol = Some(
                    args.next()
                        .ok_or("-ri requires a tolerance")?
                        .into_string()
                        .map_err(|_| "invalid tolerance")?,
                )
            }
            Some("-rv") => {
                voltage_tol = Some(
                    args.next()
                        .ok_or("-rv requires a tolerance")?
                        .into_string()
                        .map_err(|_| "invalid tolerance")?,
                )
            }
            Some("--vendor-local") => vendor_local = true,
            Some("--vendor-ssh") => {
                vendor_host = Some(
                    args.next()
                        .ok_or("--vendor-ssh requires a host")?
                        .into_string()
                        .map_err(|_| "invalid SSH host")?,
                )
            }
            Some("-compare") => {
                comparison = Some(PathBuf::from(
                    args.next().ok_or("-compare requires a rule file")?,
                ))
            }
            Some("--fail-on-diff") => fail_on_diff = true,
            Some("--x11") => use_x11 = true,
            Some("-spxrc") => preferences = Some(args.next().ok_or("missing preferences file")?),
            Some(
                mode @ ("-ace_no_gui" | "-ace_gui" | "-ace_perl_no_gui" | "-ace_perl_gui" | "-tcl"),
            ) => {
                ace_gui = !mode.ends_with("_no_gui");
                perl = mode.starts_with("-ace_perl_");
                ace_script = Some(PathBuf::from(args.next().ok_or("missing script name")?))
            }
            Some("-ace_cmd_arg") => {
                argument = args
                    .next()
                    .ok_or("missing script argument")?
                    .into_string()
                    .map_err(|_| "argument must be UTF-8")?
            }
            Some("--bench") => {
                return bench(Path::new(&args.next().ok_or("missing benchmark file")?))
            }
            Some("--") => {
                paths.extend(args.map(PathBuf::from));
                break;
            }
            Some(flag) if flag.starts_with('-') => {
                return Err(format!("unsupported option {flag}"))
            }
            _ => paths.push(PathBuf::from(arg)),
        }
    }
    if convert {
        if vendor_local == vendor_host.is_some()
            || paths.is_empty()
            || ace_script.is_some()
            || comparison.is_some()
            || view_session.is_some()
            || console
        {
            return Err("usage: -c (--vendor-local | --vendor-ssh HOST) [-r MODE] [-ri TOL] [-rv TOL] FILE ...".into());
        }
        for path in &paths {
            let output = wdf_batch::convert(
                path,
                mode.unwrap_or(0),
                current_tol.as_deref(),
                voltage_tol.as_deref(),
                vendor_host.as_deref(),
            )?;
            println!("{}", output.display());
        }
        return Ok(());
    }
    if vendor_host.is_some()
        || vendor_local
        || mode.is_some()
        || current_tol.is_some()
        || voltage_tol.is_some()
    {
        return Err("vendor and compression options require -c".into());
    }
    if let Some(rule) = comparison {
        if paths.len() > 1 || console || view_session.is_some() || ace_script.is_some() {
            return Err("usage: -compare RULE [REPORT.csv] [--fail-on-diff]".into());
        }
        let status = compare::run(&rule, paths.first().map(PathBuf::as_path), fail_on_diff)?;
        if status != 0 {
            std::process::exit(status);
        }
        return Ok(());
    }
    if fail_on_diff {
        return Err("--fail-on-diff requires -compare".into());
    }
    if let Some(session) = view_session {
        paths.insert(0, session);
    }
    if let Some(ref log) = log {
        let mut inputs: Vec<_> = paths.iter().map(PathBuf::as_path).collect();
        if let Some(ref file) = ace_script {
            inputs.push(file.as_path());
        }
        if let Some(ref rc) = preferences {
            inputs.push(Path::new(rc));
        }
        session::check_destination(log, inputs.into_iter())?;
        session::atomic_write(log, |f| {
            std::io::Write::write_all(f, b"# Waveform Studio Tcl log\n")
        })?;
        std::env::set_var("WVS_ACE_LOG", log);
        if ace_script.is_none() {
            console = true;
        }
    }
    if let Some(rc) = preferences {
        std::env::set_var("WAVEVIEW_SPXRC", rc);
    }
    if let Some(script) = ace_script {
        let status = if perl {
            ace::perl::run(&script, &argument, ace_gui)
        } else {
            ace::run(&script, &argument, ace_gui)
        }?;
        if status != 0 {
            std::process::exit(status);
        }
        return Ok(());
    }
    if console {
        let status = ace::console(&paths, &argument)?;
        if status != 0 {
            std::process::exit(status);
        }
        return Ok(());
    }
    if use_x11 || cfg!(target_os = "linux") && std::env::var_os("SSH_CONNECTION").is_some() {
        return x11::run(paths);
    }
    #[cfg(feature = "desktop")]
    {
        gui::run(paths)
    }
    #[cfg(not(feature = "desktop"))]
    {
        x11::run(paths)
    }
}

fn main() {
    if let Err(error) = run() {
        eprintln!("waveview-rust: {error}");
        std::process::exit(1);
    }
}
