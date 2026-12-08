"""Exercise the extracted Rust release on a Windows desktop. No installed Tcl is required."""
import argparse
import ctypes
from ctypes import wintypes
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import tomllib
import zipfile

ROOT = Path(__file__).resolve().parents[1]

BATCH = r"""
# Windows may report the same path using 8.3 aliases or extended-length prefixes.
# Record the actual locations in UTF-8 for comparison by native file identity.
set locations [open runtime-locations.txt w]
fconfigure $locations -translation lf -encoding utf-8
puts $locations [info library]
close $locations
set file [sx_open_sim_file_read [sx_get_cmd_arg]]
set wave [sx_first_wave $file]
if {[sx_get_name $wave] ne "v(o)" || abs([sx_equation {dcgain(v(o),1)}] - 2.0) > 1e-9} {
    error "unexpected transfer curve or DC gain"
}
"""

WINDOW = r"""
set locations [open runtime-locations.txt a]
fconfigure $locations -translation lf -encoding utf-8
puts $locations $tk_library
set tkdll {}
foreach module [info loaded] {
    if {[string equal -nocase [lindex $module 1] Tk]} {set tkdll [file normalize [lindex $module 0]]}
}
if {$tkdll eq ""} {error "no Tk DLL appears in the interpreter's loaded modules"}
puts $locations $tkdll
close $locations
set window [sx_new_wv]
set panel [sx_append_panel $window linear]
sx_append_line $panel $wave
sx_update_wv $window
update
set canvas .body.plot.$panel
if {![winfo ismapped .] || ![winfo ismapped $canvas] || ![llength [$canvas find withtag trace]]} {
    error "the mapped Tk panel has no waveform geometry"
}
"""


def clean_env():
    env = os.environ.copy()
    for key in ("TCL_LIBRARY", "TK_LIBRARY", "TCLLIBPATH", "WAVEVIEW_TCL_LIBRARY", "WAVEVIEW_SPXRC"):
        env.pop(key, None)
    windows = Path(env["SYSTEMROOT"])
    env["PATH"] = os.pathsep.join(map(str, (windows / "System32", windows)))
    return env


def check_ace(binary, work, sample, env, gui):
    mode = "-ace_gui" if gui else "-ace_no_gui"
    marker = f"passed {mode}"
    script = work / "verify.tcl"
    script.write_text(BATCH + (WINDOW if gui else "") + f'\nputs "{marker}"\nsx_exit\n', encoding="utf-8")
    completed = subprocess.run(
        [binary, mode, script, "-ace_cmd_arg", sample], cwd=work, env=env,
        capture_output=True, encoding="utf-8", errors="replace", timeout=90,
    )
    if completed.returncode or marker not in completed.stdout.splitlines():
        raise RuntimeError(f"{mode} failed ({completed.returncode})\n{completed.stdout}\n{completed.stderr}")
    actual = (work / "runtime-locations.txt").read_text(encoding="utf-8").splitlines()
    expected = [binary.parent / "lib/tcl8.6"]
    if gui:
        expected.extend([binary.parent / "lib/tk8.6", binary.parent / "bin/tk86t.dll"])
    if len(actual) != len(expected):
        raise RuntimeError(f"{mode} reported unexpected runtime locations: {actual}")
    for reported, bundled in zip(actual, expected):
        if not Path(reported).samefile(bundled):
            raise RuntimeError(f"{mode} used {reported}, expected packaged {bundled}")
    print(marker, flush=True)


