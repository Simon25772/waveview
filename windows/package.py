"""Build the Windows x64 portable ZIP using pinned, hash-verified binary distributions."""
import argparse
import hashlib
import os
from pathlib import Path, PurePosixPath
import shutil
import tarfile
import tempfile
import urllib.request
from zipfile import ZipFile, ZIP_DEFLATED

ROOT = Path(__file__).resolve().parent.parent
APP = ROOT / "Waveform Studio.app/Contents/Resources"
RUNTIME = (
    "https://github.com/astral-sh/python-build-standalone/releases/download/20261201/"
    "cpython-3.12.16%2B20261201-x86_64-pc-windows-msvc-install_only_stripped.tar.gz",
    "952f83b16f7e8023bac5e1c48dba9e4c1b9a14d63341eb5433c05869093acb97",
)
WHEELS = [
    ("https://files.pythonhosted.org/packages/fe/53/aa8f92ce6eb2f97095d8b6359a1613c5a5ee0aa9b1a33434df9294362979/"
     "resvg_py-0.5.0-cp310-abi3-win_amd64.whl",
     "1f6b8956c4143dbfe107bcd35799d0dfd778a40a8cd537893c0bf489898a6c3c"),
    ("https://files.pythonhosted.org/packages/ff/cd/73a79ecdc822076002eb24b5e1e4a530b0bb5310fcb6d239abbec877110b/"
     "pillow-13.0.0-cp312-cp312-win_amd64.whl",
     "ff3fe9eb621fbb9db4c4be33ab946f6bac5f98ab50ca8d3260503653656c961b"),
]


def verified_download(cache, url, digest):
    path = cache / url.rsplit("/", 1)[1]
    if not path.exists():
        with tempfile.NamedTemporaryFile(dir=cache, delete=False) as out:
            temporary = Path(out.name)
        try:
            with urllib.request.urlopen(url, timeout=180) as stream, temporary.open("wb") as out:
                shutil.copyfileobj(stream, out)
            if hashlib.sha256(temporary.read_bytes()).hexdigest() != digest:
                raise ValueError(f"Download verification failed for {path.name}")
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)
    elif hashlib.sha256(path.read_bytes()).hexdigest() != digest:
        raise ValueError(f"Cached file failed verification: {path}")
    return path


def archive_path(raw):
    path = PurePosixPath(raw)
    if path.is_absolute() or ".." in path.parts or "\\" in raw or ":" in raw:
        raise ValueError(f"Invalid archive member {raw}")
    return path


def build(target, cache):
    cache.mkdir(exist_ok=True, parents=True)
    runtime = verified_download(cache, *RUNTIME)
    wheels = [verified_download(cache, *spec) for spec in WHEELS]
    with ZipFile(target, "w", ZIP_DEFLATED, compresslevel=6) as out:
        with tarfile.open(runtime, "r|gz") as source:
            for member in source:
                if member.isdir():
                    continue
                name = archive_path(member.name).relative_to("python")
                if not member.isfile():
                    raise ValueError(f"Unexpected runtime member {member.name}")
                if name.parts[:2] == ("Lib", "test"):
                    continue
                with source.extractfile(member) as data, out.open(f"runtime/{name.as_posix()}", "w") as dest:
                    shutil.copyfileobj(data, dest)
        for wheel in wheels:
            with ZipFile(wheel) as source:
                for file in source.infolist():
                    if not file.is_dir():
                        name = archive_path(file.filename)
                        with source.open(file) as data, out.open(f"runtime/Lib/site-packages/{name.as_posix()}", "w") as dest:
                            shutil.copyfileobj(data, dest)
        for file in sorted(APP.rglob("*")):
            rel = file.relative_to(APP)
            if file.is_file() and not any(n.startswith(".") or n == "__pycache__" for n in rel.parts):
                out.write(file, f"app/{rel.as_posix()}")
        for name in ("ramp.raw", "bus.vcd", "eye.raw", "steprc.tr0", "noise.s2p"):
            out.write(ROOT / "tests/reference" / name, f"examples/{name}")
        for name in ("Waveform Studio.cmd", "waveview.cmd"):
            content=(ROOT / "windows" / name).read_text().replace("\n","\r\n")
            out.writestr(name, content)
        out.write(ROOT / "windows/README.md", "README.md")
        names = set(out.namelist())
        for name in ("runtime/python.exe", "runtime/pythonw.exe", "runtime/DLLs/_tkinter.pyd",
                     "app/waveview.py", "app/vendor/psf_parser-0.2.1-py3-none-any.whl"):
            if name not in names:
                raise ValueError(f"Missing release component {name}")
        for suffix in ("/init.tcl", "/tk.tcl", "/tk86t.dll", "/tcl86t.dll"):
            if not any(n.lower().endswith(suffix) for n in names):
                raise ValueError(f"Missing Tcl/Tk component {suffix}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--cache-dir", type=Path)
    args = parser.parse_args()
    args.output.parent.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(dir=args.output.parent) as temp:
        tmp = Path(temp)
        archive = tmp / "release.zip"
        build(archive, args.cache_dir or tmp / "cache")
        os.replace(archive, args.output)
    print(args.output)
