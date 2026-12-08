#!/bin/sh
# Package the native binary for Linux and use the target machine's X11 and Tcl/Tk.
set -eu
binary=${1:?usage: package_native_linux.sh BINARY OUTPUT_DIRECTORY}
output=${2:?missing output directory}
root=$(cd "$(dirname "$0")/.." && pwd)
mkdir -p "$output"
work=$(mktemp -d "$output/.waveview-linux.XXXXXXXX")
trap 'rm -rf "$work"' EXIT
release=$("$binary" --version)
name="Waveform-Studio-Rust-${release##* }-linux-$(uname -m)"
mkdir -p "$work/$name/bin"
install -m755 "$binary" "$work/$name/bin/waveview-rust"
install -m755 "$root/native/linux/waveview-rust" "$work/$name/waveview-rust"
"$work/$name/waveview-rust" --version
tar -C "$work" -czf "$work/$name.tar.gz" "$name"
mv "$work/$name.tar.gz" "$output/$name.tar.gz"
