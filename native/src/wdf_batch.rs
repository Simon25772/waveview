//! Vendor WDF batch compression. Each file is converted in isolation and published after validation.
use std::{
    ffi::OsString,
    fs::{self, File},
    io::{Read, Seek, SeekFrom},
    path::{Path, PathBuf},
    process::{Command, Stdio},
    time::{Duration, Instant},
};
use tempfile::{NamedTempFile, TempDir};

fn error(e: impl std::fmt::Display) -> String {
    e.to_string()
}

fn checked_options(
    mode: u8,
    current: Option<&str>,
    voltage: Option<&str>,
) -> Result<Vec<String>, String> {
    if mode > 2 {
        return Err("压缩模式必须为 0、1 或 2".into());
    }
    let mut flags = vec!["-c".into(), "-r".into(), mode.to_string()];
    for (flag, value) in [("-ri", current), ("-rv", voltage)] {
        if let Some(value) = value {
            // Only numeric literals with an optional engineering suffix go into a vendor option.
            if !value
                .chars()
                .all(|c| c.is_ascii_alphanumeric() || matches!(c, '+' | '-' | '.' | 'µ' | 'μ'))
            {
                return Err(format!("{flag} 需要非负有限工程数值"));
            }
            let tolerance = crate::io::engineering(value)?;
            if tolerance < 0. || !tolerance.is_finite() {
                return Err(format!("{flag} 需要非负有限工程数值"));
            }
            flags.push(flag.into());
            flags.push(value.into());
        }
    }
    Ok(flags)
}

fn validate_host(host: &str) -> Result<(), String> {
    let mut words = host.split('@');
    let valid = |s: &str| {
        !s.is_empty()
            && s.bytes()
                .next()
                .is_some_and(|b| b.is_ascii_alphanumeric() || b == b'_')
            && s.bytes()
                .all(|b| b.is_ascii_alphanumeric() || matches!(b, b'_' | b'.' | b'-'))
    };
    if !valid(words.next().unwrap_or(""))
        || words.next().is_some_and(|w| !valid(w))
        || words.next().is_some()
    {
        return Err("SSH 主机应为 SSH 别名或 user@host".into());
    }
    Ok(())
}
fn quote(s: &str) -> String {
    format!("'{}'", s.replace('\'', "'\"'\"'"))
}

fn execute(command: &mut Command, tool: &str) -> Result<(), String> {
    let mut stderr = tempfile::tempfile().map_err(error)?;
    let mut child = command
        .stderr(stderr.try_clone().map_err(error)?)
        .spawn()
        .map_err(|e| format!("{tool}: {e}"))?;
    let now = Instant::now();
    loop {
        if let Some(status) = child.try_wait().map_err(error)? {
            if status.success() {
                return Ok(());
            }
            let size = stderr.metadata().map_err(error)?.len();
            stderr
                .seek(SeekFrom::Start(size.saturating_sub(8192)))
                .map_err(error)?;
            let mut text = Vec::new();
            stderr.read_to_end(&mut text).map_err(error)?;
            return Err(format!(
                "{tool} 转换失败 ({status}): {}",
                String::from_utf8_lossy(&text).trim()
            ));
        }
        if now.elapsed() >= Duration::from_secs(600) {
            let _ = child.kill();
            let _ = child.wait();
            return Err(format!("{tool} 转换超时"));
        }
        std::thread::sleep(Duration::from_millis(25));
    }
}

