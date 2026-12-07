"""Benchmark a private 1M-point, 16-trace RAW fixture. Run with the app's Python."""
import argparse
import json
from pathlib import Path
import resource
import struct
import subprocess
import sys
import tempfile
import time

RESOURCES = Path(__file__).resolve().parents[1] / "Waveform Studio.app/Contents/Resources"
sys.path.insert(0,str(RESOURCES))
COUNT = 1_000_001
CHANNELS = 16
SPIKE = 503_211


def generate(path):
    header = (f"Title: benchmark\nPlotname: Transient Analysis\nFlags: real double\n"
              f"No. Variables: {CHANNELS+1}\nNo. Points: {COUNT}\nVariables:\n0 time time\n" +
              "".join(f"{j+1} v{j} voltage\n" for j in range(CHANNELS))+"Binary:\n")
    fields = struct.Struct("<" + "d"*CHANNELS)
    templates = [fields.pack(*(i+j for j in range(CHANNELS))) for i in range(64)]
    with path.open("wb") as out:
        out.write(header.encode())
        block = bytearray()
        for i in range(COUNT):
            block.extend(struct.pack("<d",float(i)))
            if i == SPIKE:
                block.extend(fields.pack(9901.,*[i%64+j for j in range(1,CHANNELS)]))
            else:
                block.extend(templates[i%64])
            if len(block) >= 1024*1024:
                out.write(block)
                block.clear()
        out.write(block)


def rss():
    value = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return round(value/(1024**2 if sys.platform == "darwin" else 1024),1)


def run(path, eager):
    from tkinter import Tk
    import spice_import
    from waveview import Viewer
    from workspace_io import read_session,write_session
    if eager:
        spice_import.LARGE_FILE = sys.maxsize
    start = time.perf_counter()
    _,data = spice_import.read_raw(path)[0]
    opened = time.perf_counter()
    report = {"mode":"eager" if eager else "mapped", "open_seconds":round(opened-start,3),
              "open_peak_MiB":rss(), "samples":COUNT, "traces":CHANNELS}
    root = Tk()
    viewer = Viewer(root)
    root.update()
    before = time.perf_counter()
    viewer.load(data,"benchmark")
    root.update()
    assert len(data.signals) == CHANNELS and viewer.value_at(data.signals[0],SPIKE) == "9901"
    assert viewer.value_at(data.signals[-1], 4400.5) == "63.5"
    labels = [viewer.canvas.itemcget(i,"text") for i in viewer.canvas.find_all()
              if viewer.canvas.type(i)=="text"]
    assert "9901" in labels
    report.update(render_seconds=round(time.perf_counter()-before,3),render_peak_MiB=rss(),
                  canvas_items=len(viewer.canvas.find_all()))
    if not eager:
        session = path.with_suffix(".wvs")
        viewer.capture()
        before = time.perf_counter()
        write_session(session, viewer.runs,viewer.current)
        after_save=time.perf_counter()
        runs,active,_ = read_session(session)
        restored=runs[active][1]
        assert restored.signals[0].values[SPIKE]==9901. and restored.signals[-1].values[-1]==COUNT%64-1+15
        report.update(save_seconds=round(after_save-before,3),reopen_seconds=round(time.perf_counter()-after_save,3),
                      session_MiB=round(session.stat().st_size/1024**2,1),session_peak_MiB=rss())
    root.destroy()
    print(json.dumps(report))


if __name__ == "__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--input", type=Path)
    parser.add_argument("--eager", action="store_true")
    args=parser.parse_args()
    if args.input:
        run(args.input,args.eager)
    else:
        with tempfile.TemporaryDirectory() as tmp:
            source=Path(tmp)/"benchmark.raw"
            generate(source)
            for mode in (["--eager"],[]):
                subprocess.run([sys.executable,__file__,"--input",str(source),*mode],check=True)
