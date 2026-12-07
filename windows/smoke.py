"""Run native acceptance checks against the extracted Windows release."""
import argparse
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import zipfile

REFERENCE = Path(__file__).resolve().parents[1] / "tests/reference"


def main(archive):
    if sys.platform != "win32":
        raise SystemExit("Run this acceptance check on Windows x64.")
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        installed = work / "波形 Studio"
        with zipfile.ZipFile(archive) as bundle:
            bundle.extractall(installed)
        env = os.environ.copy()
        env.pop("TCL_LIBRARY", None)
        env.pop("TK_LIBRARY", None)
        env["WAVEFORM_STUDIO_PREFS"] = str(work / "preferences.json")
        sample = installed / "examples/ramp.raw"
        def command(launcher, *args):
            return subprocess.run([str(installed / launcher), *map(str,args)],cwd=work,env=env,
                                  capture_output=True,text=True,encoding="utf-8",timeout=120,check=True)
        version = command("waveview.cmd", "--version")
        if "Waveform Studio" not in version.stdout:
            raise AssertionError(version.stdout)
        batch = command("waveview.cmd", "-ace_no_gui", REFERENCE / "ramp.tcl", "-ace_cmd_arg", sample)
        expected = (REFERENCE / "ramp.expected").read_text(encoding="utf-8").splitlines()
        if batch.stdout.splitlines() != expected:
            raise AssertionError(batch.stdout)
        script = work / "two panels.tcl"
        script.write_text((REFERENCE / "views.tcl").read_text(encoding="utf-8")+"\nsx_exit\n",encoding="utf-8")
        gui = command("waveview.cmd", "-ace_gui", script, "-ace_cmd_arg", sample)
        if gui.stdout.splitlines() != (REFERENCE / "views_gui.expected").read_text(encoding="utf-8").splitlines():
            raise AssertionError(gui.stdout)
        script.write_text("""set f [sx_open_wdf [sx_get_cmd_arg]]
set view [sx_new_wv]
set panel [sx_new_panel linear 1:1]
sx_append_line $panel [sx_first_wave $f]
sx_update_wv $view
sx_dump_png $view export.png
sx_dump_jpeg $view export.jpg
set out [open finished.txt w]
puts $out [sx_mem]
close $out
sx_exit
""", encoding="utf-8")
        # The double-click launcher returns immediately after launching pythonw.
        command("Waveform Studio.cmd", "-ace_gui", script, "-ace_cmd_arg", sample)
        deadline=time.monotonic()+90
        while not (work/"finished.txt").is_file() and time.monotonic()<deadline:
            time.sleep(0.2)
        if "Memory usage:" not in (work/"finished.txt").read_text():
            raise AssertionError("Missing native process memory result")
        if not (work/"export.png").read_bytes().startswith(b"\x89PNG\r\n\x1a\n"):
            raise AssertionError("Invalid PNG export")
        if not (work/"export.jpg").read_bytes().startswith(b"\xff\xd8\xff"):
            raise AssertionError("Invalid JPEG export")
        print("Windows x64 portable launch, 27 batch and 38 GUI reference lines, memory, PNG and JPEG passed.")


if __name__ == "__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive",type=Path)
    main(parser.parse_args().archive)