def find_window(pid):
    user = ctypes.WinDLL("user32", use_last_error=True)
    callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    user.EnumWindows.argtypes = [callback_type, wintypes.LPARAM]
    user.EnumWindows.restype = wintypes.BOOL
    user.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user.IsWindowVisible.argtypes = [wintypes.HWND]
    user.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    found = []

    @callback_type
    def visit(hwnd, unused):
        owner = wintypes.DWORD()
        user.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value == pid and user.IsWindowVisible(hwnd):
            caption = ctypes.create_unicode_buffer(512)
            bounds = wintypes.RECT()
            user.GetWindowTextW(hwnd, caption, len(caption))
            if (caption.value == "Waveform Studio · Rust" and user.GetClientRect(hwnd, ctypes.byref(bounds))
                    and bounds.right >= 400 and bounds.bottom >= 250):
                found.append(hwnd)
        return True

    if not user.EnumWindows(visit, 0):
        raise ctypes.WinError(ctypes.get_last_error())
    return found[0] if found else None


def check_native(binary, work, sample, env):
    user = ctypes.WinDLL("user32", use_last_error=True)
    user.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    user.SendMessageTimeoutW.argtypes = [
        wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM,
        wintypes.UINT, wintypes.UINT, ctypes.POINTER(ctypes.c_size_t),
    ]
    log = work / "native.log"
    with log.open("wb") as stream:
        child = subprocess.Popen([binary, sample], cwd=work, env=env, stdout=stream, stderr=stream)
        try:
            deadline = time.monotonic() + 60
            while time.monotonic() < deadline and child.poll() is None:
                hwnd = find_window(child.pid)
                if hwnd:
                    # WM_NULL with SMTO_ABORTIFHUNG confirms the UI thread pumps messages.
                    response = ctypes.c_size_t()
                    if user.SendMessageTimeoutW(hwnd, 0, 0, 0, 2, 3000, ctypes.byref(response)):
                        if not user.PostMessageW(hwnd, 0x0010, 0, 0):  # WM_CLOSE
                            raise ctypes.WinError(ctypes.get_last_error())
                        if child.wait(timeout=20) != 0:
                            raise RuntimeError(f"native window exited with {child.returncode}")
                        print("passed native window creation, message loop and clean close", flush=True)
                        return
                time.sleep(0.2)
            raise RuntimeError(f"no responsive native window was observed (exit={child.poll()})")
        finally:
            if child.poll() is None:
                child.kill()
                child.wait()
            stream.flush()
            print(log.read_text(encoding="utf-8", errors="replace"), end="")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--mesa-opengl", type=Path, help="runner-only x64 software OpenGL driver")
    args = parser.parse_args()
    if sys.platform != "win32" or ctypes.sizeof(ctypes.c_void_p) != 8:
        parser.error("an x64 Windows runner is required")
    with tempfile.TemporaryDirectory(prefix="waveform-package-") as stage:
        work = Path(stage)
        install = work / "波形 Studio"
        with zipfile.ZipFile(args.archive) as package:
            package.extractall(install)
        binary = install / "waveview-rust.exe"
        sample = work / "示例 transfer.raw"
        shutil.copyfile(ROOT / "tests/reference/transfer.raw", sample)
        env = clean_env()
        with (ROOT / "native/Cargo.toml").open("rb") as manifest:
            expected_version = tomllib.load(manifest)["package"]["version"]
        reported = subprocess.check_output([binary, "--version"], cwd=work, env=env, text=True, timeout=15).strip()
        if reported != f"Waveform Studio Rust {expected_version}":
            raise RuntimeError(f"wrong packaged build: {reported}")
        for gui in (False, True):
            check_ace(binary, work, sample, env, gui)
        if args.mesa_opengl:
            # The runner may only expose GDI OpenGL 1.1. Supply a test driver
            # after validating packaged Tcl/Tk; the uploaded zip stays untouched.
            driver = install / "opengl32.dll"
            shutil.copyfile(args.mesa_opengl, driver)
            env["GLUTIN_WGL_OPENGL_DLL"] = str(driver)
        check_native(binary, work, sample, env)
    with args.archive.open("rb") as archive:
        print(f"verified {args.archive.name} sha256={hashlib.file_digest(archive, 'sha256').hexdigest()}")


if __name__ == "__main__":
    main()
