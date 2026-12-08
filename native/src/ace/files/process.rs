use super::Answer;
use std::time::Duration;
#[cfg(unix)]
fn usage() -> Result<(f64, f64, f64), String> {
    let mut stats = std::mem::MaybeUninit::<libc::rusage>::uninit();
    if unsafe { libc::getrusage(libc::RUSAGE_SELF, stats.as_mut_ptr()) } != 0 {
        return Err(std::io::Error::last_os_error().to_string());
    }
    let stat = unsafe { stats.assume_init() };
    let seconds = |t: libc::timeval| t.tv_sec as f64 + t.tv_usec as f64 / 1e6;
    let peak = stat.ru_maxrss as f64
        / if cfg!(target_os = "macos") {
            1048576.
        } else {
            1024.
        };
    let ps = std::process::Command::new("ps")
        .args(["-o", "rss=", "-p", &std::process::id().to_string()])
        .output()
        .map_err(|e| e.to_string())?;
    let current = String::from_utf8_lossy(&ps.stdout)
        .trim()
        .parse::<f64>()
        .map_err(|_| "cannot read process memory")?
        / 1024.;
    Ok((
        seconds(stat.ru_utime) + seconds(stat.ru_stime),
        current,
        peak,
    ))
}
#[cfg(windows)]
fn usage() -> Result<(f64, f64, f64), String> {
    use std::ffi::c_void;
    #[repr(C)]
    #[derive(Default)]
    struct Counters {
        size: u32,
        faults: u32,
        peak: usize,
        working: usize,
        other: [usize; 6],
    }
    #[repr(C)]
    #[derive(Default, Clone, Copy)]
    struct FileTime {
        lo: u32,
        hi: u32,
    }
    #[link(name = "kernel32")]
    extern "system" {
        fn GetCurrentProcess() -> *mut c_void;
        fn GetProcessTimes(
            p: *mut c_void,
            created: *mut FileTime,
            ended: *mut FileTime,
            kernel: *mut FileTime,
            user: *mut FileTime,
        ) -> i32;
        fn K32GetProcessMemoryInfo(p: *mut c_void, stats: *mut Counters, size: u32) -> i32;
    }
    let p = unsafe { GetCurrentProcess() };
    let mut m = Counters::default();
    m.size = std::mem::size_of::<Counters>() as u32;
    let [mut a, mut b, mut k, mut u] = [FileTime::default(); 4];
    if unsafe { GetProcessTimes(p, &mut a, &mut b, &mut k, &mut u) } == 0
        || unsafe { K32GetProcessMemoryInfo(p, &mut m, m.size) } == 0
    {
        return Err(std::io::Error::last_os_error().to_string());
    }
    let tick = |t: FileTime| ((u64::from(t.hi) << 32) | u64::from(t.lo)) as f64 / 1e7;
    Ok((
        tick(k) + tick(u),
        m.working as f64 / 1048576.,
        m.peak as f64 / 1048576.,
    ))
}
pub(super) fn cpu(elapsed: Duration) -> Answer {
    Ok(format!(
        "Time point [Time Span : {:.4}s CPU Time : {:.4}s]",
        elapsed.as_secs_f64(),
        usage()?.0
    ))
}
pub(super) fn memory() -> Answer {
    let (_, cur, peak) = usage()?;
    Ok(format!(
        "Memory usage: {cur:.2}MB, Peak Memory usage: {peak:.2}MB"
    ))
}
