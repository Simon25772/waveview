mod ace;
mod analysis;
mod demo;
mod export;
#[cfg(feature = "desktop")]
mod gui;
mod io;
mod measurements;
mod render;
mod session;
mod tools;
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
    let mut argument = String::new();
    while let Some(arg) = args.next() {
        match arg.to_str() {
            Some("-version" | "--version" | "-V") => {
                println!("Waveform Studio Rust {}", env!("CARGO_PKG_VERSION"));
                return Ok(());
            }
            Some("-h" | "--help") => {
                println!("waveview-rust [--x11] [FILE ...]\nwaveview-rust -ace_no_gui SCRIPT [-ace_cmd_arg ARG]\nwaveview-rust --bench FILE");
                return Ok(());
            }
            Some("--x11") => use_x11 = true,
            Some("-ace_no_gui") => {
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
    if let Some(script) = ace_script {
        return ace::run(&script, &argument);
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
