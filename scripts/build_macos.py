"""Build a relocatable macOS application using the matching pinned CPython distribution.

On macOS: python3 scripts/build_macos.py --arch arm64 --output /path/to/releases
Set TMPDIR to a volume with at least 220 MB free. --archive accepts a previously downloaded
upstream tarball and verifies the same SHA-256 as a network download.
"""
import argparse
import hashlib
from pathlib import Path
import platform
import plistlib
import shutil
import subprocess
import sys
import tempfile
import urllib.request


ROOT = Path(__file__).resolve().parents[1]
RUNTIMES = {
    "arm64": ("aarch64", "268742d897c489ab565f7d6d00079ddf27cf5960abae4901dfb9abe51a774474"),
    "x86_64": ("x86_64", "da5273ffab2c8ea9dcade58c3f9fbf9df8cc43c7838b7d1e65b0a00b8c2e4e06"),
}
TAG = "20261201"
PYTHON = "3.13.18"


def run(*args):
    subprocess.run(args, check=True)


def build(arch, output, archive):
    target, digest = RUNTIMES[arch]
    source = ROOT / "Waveform Studio.app"
    version = plistlib.loads((source / "Contents/Info.plist").read_bytes())["CFBundleShortVersionString"]
    with tempfile.TemporaryDirectory(prefix="waveform-build-") as tmp:
        work = Path(tmp)
        app = work / source.name
        shutil.copytree(source, app, copy_function=shutil.copyfile,
                        ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".*", "_CodeSignature"))
        if archive is None:
            archive = work / "runtime.tgz"
            filename = f"cpython-{PYTHON}%2B{TAG}-{target}-apple-darwin-install_only_stripped.tar.gz"
            url = f"https://github.com/astral-sh/python-build-standalone/releases/download/{TAG}/{filename}"
            with urllib.request.urlopen(url, timeout=120) as response, archive.open("wb") as out:
                shutil.copyfileobj(response, out)
        if hashlib.sha256(archive.read_bytes()).hexdigest() != digest:
            raise ValueError("Unexpected digest for the CPython distribution")
        resources = app / "Contents/Resources"
        shutil.copyfile(ROOT / "scripts/third_party/macos-runtime-notices.txt",
                        resources / "macos-runtime-notices.txt")
        runtime = resources / "runtime"
        runtime.mkdir()
        run("/usr/bin/tar", "-xzf", archive, "--strip-components", "1", "-C", runtime)
        launcher = app / "Contents/MacOS/launch"
        launcher.unlink()
        run("/usr/bin/xcrun", "clang", "-Os", "-arch", arch, "-mmacosx-version-min=11.0",
            ROOT / "scripts/macos_launcher.c", "-o", launcher)
        run("/usr/bin/codesign", "--force", "--sign", "-", "--timestamp=none", app)
        run("/usr/bin/codesign", "--verify", "--strict", app)
        output.mkdir(parents=True, exist_ok=True)
        asset = output / f"Waveform-Studio-{version}-macOS-{arch}.zip"
        temp_zip = work / asset.name
        run("/usr/bin/ditto", "-c", "-k", "--norsrc", "--noextattr", "--keepParent", app, temp_zip)
        shutil.move(str(temp_zip), asset)
    print(asset)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--arch", choices=RUNTIMES, default=platform.machine())
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--archive", type=Path)
    args = parser.parse_args()
    if sys.platform != "darwin":
        parser.error("Build macOS releases on macOS.")
    build(args.arch, args.output.resolve(), args.archive.resolve() if args.archive else None)
