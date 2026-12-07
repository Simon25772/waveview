"""Package an x64 Rust executable with the existing release's Tcl 8.6 runtime."""
from argparse import ArgumentParser
from hashlib import sha256
from pathlib import Path
from tempfile import NamedTemporaryFile
from zipfile import ZIP_DEFLATED, ZipFile
import os

parser = ArgumentParser()
parser.add_argument("binary", type=Path)
parser.add_argument("runtime", type=Path, help="Waveform-Studio-0.5.0-windows-x64.zip")
parser.add_argument("output", type=Path)
args = parser.parse_args()
expected = "d6528bb3aa1216715694e2b6fbf3d79ee9b22952d4ce4567339f4e1df676c40b"
if sha256(args.runtime.read_bytes()).hexdigest() != expected:
    parser.error("runtime does not match the published v0.5.0 x64 package")
binary = args.binary.read_bytes()
pe = int.from_bytes(binary[0x3c:0x40],"little")
if binary[:2] != b"MZ" or binary[pe:pe+6] != b"PE\0\0\x64\x86":
    parser.error("binary must be an x86-64 Windows executable")
files = {
    "runtime/DLLs/tcl86t.dll":"tcl86t.dll",
    "runtime/DLLs/tk86t.dll":"bin/tk86t.dll",
    "runtime/DLLs/zlib1.dll":"zlib1.dll",
    "runtime/vcruntime140.dll":"vcruntime140.dll",
    "runtime/LICENSE.txt":"licenses/runtime.txt",
}
args.output.parent.mkdir(parents=True,exist_ok=True)
with NamedTemporaryFile(dir=args.output.parent,suffix=".zip",delete=False) as tmp:
    filename=tmp.name
try:
    with ZipFile(args.runtime) as src, ZipFile(filename,"w",ZIP_DEFLATED,compresslevel=9) as dst:
        for name in src.namelist():
            if name.startswith(("runtime/tcl/tcl8.6/","runtime/tcl/tk8.6/")) and not name.endswith("/"):
                files[name]="lib/"+name.removeprefix("runtime/tcl/")
        for source,dest in files.items():
            dst.writestr(dest,src.read(source))
        dst.writestr("waveview-rust.exe",binary)
    with ZipFile(filename) as check:
        required = {"lib/tcl8.6/init.tcl", "lib/tk8.6/pkgIndex.tcl", "bin/tk86t.dll"}
        if check.testzip() is not None or not required.issubset(check.namelist()):
            raise RuntimeError("invalid packaged Tcl runtime")
    os.chmod(filename,0o644)
    os.replace(filename,args.output)
finally:
    Path(filename).unlink(missing_ok=True)
print(args.output.resolve())
