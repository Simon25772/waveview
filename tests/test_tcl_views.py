"""Reference output and real Tk graphics for Tcl-controlled waveform displays."""
from pathlib import Path
import sys
import tempfile
import tkinter as tk
import unittest

APP = Path(__file__).resolve().parents[1] / "Waveform Studio.app/Contents/Resources"
REF = Path(__file__).resolve().parent/"reference"
sys.path.insert(0,str(APP))
from batch_tcl import Interpreter
from waveview import Viewer
from workspace_io import read_session, write_session


def compare_reference(test, engine, mode):
    captured = []
    engine.tk.createcommand("capture_view_result",captured.append)
    engine.tk.eval("proc puts {line} {capture_view_result $line}")
    engine.source(REF/"views.tcl")
    test.assertEqual(captured,(REF/f"views_{mode}.expected").read_text().splitlines())


class HeadlessTests(unittest.TestCase):
    def test_headless_reference(self):
        compare_reference(self,Interpreter(argument=str(REF/"ramp.raw")),"no_gui")


class GuiTests(unittest.TestCase):
    def setUp(self):
        try:
            self.root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(f"Tk display unavailable: {exc}")
        self.addCleanup(self.root.destroy)
        self.errors = []
        self.root.report_callback_exception = lambda *args: self.errors.append(args)
        self.viewer = Viewer(self.root)
        self.engine = Interpreter(self.viewer, str(REF/"ramp.raw"))
        self.charts = self.engine.charts
        self.eval = self.engine.tk.eval

    def test_reference(self):
        compare_reference(self,self.engine,"gui")
        self.root.update()
        self.assertEqual(self.errors,[])

    def test_multiple_sx_views_and_object_restore(self):
        captured = []
        self.engine.tk.createcommand("capture_view_result",captured.append)
        self.engine.tk.eval("proc puts {line} {capture_view_result $line}")
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/"two views.sx"
            self.engine.argument = self.engine.tk.call("list",str(REF/"ramp.raw"),str(path))
            self.engine.source(REF/"view_sessions.tcl")
            self.assertEqual(captured,(REF/"view_sessions.expected").read_text().splitlines())
            self.assertEqual(path.read_text().count("wdf 0 "),1)
            self.assertEqual([v.name for v in self.charts.views.values()],["Driver","Response"])
            before = list(self.charts.views)
            with self.assertRaises(tk.TclError):
                self.engine.tk.call("sx_load_session",str(Path(folder)/"missing.sx"))
            self.assertEqual(list(self.charts.views),before)
        self.root.update()
        self.assertEqual(self.errors,[])

    def test_original_session_handles_and_native_canvas(self):
        self.engine.tk.call("sx_load_session",str(REF/"layout.sx"))
        self.root.update()
        self.assertEqual([v.name for v in self.charts.views.values()],["waveview 1","bench"])
        self.assertEqual(self.eval("sx_first_panel [sx_first_wv]"),"NULL")
        p = self.eval("sx_get_last_panel [sx_current_wv]")
        l = self.engine.tk.call("sx_first_line",p)
        self.assertEqual(self.engine.tk.call("sx_get_wave_alias",l),"out")
        self.assertEqual(self.engine.tk.call("sx_get_name",l),"v(out)")
        self.assertEqual(self.engine.tk.call("sx_get_line_color",l),"0:200:120")
        editor = self.viewer.layouts()
        self.root.update()
        self.assertEqual(editor.table.item("1","text"),"out")
        self.assertEqual(editor.source_grid.limits("panel_0","x"),(.5e-9,2.5e-9))
        self.assertEqual(editor.source_grid.limits("panel_1","x"),(0.,3e-9))
        self.assertEqual(editor.cursors,[1e-9,2e-9])
        self.assertEqual(self.errors,[])

    def test_grid_render_drag_raster_and_workspace(self):
        self.eval("""
            set f [sx_open_sim_file_read [sx_get_cmd_arg]]
            set w [sx_first_wave $f]
            set b [sx_next_wave $w]
            set v [sx_new_wv]
            sx_wv_name $v Bench
            sx_set_wv_title $v {Transient comparison}
            set p [sx_append_panel $v linear 1:1]
            set q [sx_append_panel $v linear 1:2]
            sx_set_panel_title $q Response
            set l [sx_append_line $p $w]
            set m [sx_append_line $q $b]
            set again [sx_append_line $q $w]
            sx_set_line_alias $m output
            sx_set_line_color $m 25:160:220
            sx_set_line_style $m 3
            sx_set_line_width $m thick
            sx_set_x_range $p 0.25n 2.75n
            sx_set_y_range $q -1 1.5
            set c [sx_add_cursor $p 1n]
            set n [sx_add_monitor $p -atype MAX -range ZOOM]
            set gm [sx_gmeas_rms $m]
            sx_update_wv $v
        """)
        self.root.update()
        v,p,q,m,c = [self.eval("set "+s) for s in ("v","p","q","m","c")]
        canvas = self.charts.views[v].canvas
        trace = next(i for i in canvas.find_withtag(m) if "trace" in canvas.gettags(i))
        self.assertEqual(canvas.itemcget(trace,"fill"),"#19a0dc")
        self.assertEqual(float(canvas.itemcget(trace,"width")),3)
        self.assertTrue(canvas.itemcget(trace,"dash"))
        box,limits = self.charts.hits[v][p]
        self.assertLess(box[2],self.charts.hits[v][q][0][0])
        annotations = [canvas.itemcget(i,"text") for i in canvas.find_withtag("annotation")]
        self.assertTrue(any("RMS:" in s for s in annotations))
        self.assertTrue(any("Max:2.75" in s for s in annotations))
        center = round((box[1]+box[3])/2)
        xpos = lambda t: round(box[0]+(box[2]-box[0])*(t-limits[0])/(limits[1]-limits[0]))
        canvas.event_generate("<Button-1>",x=xpos(1e-9),y=center)
        canvas.event_generate("<B1-Motion>",x=xpos(2e-9),y=center,state=256)
        canvas.event_generate("<ButtonRelease-1>",x=xpos(2e-9),y=center)
        self.root.update()
        self.assertAlmostEqual(self.charts.cursors[c].x,2e-9,delta=1e-11)
        with tempfile.TemporaryDirectory() as folder:
            for cmd,extension,magic in (("sx_dump_png","png",b"\x89PNG"),("sx_dump_jpeg","jpg",b"\xff\xd8"),
                                        ("sx_print_ps","ps",b"%!PS")):
                target = Path(folder)/("chart."+extension)
                self.engine.tk.call(cmd,v,str(target))
                self.assertTrue(target.read_bytes().startswith(magic))
            self.charts.store_run(v)
            editor = self.viewer.layouts()
            self.root.update()
            self.assertEqual(editor.table.item("1","text"),"output")
            source = editor.source_grid
            hit = source.hits["workspace"]
            self.assertLess(hit["panel_0"][0][2],hit["panel_1"][0][0])
            self.assertEqual(source.limits("panel_1","y"),(-1.,1.5))
            native_trace = next(i for i in editor.canvas.find_withtag("signal_1") if "trace" in editor.canvas.gettags(i))
            self.assertEqual(editor.canvas.itemcget(native_trace,"fill"),"#19a0dc")
            self.assertTrue(editor.canvas.itemcget(native_trace,"dash"))
            box,limits = hit["panel_1"]
            xx,yy = round((box[0]+box[2])/2),round((box[1]+box[3])/2)
            editor.active.set(1)
            editor.canvas.event_generate("<Button-1>",x=xx,y=yy)
            editor.canvas.event_generate("<ButtonRelease-1>",x=xx,y=yy)
            self.root.update()
            self.assertAlmostEqual(editor.cursors[1],1.5e-9,delta=2e-11)
            editor.canvas.event_generate("<MouseWheel>",x=xx,y=yy,delta=120)
            self.root.update()
            self.assertLess(source.limits("panel_1","x")[1],limits[1])
            self.assertEqual(source.limits("panel_0","x"),(0.25e-9,2.75e-9))
            self.viewer.capture()
            target = Path(folder)/"workspace.wvs"
            write_session(target,self.viewer.runs,self.viewer.current)
            runs,index,_ = read_session(target)
            _,data,state = runs[index]
            self.assertEqual([s.name for s in data.signals],["v(in)","v(out)","v(in)"])
            p0,p1 = state["layouts"]["tabs"][0]["panels"]
            self.assertEqual(p1["sx_panel"]["cidx"],"1")
            self.assertEqual(p1["traces"],[1,2])
            self.assertEqual(p1["sx_attrs"]["1"]["user_color"],"25:160:220")
            self.assertEqual(p1["sx_attrs"]["1"]["alias"],"output")
            self.assertEqual(state["sx_refs"][1][2],"v(out)")
            self.assertAlmostEqual(state["cursors"][0],2e-9,delta=1e-11)
        self.assertEqual(self.errors,[])


if __name__=="__main__":
    unittest.main()
