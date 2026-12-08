#!/bin/bash
# Build the Cocoa/OpenGL desktop app and a relocatable Tcl runtime for its ACE mode.
set -euo pipefail
root=$(cd "$(dirname "$0")/.." && pwd)
output=${1:-"$root/dist"}
mkdir -p "$output"
output=$(cd "$output" && pwd)
runtime_archive=${2:-}
arch=${3:-$(uname -m)}
case "$arch" in arm64) rust_target=aarch64-apple-darwin ;; x86_64) rust_target=x86_64-apple-darwin ;; *) exit 2 ;; esac
if [ "$arch" = "$(uname -m)" ]; then
    cargo build --locked --release --manifest-path "$root/native/Cargo.toml"
    binary="${CARGO_TARGET_DIR:-$root/native/target}/release/waveview-rust"
else
    cargo build --locked --release --target "$rust_target" --manifest-path "$root/native/Cargo.toml"
    binary="${CARGO_TARGET_DIR:-$root/native/target}/$rust_target/release/waveview-rust"
    test -f "$runtime_archive"
fi
work=$(mktemp -d "$output/.waveview-mac.XXXXXXXX")
trap 'rm -rf "$work"' EXIT
bundle="$work/Waveform Studio Rust.app"
contents="$bundle/Contents"
mkdir -p "$contents/MacOS" "$contents/lib" "$contents/Resources/licenses"
cp "$binary" "$contents/MacOS/waveview-rust"
if [ -n "$runtime_archive" ]; then
    python3 - "$runtime_archive" "$arch" "$contents" <<'PYRUNTIME'
from pathlib import Path
import hashlib, sys, zipfile
archive, arch, contents=Path(sys.argv[1]),sys.argv[2],Path(sys.argv[3])
digests={"x86_64":"abc5c39be9646c0593bbf3b99c3835b8f21b3ac6be230a0f2e45b5a4f00a3f2e"}
if hashlib.sha256(archive.read_bytes()).hexdigest()!=digests.get(arch):
    raise SystemExit("The runtime must match the v0.5.0 Intel macOS release.")
base="Waveform Studio.app/Contents/Resources/"
with zipfile.ZipFile(archive) as src:
    for name in src.namelist():
        stem=name.removeprefix(base+"runtime/lib/")
        if name.endswith("/") or not (stem in ("libtcl9.0.dylib","libtcl9tk9.0.dylib") or stem.startswith(("tcl9.0/","tcl9/","tk9.0/"))):continue
        dst=contents/"lib"/stem;dst.parent.mkdir(parents=True,exist_ok=True);dst.write_bytes(src.read(name))
    (contents/"Resources/licenses/runtime.txt").write_bytes(src.read(base+"macos-runtime-notices.txt"))
PYRUNTIME
    codesign --force --sign - "$contents/lib/libtcl9.0.dylib"
    codesign --force --sign - "$contents/lib/libtcl9tk9.0.dylib"
