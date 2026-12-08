"""Compare completed redraws of the same four RAW traces on a single X server."""
import argparse
import json
import os
from pathlib import Path
from statistics import median
import subprocess
import sys
import time
import tkinter

parser = argparse.ArgumentParser()
parser.add_argument("raw", type=Path)
parser.add_argument("binary", type=Path)
parser.add_argument("legacy_resources", type=Path)
parser.add_argument("--frames", type=int, default=12)
args = parser.parse_args()
sys.path.insert(0, str(args.legacy_resources.resolve()))
from spice_import import read_raw
from waveview import Viewer

# Compare coordinates in the canvas itself after each timed frame. A Tk callback
# can finish successfully even when a previous painting command raised an error.
verify_traces = """
proc verifyTraces {canvas colors} {
    set shapes {}
    foreach item [$canvas find all] {
        if {[$canvas type $item] ne "line"} continue
        set color [$canvas itemcget $item -fill]
        if {$color in $colors} {dict lappend shapes $color [$canvas coords $item]}
    }
    foreach color $colors {
        if {![dict exists $shapes $color]} {error "Missing trace $color"}
        if {[info exists ::previousShapes] &&
            [dict get $shapes $color] eq [dict get $::previousShapes $color]} {
            error "Trace $color did not redraw"
        }
    }
    set ::previousShapes $shapes
    return
}
"""

root = tkinter.Tk()
root.geometry("1080x700")
old = Viewer(root)
root.update()
data = read_raw(args.raw)[0][1]
old.load(data, "benchmark")
root.update()
legacy_domain = old.left, old.right
target_width = 760
root.geometry(f"{root.winfo_width()+target_width-int(old.width)}x700")
root.update()
root.tk.eval(verify_traces)
root.tk.call("verifyTraces", old.canvas, old.COLORS[:4])
old_frames = []
for i in range(1, args.frames+1):
    shift = (legacy_domain[1]-legacy_domain[0])*i/(args.frames*12)
    old.left, old.right = legacy_domain[0]+shift, legacy_domain[1]-shift
    start = time.perf_counter()
    old.draw()
    root.update_idletasks()
    root.winfo_pointerx()
    old_frames.append(1000*(time.perf_counter()-start))
    root.tk.call("verifyTraces", old.canvas, old.COLORS[:4])
assert len(old.selected_indices()) == 4
print(json.dumps(dict(engine="0.5.0", traces=4, width=int(old.width), frames=len(old_frames),
                      median_ms=median(old_frames),mean_ms=sum(old_frames)/len(old_frames))), flush=True)
root.withdraw()
name = f"WaveformBenchmark{os.getpid()}"
env = dict(os.environ, WAVEVIEW_TK_APPNAME=name)
with subprocess.Popen([str(args.binary.resolve()), "--x11", str(args.raw.resolve())], env=env) as proc:
    try:
        deadline = time.monotonic()+60
        while time.monotonic()<deadline:
            try:
                if int(root.tk.call("send",name,"set ::frameCount"))>0:
                    break
            except tkinter.TclError:
                pass
            if proc.poll() is not None:
                raise RuntimeError("viewer exited")
            time.sleep(.05)
        else:
            raise TimeoutError("Rust X11 viewer did not draw")
        def remote(command):
            return root.tk.call("send",name,command)
        remote(f'wm geometry . "[expr {{[winfo width .]+{target_width}+140-[winfo width .pane.chart]}}]x700";update')
        time.sleep(.2)
        width=int(remote("expr {[winfo width .pane.chart]-140}"))
        assert abs(width-target_width)<=2 and int(remote("llength $::shown"))==4
        remote(verify_traces)
        remote("set benchColors {#61d6a7 #ffc874 #7ebaff #e897c8}; verifyTraces .pane.chart $benchColors")
        # Time inside the viewer to exclude the control interpreter's X11 round trips.
        samples=remote(f"""
            set stats {{}}
            foreach {{lo hi}} $::domain break
            for {{set i 1}} {{$i<={args.frames}}} {{incr i}} {{
                set delta [expr {{($hi-$lo)*$i/({args.frames}*12.)}}]
                set begin [clock microseconds]
                request range [expr {{$lo+$delta}}] [expr {{$hi-$delta}}]
                vwait ::frameCount
                update idletasks
                winfo pointerx .
                lappend stats [expr {{([clock microseconds]-$begin)/1000.}}]
                verifyTraces .pane.chart $benchColors
            }}
            set stats
        """)
        durations=list(map(float,root.tk.splitlist(samples)))
        print(json.dumps(dict(engine="Rust/X11",traces=4,width=width,frames=len(durations),
                              median_ms=median(durations),mean_ms=sum(durations)/len(durations))),flush=True)
    finally:
        try:
            root.tk.call("send",name,"after idle {destroy .}")
            proc.wait(timeout=5)
        except (tkinter.TclError,subprocess.TimeoutExpired):
            proc.terminate()
root.destroy()
