# Waveform Studio for Linux x86-64

Extract the archive on a Linux x86-64 system with glibc, then run `./waveview` in the extracted directory. The package includes CPython 3.12.16 and Tcl/Tk 9.0. The main window opens with a built-in mixed-signal example. To open the bundled analog reference or run a headless measurement, use:

```sh
./waveview examples/ramp.raw
./waveview -ace_no_gui examples/ramp.tcl -ace_cmd_arg "$PWD/examples/ramp.raw"
```

For remote GUI use, start an X server on your client and connect with `ssh -Y your-server`. Run the same commands inside the SSH session. Install Chinese fonts such as Noto Sans CJK on the server to display all menu labels.

To put the command on your PATH, move the extracted directory to a location you intend to keep, then create a symlink to its `waveview` launcher in a directory on your PATH.

PNG, JPEG, BMP and multi-plot PDF export use your distribution's GdkPixbuf, Python GI bindings and SVG loader. On Debian or Ubuntu these are provided by `python3-gi`, `gir1.2-gdkpixbuf-2.0` and `librsvg2-common`. SVG and PostScript export work directly. Perl scripts use the system Perl interpreter and the bundled JSON::PP module. Vendor-backed simulation formats require access to their corresponding conversion tools.

The `licenses` directory contains notices from the bundled runtime and Perl module. The PSF parser license is in `app/vendor`.
