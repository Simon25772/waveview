#!/usr/bin/env bash
# Build the relocatable Linux x86-64 release on Linux with GNU tar, curl and gzip.
set -euo pipefail
version=${1:?Usage: build_linux.sh VERSION OUTPUT_DIRECTORY}
out=${2:?Usage: build_linux.sh VERSION OUTPUT_DIRECTORY}
if [[ ! "$version" =~ ^[0-9]+\.[0-9]+\.[0-9]+([.-][0-9A-Za-z.-]+)?$ ]]; then
    printf 'Invalid release version: %s\n' "$version" >&2
    exit 2
fi
root=$(cd "$(dirname "$0")/.." && pwd)
mkdir -p "$out"
out=$(cd "$out" && pwd)
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
name="WaveformStudio-$version-linux-x86_64"
pkg="$work/$name"
cache=${WVS_BUILD_CACHE:-$work/downloads}
mkdir -p "$cache" "$pkg/app/vendor" "$pkg/examples" "$pkg/licenses/runtime" "$pkg/licenses/json-pp" "$pkg/perl5"

fetch() {
    local filename=$1 url=$2 expected=$3
    if ! (cd "$cache" && printf '%s  %s\n' "$expected" "$filename" | sha256sum --check --status) 2>/dev/null; then
        curl --fail --location --retry 3 --output "$work/$filename.download" "$url"
        printf '%s  %s\n' "$expected" "$work/$filename.download" | sha256sum --check --status
        mv -- "$work/$filename.download" "$cache/$filename"
    fi
}

tag=20261201
upstream=https://github.com/astral-sh/python-build-standalone
fetch python.tar.gz "$upstream/releases/download/$tag/cpython-3.12.16%2B$tag-x86_64-unknown-linux-gnu-install_only_stripped.tar.gz" \
    9c494efad4224aa6f6ed2e0083ff26abd2a743c6698451fd99758974b453a617
fetch source.tar.gz "https://codeload.github.com/astral-sh/python-build-standalone/tar.gz/refs/tags/$tag" \
    6be6717856317e89d755eef0dfdf8ad9c0b48e61517906def3ad18134a8f440d
fetch json-pp.tar.gz https://cpan.metacpan.org/authors/id/I/IS/ISHIGAKI/JSON-PP-4.18.tar.gz \
    9c7bcb238183c4240db5548b1910ce8428e0464d05e413df5893998e67bf602c
tar -xzf "$cache/python.tar.gz" -C "$pkg"
tar -xzf "$cache/source.tar.gz" -C "$work"
cp "$work"/python-build-standalone-"$tag"/{LICENSE,LICENSE.*.txt,python-licenses.rst} "$pkg/licenses/runtime/"
tar -xzf "$cache/json-pp.tar.gz" -C "$work"
cp -R "$work/JSON-PP-4.18/lib" "$pkg/perl5/"
cp "$work/JSON-PP-4.18/README" "$pkg/licenses/json-pp/"

resources="$root/Waveform Studio.app/Contents/Resources"
cp "$resources"/*.py "$resources"/*.pm "$resources"/*.il "$resources"/aging_divider.tr0 "$pkg/app/"
cp "$resources"/vendor/*.whl "$resources"/vendor/*LICENSE* "$pkg/app/vendor/"
cp "$root"/tests/reference/{ramp.raw,ramp.tcl,bus.vcd,eye.raw,noise.s2p} "$pkg/examples/"
install -m 755 "$root/linux/waveform-studio" "$pkg/waveview"
cp "$root/linux/README.md" "$pkg/README.md"
archive="$name.tar.gz"
(cd "$work" && find "$name" -print0 | LC_ALL=C sort -z |
    tar --mtime="@${SOURCE_DATE_EPOCH:-1796083200}" --owner=0 --group=0 --numeric-owner --no-recursion -cf - --null -T -) |
    gzip -n > "$work/$archive"
mv -- "$work/$archive" "$out/$archive"
sha256sum "$out/$archive"