else
    tcl=$(brew --prefix tcl-tk)
    tommath=$(brew --prefix libtommath)
    lib=$(find -L "$tcl/lib" -maxdepth 1 -name 'libtcl[89]*.dylib' ! -name '*tk*' | sort | tail -1)
    test -f "$lib"
    tclname=$(basename "$lib")
    version=${tclname#libtcl}
    version=${version%.dylib}
    cp "$lib" "$contents/lib/$tclname"
    cp -R "$tcl/lib/tcl$version" "$contents/lib/"
    major=${version%%.*}
    if [ -d "$tcl/lib/tcl$major" ]; then cp -R "$tcl/lib/tcl$major" "$contents/lib/"; fi
    cp "$tcl/license.terms" "$contents/Resources/licenses/Tcl.txt"
    dep=$(otool -L "$lib" | awk '/libtommath.*dylib/ {print $1;exit}')
    if [ -n "$dep" ]; then
        name=$(basename "$dep")
        cp "$tommath/lib/$name" "$contents/lib/$name"
        cp "$tommath/LICENSE" "$contents/Resources/licenses/LibTomMath.txt"
        chmod u+w "$contents/lib/"*.dylib
        install_name_tool -id "@loader_path/$name" "$contents/lib/$name"
        install_name_tool -change "$dep" "@loader_path/$name" "$contents/lib/$tclname"
        codesign --force --sign - "$contents/lib/$name"
    fi
    chmod u+w "$contents/lib/$tclname"
    install_name_tool -id "@loader_path/$tclname" "$contents/lib/$tclname"
    codesign --force --sign - "$contents/lib/$tclname"
    tkname=$(find -L "$tcl/lib" -maxdepth 1 -name '*tk[89]*.dylib' | sort | tail -1)
    test -f "$tkname"
    cp "$tkname" "$contents/lib/"
    tkname=$(basename "$tkname")
    cp -R "$tcl/lib/tk$version" "$contents/lib/"
    chmod u+w "$contents/lib/$tkname"
    tcl_external=$(otool -L "$contents/lib/$tkname" | awk '/libtcl[89][.0-9]*[.]dylib/ {print $1;exit}')
    if [ -n "$tcl_external" ]; then install_name_tool -change "$tcl_external" "@loader_path/$tclname" "$contents/lib/$tkname"; fi
    if [ -n "$dep" ]; then install_name_tool -change "$dep" "@loader_path/$name" "$contents/lib/$tkname"; fi
    install_name_tool -id "@loader_path/$tkname" "$contents/lib/$tkname"
    codesign --force --sign - "$contents/lib/$tkname"
fi
cat > "$contents/Info.plist" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<plist version="1.0"><dict>
<key>CFBundleExecutable</key><string>waveview-rust</string>
<key>CFBundleIdentifier</key><string>io.github.simon25772.waveview.rust</string>
<key>CFBundleName</key><string>Waveform Studio Rust</string>
<key>CFBundlePackageType</key><string>APPL</string>
<key>CFBundleShortVersionString</key><string>0.6.0</string>
<key>CFBundleVersion</key><string>4</string>
<key>NSHighResolutionCapable</key><true/>
</dict></plist>
PLIST
codesign --force --sign - "$bundle"
codesign --verify --strict "$bundle"
"$contents/MacOS/waveview-rust" -ace_no_gui "$root/tests/reference/ramp.tcl" -ace_cmd_arg "$root/tests/reference/ramp.raw" > "$work/ramp.txt"
diff -u "$root/tests/reference/ramp.expected" "$work/ramp.txt"
# A packaged ACE window must load both libraries from the application itself.
cat > "$work/window.tcl" <<'TCL'
update
set lib [file normalize $env(WVS_TEST_BUNDLE_LIB)]
if {![winfo ismapped .] || [tk windowingsystem] ne "aqua"} {error "packaged Aqua window did not open"}
if {[file dirname [file normalize [info library]]] ne $lib} {error "unexpected Tcl script library: [info library]"}
if {[file dirname [file normalize $tk_library]] ne $lib} {error "unexpected Tk script library: $tk_library"}
set bundled 0
foreach item [info loaded] {
    lassign $item path name
    if {[string equal -nocase $name Tk] && [file dirname [file normalize $path]] eq $lib} {set bundled 1}
}
if {!$bundled} {error "unexpected Tk shared library: [info loaded]"}
sx_exit
TCL
env -u WAVEVIEW_TCL_LIBRARY -u TCL_LIBRARY -u TK_LIBRARY WVS_TEST_BUNDLE_LIB="$contents/lib" "$contents/MacOS/waveview-rust" -ace_gui "$work/window.tcl"
release=$("$contents/MacOS/waveview-rust" --version)
archive="Waveform-Studio-Rust-${release##* }-macOS-$arch.zip"
ditto -c -k --keepParent --norsrc "$bundle" "$work/$archive"
mv -f "$work/$archive" "$output/$archive"
if [ "$arch" != "$(uname -m)" ]; then echo "$output/$archive";exit 0;fi
# Only replace previous builds of this specific product.
if [ -d "$output/Waveform Studio Rust.app" ]; then
    test "$(/usr/libexec/PlistBuddy -c 'Print CFBundleIdentifier' "$output/Waveform Studio Rust.app/Contents/Info.plist")" = io.github.simon25772.waveview.rust
    mv "$output/Waveform Studio Rust.app" "$work/previous.app"
fi
mv "$bundle" "$output/"
echo "$output/$archive"
