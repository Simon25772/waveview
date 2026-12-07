"""Real canvas editing, session round-trips and WaveView annotation command parity."""
from pathlib import Path
import sys
import tempfile
import tkinter as tk
import unittest
from unittest.mock import patch
from xml.etree import ElementTree as ET

APP=Path(__file__).resolve().parents[1]/"Waveform Studio.app/Contents/Resources"
REF=Path(__file__).resolve().parent/"reference"
sys.path.insert(0,str(APP))
from batch_tcl import Interpreter
from plot_export import write_svg
from sx_session import read_sx, write_sx
from waveview import Viewer
from workspace_io import read_session, write_session


class DrawingsTests(unittest.TestCase):
    def setUp(self):
        try:
            self.root=tk.Tk()
        except tk.TclError as exc:
            self.skipTest(f"Tk display unavailable: {exc}")
        self.addCleanup(self.root.destroy)
        self.viewer=Viewer(self.root)
        self.errors=[]
        self.root.report_callback_exception=lambda *args:self.errors.append(args)
        self.viewer.open_path(REF/"ramp.raw")
        self.root.update()

    def test_mouse_notes_shapes_and_session(self):
        v=self.viewer
        layer=v.notes
        key=v.selected_indices()[0]
        box=layer.regions[key].box
        x,y=round(box[0]+(box[2]-box[0])*.3),round((box[1]+box[3])/2)
        menu=tk.Menu(v.canvas,tearoff=False)
        layer.menu_items(menu,key,x,y)
        with patch("plot_notes.simpledialog.askstring",return_value="edge"):
            menu.invoke(0)
        self.root.update()
        label=layer.rows[str(key)][0]
        item=next(i for i in v.canvas.find_withtag("drawing") if v.canvas.type(i)=="text")
        bounds=v.canvas.bbox(item)
        tx,ty=(bounds[0]+bounds[2])//2,(bounds[1]+bounds[3])//2
        old_x=label["x"]
        for event,xx in (("<Button-1>",tx),("<B1-Motion>",tx+25),("<ButtonRelease-1>",tx+25)):
            v.canvas.event_generate(event,x=xx,y=ty)
        self.root.update()
        self.assertGreater(label["x"],old_x)
        menu.invoke(1)  # Select the arrow tool, then place the endpoint in the chart.
        v.canvas.event_generate("<Button-1>",x=x+70,y=y-14)
        v.canvas.event_generate("<ButtonRelease-1>",x=x+70,y=y-14)
        menu.invoke(4)  # Crosshair.
        menu.invoke(5)  # Horizontal crossings.
        self.root.update()
        notes=layer.rows[str(key)]
        self.assertEqual([n["kind"] for n in notes],["text","arrow","cross","hcursor"])
        self.assertGreater(notes[1]["x2"],notes[1]["x"])
        self.assertGreater(notes[1]["y2"],notes[1]["y"])
        self.assertTrue(any(v.canvas.type(i)=="line" and v.canvas.itemcget(i,"arrow")=="last"
                            for i in v.canvas.find_withtag("drawing")))
        v.capture()
        with tempfile.TemporaryDirectory() as tmp:
            tmp=Path(tmp)
            write_session(tmp/"notes.wvs",v.runs,v.current)
            runs,active,_=read_session(tmp/"notes.wvs")
            self.assertEqual(runs[active][2]["drawings"][str(key)],notes)
            write_sx(tmp/"notes.sx",v.runs[v.current])
            runs2,j,_,_=read_sx(tmp/"notes.sx")
            restored=runs2[j][2]["layouts"]["tabs"][0]["panels"][0]["drawings"]
            self.assertEqual(restored,notes)
            write_svg(v.canvas,tmp/"notes.svg")
            svg=ET.parse(tmp/"notes.svg")
            self.assertTrue(svg.findall(".//{*}polygon"))
            self.assertTrue(any(item.text=="edge" for item in svg.findall(".//{*}text")))
        self.assertEqual(self.errors,[])

    def test_reference_commands_and_original_session(self):
        v=self.viewer
        engine=Interpreter(v)
        captured=[]
        engine.tk.createcommand("capture_note",captured.append)
        engine.tk.eval("proc puts {line} {capture_note $line}")
        with tempfile.TemporaryDirectory() as tmp:
            tmp=Path(tmp)
            engine.argument=engine.tk.call("list",str(REF/"ramp.raw"),str(tmp/"generated.sx"))
            engine.source(REF/"annotations.tcl")
            self.assertEqual(captured,(REF/"annotations.expected").read_text().splitlines())
            for path in (tmp/"generated.sx",REF/"annotations.sx"):
                engine.tk.call("sx_load_session",str(path))
                self.root.update()
                chart=engine.charts
                view=chart.views[chart.active]
                pane=chart.panels[view.panels[0]]
                self.assertEqual(pane.labels,{"x":"Timing","y":"Input V"})
                anchored=next(n for n in pane.drawings if n.get("text")=="Input corner")
                self.assertAlmostEqual(anchored["x"],1e-9,delta=1e-20)
                self.assertTrue(anchored["vertical"])
                self.assertEqual(anchored["color"],"#ffff00")
                horizontal=next(n for n in pane.drawings if n["kind"]=="hcursor")
                self.assertEqual(horizontal["waves"],["v(in)"])
                self.assertTrue(horizontal["locked"])
                self.assertEqual(horizontal["y"],1.7)
                self.assertEqual(len(view.canvas.find_withtag("samples")),4)
                cursor_text=[view.canvas.itemcget(i,"text") for i in view.canvas.find_withtag("drawing")
                             if view.canvas.type(i)=="text"]
                self.assertTrue(any("1.7e-09" in t and "v(in)" in t for t in cursor_text))
                write_svg(view.canvas,tmp/"note.svg")
                svg=ET.parse(tmp/"note.svg")
                note=next(t for t in svg.findall(".//{*}text") if t.text=="Input corner")
                self.assertIn("rotate(-90",note.get("transform"))
        self.assertEqual(self.errors,[])


if __name__=="__main__":
    unittest.main()
