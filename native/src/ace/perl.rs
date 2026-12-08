//! Run the user's Perl interpreter with an authenticated local connection to native ACE.
use std::{ffi::OsString, fs, path::Path, process::Command};

pub fn run(script: &Path, arg: &str, gui: bool) -> Result<i32, String> {
    let script = script
        .canonicalize()
        .map_err(|e| format!("{}: {e}", script.display()))?;
    let work = tempfile::tempdir().map_err(|e| e.to_string())?;
    let mut nonce = [0_u8; 24];
    getrandom::fill(&mut nonce).map_err(|e| e.to_string())?;
    let token: String = nonce.iter().map(|x| format!("{x:02x}")).collect();
    let server = work.path().join("server.tcl");
    fs::write(&server, include_str!("perl_server.tcl")).map_err(|e| e.to_string())?;
    fs::write(
        work.path().join("WaveformACE.pm"),
        include_str!("WaveformACE.pm"),
    )
    .map_err(|e| e.to_string())?;
    let mut include = OsString::from("-I");
    include.push(work.path());
    let child = Command::new("perl")
        .arg(include)
        .arg("-MWaveformACE")
        .arg(script)
        .env(
            "WVS_PERL_NATIVE",
            std::env::current_exe().map_err(|e| e.to_string())?,
        )
        .env("WVS_PERL_SERVER", server)
        .env("WVS_PERL_TOKEN", token)
        .env("WVS_PERL_ARG", arg)
        .env(
            "WVS_PERL_MODE",
            if gui { "-ace_gui" } else { "-ace_no_gui" },
        )
        .status()
        .map_err(|e| format!("could not run Perl: {e}"))?;
    Ok(child.code().unwrap_or(1))
}
