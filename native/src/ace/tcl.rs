//! Minimal bindings to stable Tcl string-command APIs shared by Tcl 8.6 and Tcl 9.
use super::State;
use libloading::Library;
use std::{
    env,
    ffi::{c_char, c_int, c_void, CStr, CString},
    path::{Path, PathBuf},
    ptr,
    sync::OnceLock,
};

type Interp = *mut c_void;
type Callback = unsafe extern "C" fn(*mut c_void, Interp, c_int, *const *const c_char) -> c_int;
struct Api {
    _library: Library,
    script_library: Option<CString>,
    setvar: unsafe extern "C" fn(
        Interp,
        *const c_char,
        *const c_char,
        *const c_char,
        c_int,
    ) -> *const c_char,
    get_channel: unsafe extern "C" fn(c_int) -> *mut c_void,
    set_channel: unsafe extern "C" fn(*mut c_void, c_int),
    register_channel: unsafe extern "C" fn(Interp, *mut c_void),
    create: unsafe extern "C" fn() -> Interp,
    delete: unsafe extern "C" fn(Interp),
    init: unsafe extern "C" fn(Interp) -> c_int,
    command: unsafe extern "C" fn(
        Interp,
        *const c_char,
        Callback,
        *mut c_void,
        Option<unsafe extern "C" fn(*mut c_void)>,
    ) -> *mut c_void,
    eval: unsafe extern "C" fn(Interp, *const c_char, c_int) -> c_int,
    file: unsafe extern "C" fn(Interp, *const c_char) -> c_int,
    variable: unsafe extern "C" fn(Interp, *const c_char, *const c_char, c_int) -> *const c_char,
    append: unsafe extern "C" fn(Interp, ...),
    reset: unsafe extern "C" fn(Interp),
    matches: unsafe extern "C" fn(*const c_char, *const c_char, c_int) -> c_int,
}
fn candidates() -> Vec<PathBuf> {
    if let Some(path) = env::var_os("WAVEVIEW_TCL_LIBRARY") {
        return vec![path.into()];
    }
    #[cfg(target_os = "windows")]
    let names = &["tcl91.dll", "tcl90.dll", "tcl86t.dll", "tcl86.dll"][..];
    #[cfg(target_os = "macos")]
    let names = &["libtcl9.1.dylib", "libtcl9.0.dylib", "libtcl8.6.dylib"][..];
    #[cfg(all(unix, not(target_os = "macos")))]
    let names = &["libtcl9.1.so", "libtcl9.0.so", "libtcl8.6.so"][..];
    let mut dirs = Vec::new();
    if let Ok(exe) = env::current_exe() {
        if let Some(dir) = exe.parent() {
            dirs.extend(
                [
                    ".",
                    "lib",
                    "../lib",
                    "DLLs",
                    "runtime",
                    "runtime/DLLs",
                    "runtime/lib",
                    "../Resources/runtime/lib",
                ]
                .map(|suffix| dir.join(suffix)),
            );
        }
    }
    #[cfg(target_os = "macos")]
    dirs.extend(
        [
            "/opt/homebrew/opt/tcl-tk/lib",
            "/usr/local/opt/tcl-tk/lib",
            "/opt/local/lib",
        ]
        .map(PathBuf::from),
    );
    let mut paths = Vec::new();
    for dir in dirs {
        for name in names {
            let p = dir.join(name);
            if p.is_file() {
                paths.push(p);
            }
        }
    }
    #[cfg(target_os = "windows")]
    for dir in
        env::split_paths(&env::var_os("PATH").unwrap_or_default()).filter(|dir| dir.is_absolute())
    {
        for name in names {
            let p = dir.join(name);
            if p.is_file() {
                paths.push(p);
            }
        }
    }
    #[cfg(unix)]
    paths.extend(names.iter().map(PathBuf::from));
    paths
}
// Symbol types follow the Tcl public C headers. Api owns the library for the lifetime of its functions.
unsafe fn bind(lib: Library, library_path: &Path) -> Result<Api, String> {
    macro_rules! symbol {
        ($s:literal) => {
            *lib.get(concat!($s, "\0").as_bytes())
                .map_err(|e| e.to_string())?
        };
    }
    let version: unsafe extern "C" fn(*mut c_int, *mut c_int, *mut c_int, *mut c_int) =
        symbol!("Tcl_GetVersion");
    let (mut major, mut minor, mut patch, mut kind) = (0, 0, 0, 0);
    version(&mut major, &mut minor, &mut patch, &mut kind);
    if major != 9 && !(major == 8 && minor >= 6) {
        return Err(format!("unsupported Tcl {major}.{minor}"));
    }
    let exe = CString::new(
        env::current_exe()
            .map_err(|e| e.to_string())?
            .to_string_lossy()
            .as_bytes(),
    )
    .map_err(|e| e.to_string())?;
    if major >= 9 {
        let find: unsafe extern "C" fn(*const c_char) -> *const c_char =
            symbol!("Tcl_FindExecutable");
        find(exe.as_ptr());
    } else {
        let find: unsafe extern "C" fn(*const c_char) = symbol!("Tcl_FindExecutable");
        find(exe.as_ptr());
    }
    let versioned = format!("tcl{major}.{minor}");
    let script_library = library_path
        .parent()
        .filter(|p| !p.as_os_str().is_empty())
        .and_then(|parent| {
            [
                ".",
                "lib",
                "tcl",
                "../lib",
                "../tcl",
                "../runtime/tcl",
                "../Resources",
            ]
            .iter()
            .map(|p| parent.join(p).join(&versioned))
            .find(|p| p.join("init.tcl").is_file())
            .and_then(|p| p.canonicalize().ok())
        })
        .map(|p| CString::new(p.to_string_lossy().as_bytes()).map_err(|e| e.to_string()))
        .transpose()?;
    Ok(Api {
        script_library,
        setvar: symbol!("Tcl_SetVar2"),
        create: symbol!("Tcl_CreateInterp"),
        get_channel: symbol!("Tcl_GetStdChannel"),
        set_channel: symbol!("Tcl_SetStdChannel"),
        register_channel: symbol!("Tcl_RegisterChannel"),
        delete: symbol!("Tcl_DeleteInterp"),
        init: symbol!("Tcl_Init"),
        command: symbol!("Tcl_CreateCommand"),
        eval: symbol!("Tcl_RecordAndEval"),
        file: symbol!("Tcl_EvalFile"),
        variable: symbol!("Tcl_GetVar2"),
        append: symbol!("Tcl_AppendResult"),
        reset: symbol!("Tcl_ResetResult"),
        matches: symbol!("Tcl_StringCaseMatch"),
        _library: lib,
    })
}
static API: OnceLock<Result<Api, String>> = OnceLock::new();
fn api() -> Result<&'static Api, String> {
    API.get_or_init(|| {
        let mut last = String::new();
        for path in candidates() {
            match unsafe {
                Library::new(&path)
                    .map_err(|e| e.to_string())
                    .and_then(|l| bind(l, &path))
            } {
                Ok(api) => return Ok(api),
                Err(e) => last = e,
            }
        }
        Err(format!(
            "ACE requires Tcl 8.6 or 9. Set WAVEVIEW_TCL_LIBRARY to its shared library. {last}"
        ))
    })
    .as_ref()
    .map_err(Clone::clone)
}
pub(super) fn glob(pattern: &str, s: &str) -> bool {
    let (Ok(s), Ok(p), Ok(api)) = (CString::new(s), CString::new(pattern), api()) else {
        return false;
    };
    unsafe { (api.matches)(s.as_ptr(), p.as_ptr(), 0) != 0 }
}
// Tcl supplies a valid argc/argv and dispatches synchronously on the owning thread. The State
// outlives the interpreter and no operation re-enters Tcl with a live mutable reference to it.
unsafe extern "C" fn invoke(
    data: *mut c_void,
    interp: Interp,
    n: c_int,
    args: *const *const c_char,
) -> c_int {
    let api = match API.get() {
        Some(Ok(a)) => a,
        _ => return 1,
    };
    let result = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| {
        let mut words = Vec::with_capacity(n as usize);
        for raw in std::slice::from_raw_parts(args, n as usize) {
            words.push(
                CStr::from_ptr(*raw)
                    .to_str()
                    .map_err(|_| "invalid UTF-8 command argument")?,
            );
        }
        (&mut *data.cast::<State>()).dispatch(&words)
    }))
    .unwrap_or_else(|_| Err("waveform command failed internally".into()));
    let (status, msg) = match result {
        Ok(s) => (0, s),
        Err(e) => (1, e),
    };
    let value = CString::new(msg)
        .unwrap_or_else(|_| CString::new("invalid null character in result").unwrap());
    (api.reset)(interp);
    (api.append)(interp, value.as_ptr(), ptr::null::<c_char>());
    status
}
struct Interpreter<'a>(Interp, &'a Api);
impl Drop for Interpreter<'_> {
    fn drop(&mut self) {
        unsafe { (self.1.delete)(self.0) }
    }
}
unsafe fn variable(api: &Api, i: Interp, name: &str) -> String {
    let name = CString::new(name).unwrap();
    let p = (api.variable)(i, name.as_ptr(), ptr::null(), 1); // TCL_GLOBAL_ONLY
    if p.is_null() {
        String::new()
    } else {
        CStr::from_ptr(p).to_string_lossy().into_owned()
    }
}
pub(super) fn run(script: &Path, arg: &str, gui: bool) -> Result<i32, String> {
    let api = api()?;
    let mut state = State::new(arg);
    if let Some(path) = std::env::var_os("WAVEVIEW_SPXRC") {
        state
            .preferences
            .load_startup(std::path::Path::new(&path))?;
    }
    if gui {
        state.graph = Some(super::graph::Graph::new());
    }
    let script = CString::new(script.to_str().ok_or("Tcl script path requires Unicode")?)
        .map_err(|e| e.to_string())?;
    unsafe {
        let handle = Interpreter((api.create)(), api);
        let i = handle.0;
        if i.is_null() {
            std::mem::forget(handle);
            return Err("could not allocate Tcl interpreter".into());
        }
        if env::var_os("TCL_LIBRARY").is_none() {
            if let Some(dir) = &api.script_library {
                (api.setvar)(i, c"tcl_library".as_ptr(), ptr::null(), dir.as_ptr(), 1);
            }
        }
        if (api.init)(i) != 0 {
            return Err(variable(api, i, "errorInfo"));
        }
        for &cmd in super::COMMANDS
            .iter()
            .chain(super::design::COMMANDS)
            .chain(super::files::COMMANDS)
            .chain(super::preferences::COMMANDS)
            .chain(if gui { super::graph::COMMANDS } else { &[] })
        {
            let name = CString::new(cmd).unwrap();
            (api.command)(
                i,
                name.as_ptr(),
                invoke,
                (&mut state as *mut State).cast(),
                None,
            );
        }
        let setup = CString::new(concat!(
            include_str!("startup.tcl"),
            "\n",
            include_str!("graph/desktop_common.tcl")
        ))
        .unwrap();
        if (api.eval)(i, setup.as_ptr(), 0) != 0 {
            return Err(variable(api, i, "errorInfo"));
        }
        if gui {
            // Aqua Tk installs console channels when the binary is started with redirected I/O.
            // Retain the original Tcl channels in this interpreter so ACE prints to its caller.
            let channels = [2, 4, 8].map(|kind| {
                let ch = (api.get_channel)(kind);
                if !ch.is_null() {
                    (api.register_channel)(i, ch);
                }
                (kind, ch)
            });
            let ui = CString::new(concat!(
                include_str!("graph/ui.tcl"),
                "\n",
                include_str!("graph/keyboard.tcl"),
                "\n",
                include_str!("graph/console.tcl"),
                "\n",
                include_str!("graph/desktop.tcl"),
                "\n",
                include_str!("design/ui.tcl"),
                "\n",
                include_str!("measure_cmds/adc_gui.tcl")
            ))
            .unwrap();
            let status = (api.eval)(i, ui.as_ptr(), 0);
            for (kind, ch) in channels {
                if !ch.is_null() {
                    (api.set_channel)(ch, kind);
                }
            }
            if status != 0 {
                return Err(variable(api, i, "errorInfo"));
            }
        }
        if (api.file)(i, script.as_ptr()) != 0 {
            let code = variable(api, i, "errorCode");
            if let Some(status) = code.strip_prefix("WAVEFORM EXIT ") {
                return status
                    .parse()
                    .map_err(|_| format!("invalid exit status {status}"));
            }
            return Err(variable(api, i, "errorInfo"));
        }
        if gui {
            let wait = c"if {![catch {winfo exists .} mapped] && $mapped} {::waveformstudio::refresh; tkwait window .}";
            if (api.eval)(i, wait.as_ptr(), 0) != 0 {
                return Err(variable(api, i, "errorInfo"));
            }
            let code = variable(api, i, "::waveformstudio::exitStatus");
            if !code.is_empty() {
                return code
                    .parse()
                    .map_err(|_| format!("invalid exit status {code}"));
            }
        }
    }
    Ok(0)
}
