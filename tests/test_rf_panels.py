"""Complex ACE panel projections, margins, geometry and native source references."""
from pathlib import Path
import tempfile
import sys
import tkinter as tk
import unittest

RES=Path(__file__).resolve().parents[1]/"Waveform Studio.app/Contents/Resources"
REF=Path(__file__).resolve().parent/"reference"
sys.path.insert(0,str(RES))
from batch_tcl import Interpreter
from complex_charts import transform
from panel_layouts import open_layouts
from sx_session import read_sx
from waveview import Viewer
from workspace_io import write_session,read_session


class ComplexPanelTests(unittest.TestCase):
    def setUp(self):
        try:
            self.root=tk.Tk()
        except tk.TclError as exc:
            self.skipTest(str(exc))
        self.addCleanup(self.root.destroy)
        self.errors=[]
        self.root.report_callback_exception=lambda *args:self.errors.append(args)
        self.viewer=Viewer(self.root)
        self.e=Interpreter(self.viewer,str(REF/"loop.raw"))

    def test_original_resaved_rf_layout(self):
        runs,_,_,warnings=read_sx(REF/"rf_layout.sx")
        panels=[run[2]["layouts"]["tabs"][0]["panels"][0] for run in runs[1:]]
        self.assertEqual([pane["sx_kind"] for pane in panels],["linear","polar","smith"])
        self.assertEqual(panels[-1]["parameters"],{"normz":50.,"smith_data":"z"})
        self.assertTrue(all(p["complex_lines"]["0"]["name"]=="v(out)" for p in panels))
        self.assertEqual(warnings,[])

    def test_original_projections_polar_readouts_and_saved_grid(self):
        t=self.e.tk
        chart=self.e.charts
        records=[]
        t.createcommand("capture_rf",records.append)
        t.eval("proc puts {line} {capture_rf $line}")
        self.e.source(REF/"rf_panels.tcl")
        self.assertEqual(records,(REF/"rf_panels.expected").read_text().splitlines())
        with tempfile.TemporaryDirectory() as tmp:
            tmp=Path(tmp)
            for v in list(chart.views)[-2:]:
                chart.update(v)
                p=chart.views[v].panels[0]
                canvas=chart.views[v].canvas
                self.assertGreater(len(canvas.find_withtag("plane_grid")),7)
                coords=canvas.coords(canvas.find_withtag("trace")[0])
                xa,ya=chart.axis_maps[p]
                start=transform(complex(6.12835554495182,-5.14230087749231),chart.panels[p])
                self.assertAlmostEqual(coords[0],xa.pixel(start.real),places=5)
                self.assertAlmostEqual(coords[1],ya.pixel(start.imag),places=5)
                if chart.panels[p].kind=="polar":
                    box,_=chart.hits[v][p]
                    canvas.event_generate("<MouseWheel>",x=round((box[0]+box[2])/2),y=round((box[1]+box[3])/2),delta=120)
                    self.root.update()
                    self.assertAlmostEqual(chart.panels[p].options["radius"],6.4)
                path=tmp/(chart.panels[p].kind+".png")
                t.call("sx_dump_png",v,str(path))
                self.assertTrue(path.read_bytes().startswith(b"\x89PNG"))
            sx=tmp/"rf.sx"
            t.call("sx_save_session",str(sx),"-relpath")
            self.assertEqual(sx.read_text().count('name=v(out)"'),3)
            runs,active,_basket,_warnings=read_sx(sx)
            for run in runs[1:]:
                state=run[2]
                pane=state["layouts"]["tabs"][0]["panels"][0]
                meta=pane["complex_lines"]["0"]
                self.assertEqual(state["selected"],[0])
                self.assertEqual(run[1].signals[meta["real"]].name,"v(out) · Re")
                self.assertEqual(run[1].signals[meta["imag"]].name,"v(out) · Im")
            t.call("sx_load_session",str(sx))
            win=open_layouts(self.viewer)
            self.root.update()
            self.assertTrue(win.canvas.find_withtag("trace"))
            self.assertTrue(win.canvas.find_withtag("plane_grid"))
            self.viewer.capture()
            wvs=tmp/"rf.wvs"
            write_session(wvs,self.viewer.runs,self.viewer.current)
            loaded,active,_=read_session(wvs)
            self.assertEqual(loaded[active][2]["layouts"]["tabs"][0]["panels"][0]["sx_kind"],"smith")
        self.assertEqual(self.errors,[])


if __name__=="__main__":
    unittest.main()