// Some vendor shell wrappers split or reinterpret filenames even when the caller supplies a single argv item.
// Preserve the waveform-format suffix in a private working directory, and publish under the original basename.
fn staged_name(source: &Path) -> String {
    source
        .extension()
        .and_then(|s| s.to_str())
        .filter(|s| !s.is_empty() && s.len() <= 32 && s.bytes().all(|b| b.is_ascii_alphanumeric()))
        .map_or_else(|| "waveform".into(), |ext| format!("waveform.{ext}"))
}
fn remote(host: &str, source: &Path, output: &File, flags: &[String]) -> Result<(), String> {
    validate_host(host)?;
    let name = staged_name(source);
    let options = flags
        .iter()
        .map(|opt| quote(opt))
        .collect::<Vec<_>>()
        .join(" ");
    let input = quote(&format!("./{name}"));
    let result = quote(&format!("./{name}.wdf"));
    let script=format!(
        "set -eu; umask 077; d=$(mktemp -d); trap 'rm -rf -- \"$d\"' EXIT; cd \"$d\"; cat > {input}; \
         if command -v wv >/dev/null 2>&1; then tool=wv; else tool=\"${{WAVEVIEW_HOME:?wv is not on PATH}}/bin/wv\"; fi; \
         \"$tool\" {options} {input} >&2; test -s {result}; cat {result}"
    );
    let mut command = Command::new("ssh");
    command
        .args(["-T", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", host])
        .arg(format!("sh -c {}", quote(&script)))
        .stdin(File::open(source).map_err(error)?)
        .stdout(output.try_clone().map_err(error)?);
    execute(&mut command, "ssh/wv")
}

fn expand(path: &Path) -> PathBuf {
    if let Ok(suffix) = path.strip_prefix("~") {
        if let Some(home) = std::env::var_os("HOME").or_else(|| std::env::var_os("USERPROFILE")) {
            return PathBuf::from(home).join(suffix);
        }
    }
    path.to_owned()
}
pub fn convert(
    source: &Path,
    mode: u8,
    current: Option<&str>,
    voltage: Option<&str>,
    ssh_host: Option<&str>,
) -> Result<PathBuf, String> {
    let flags = checked_options(mode, current, voltage)?;
    if let Some(host) = ssh_host {
        validate_host(host)?;
    }
    let source = expand(source)
        .canonicalize()
        .map_err(|e| format!("{}: {e}", source.display()))?;
    if !source.is_file() {
        return Err(format!("输入不是波形文件：{}", source.display()));
    }
    if source
        .extension()
        .is_some_and(|e| e.eq_ignore_ascii_case("wdf"))
    {
        return Err("WDF 批处理需要其他格式的波形输入".into());
    }
    let parent = source.parent().ok_or("输入路径无父目录")?;
    let name = source.file_name().ok_or("缺少输入文件名")?;
    let mut outname = OsString::from(name);
    outname.push(".wdf");
    let target = parent.join(&outname);
    let staged = NamedTempFile::new_in(parent).map_err(error)?;
    if let Some(host) = ssh_host {
        remote(host, &source, staged.as_file(), &flags)?;
    } else {
        let workspace = TempDir::new_in(parent).map_err(error)?;
        let exe = crate::io::converter_path("wv")?
            .canonicalize()
            .map_err(error)?;
        let staged_input = staged_name(&source);
        fs::copy(&source, workspace.path().join(&staged_input)).map_err(error)?;
        let mut child = Command::new(exe);
        child
            .args(&flags)
            .arg(Path::new(".").join(&staged_input))
            .current_dir(workspace.path())
            .stdin(Stdio::null())
            .stdout(Stdio::null());
        execute(&mut child, "wv")?;
        fs::copy(
            workspace.path().join(format!("{staged_input}.wdf")),
            staged.path(),
        )
        .map_err(|e| format!("WaveView 未生成 WDF：{e}"))?;
    }
    let mut header = [0; 3];
    let mut input = File::open(staged.path()).map_err(error)?;
    if input.read_exact(&mut header).is_err() || &header != b"WDF" {
        return Err("原厂批处理未生成有效的 WDF 文件".into());
    }
    drop(input);
    staged.persist(&target).map_err(error)?;
    Ok(target)
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn flags_hosts_and_quoted_filenames() {
        assert_eq!(
            checked_options(2, Some("3u"), Some("2m")).unwrap(),
            ["-c", "-r", "2", "-ri", "3u", "-rv", "2m"]
        );
        for value in ["1;exit", "-0.1", "1e501", "NaN"] {
            assert!(checked_options(0, Some(value), None).is_err());
        }
        for host in ["lab-4", "user@b04"] {
            validate_host(host).unwrap();
        }
        for host in ["-proxy", "a@b@c", "a;true", "a@-host"] {
            assert!(validate_host(host).is_err());
        }
        assert_eq!(quote("./a'b.raw"), "'./a'\"'\"'b.raw'");
    }
}
