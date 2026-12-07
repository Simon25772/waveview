"""Reference parity plus screen geometry and persistence for typed graph panels."""
from pathlib import Path
import math
import sys
import tempfile
import tkinter as tk
import unittest

APP=Path(__file__).resolve().parents[1]/"Waveform Studio.app/Contents/Resources"
REF=Path(__file__).resolve().parent/"reference"
sys.path.insert(0,str(APP))
from batch_tcl import Interpreter
from plot_export import save_plot
from sx_session import read_sx
from waveview import Viewer


class TypedPanelTests(unittest.TestCase):
    def setUp(self):
        try:
            self.root=tk.Tk()
        except tk.TclError as exc:
            self.skipTest(f"Tk display unavailable: {exc}")
        self.addCleanup(self.root.destroy)
        self.viewer=Viewer(self.root)
        self.engine=Interpreter(self.viewer,str(REF/"clock.raw"))
        self.chart=self.engine.charts
        self.errors=[]
        self.root.report_callback_exception=lambda *args:self.errors.append(args)

    def test_original_and_exports(self):
        records=[]
        self.engine.tk.createcommand("take",records.append)
        self.engine.tk.eval("proc puts {line} {take $line}")
        self.engine.source(REF/"typed_panels.tcl")
        self.assertEqual(records,(REF/"typed_panels.expected").read_text().splitlines())
        hist_v,eye_v=list(self.chart.views)[-2:]
        with tempfile.TemporaryDirectory() as folder:
            for i,v in enumerate((hist_v,eye_v)):
                self.chart.update(v)
                canvas=self.chart.views[v].canvas
                traces=canvas.find_withtag("trace")
                self.assertTrue(traces)
                if i==0:
                    self.assertEqual(len(canvas.find_withtag("bin")),4)
                    self.assertTrue(all(canvas.type(item)=="rectangle" for item in traces))
                else:
                    self.assertGreaterEqual(len(traces),4)
                p=Path(folder)/f"chart_{i}.png"
                save_plot(canvas,p)
                self.assertTrue(p.read_bytes().startswith(b"\x89PNG"))
            dest=Path(folder)/"typed.sx"
            self.engine.tk.call("sx_save_session",str(dest),"-relpath")
            self.engine.tk.call("sx_load_session",str(dest))
            typed=[p for p in self.chart.panels.values() if p.kind in ("histogram","eyediag")]
            self.assertEqual([p.kind for p in typed],["histogram","eyediag"])
            self.assertEqual(typed[0].options["bin_count"],4)
            self.assertAlmostEqual(typed[1].options["eye_width"],4e-9,delta=1e-19)
        self.root.update()
        self.assertEqual(self.errors,[])

    def test_frequency_and_duty_generated_chart_traces(self):
        records=[]
        t=self.engine.tk
        t.createcommand("capture_vs",records.append)
        t.eval("proc puts {line} {capture_vs $line}")
        self.engine.source(REF/"versus_x.tcl")
        expected=(REF/"versus_x.expected").read_text().splitlines()
        self.assertEqual(len(records),len(expected))
        for got,want in zip(records,expected):
            if "{}" in want:
                self.assertEqual(got,want)
                continue
            fields,original=got.split(),want.split()
            self.assertEqual(fields[:3],original[:3])
            self.assertEqual(len(fields),len(original))
            for i,(a,b) in enumerate(zip(fields[3:],original[3:])):
                if i%2:
                    tolerance=.05 if fields[1]=="duty" else abs(float(b))*1e-8
                    self.assertAlmostEqual(float(a),float(b),delta=tolerance)
                else:
                    self.assertAlmostEqual(float(a),float(b),delta=1e-12)
        target=self.chart.views[self.chart.current()]
        self.assertTrue(target.canvas.find_withtag("trace"))
        self.assertEqual(self.errors,[])

    def test_cutoffs_and_bandwidth_of_peak_and_notch(self):
        records=[]
        self.engine.argument=str(REF/"bands.raw")
        self.engine.tk.createcommand("capture_bands",records.append)
        self.engine.tk.eval("proc puts {line} {capture_bands $line}")
        self.engine.source(REF/"band_metrics.tcl")
        self.assertEqual(records,(REF/"band_metrics.expected").read_text().splitlines())

    def test_graphical_statistics_edges_and_decibel_axes(self):
        records=[]
        t=self.engine.tk
        t.createcommand("capture_graph",records.append)
        t.eval("proc puts {line} {capture_graph $line}")
        self.engine.source(REF/"graph_metrics.tcl")
        self.assertEqual(records,(REF/"graph_metrics.expected").read_text().splitlines())
        v=self.chart.current()
        p=self.chart.views[v].panels[0]
        t.call("sx_set_panel_x_type",p,"db20")
        t.call("sx_set_panel_y_type",p,"db10")
        self.chart.update(v)
        canvas=self.chart.views[v].canvas
        xa,ya=self.chart.axis_maps[p]
        points=canvas.coords(canvas.find_withtag("trace")[0])
        self.assertAlmostEqual(points[0],xa.pixel(-180))
        self.assertAlmostEqual(points[1],ya.pixel(0))
        self.assertAlmostEqual(points[-2],xa.pixel(20*math.log10(17e-9)))
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/"decibel.sx"
            t.call("sx_save_session",str(path),"-relpath")
            t.call("sx_load_session",str(path))
            p=t.call("sx_first_panel",self.chart.current())
            self.assertEqual(t.call("sx_yaxis_attribute",p,"-scale").strip(),"dB10")
            refs=[g for g in self.chart.measures.values() if g.reference]
            self.assertEqual(len(refs),1)
            self.assertEqual(self.chart.lines[refs[0].reference].signal.name,"v(bias)")
            self.root.update()
            self.assertEqual(self.errors,[])

    def test_parametric_hidden_x_wave_and_cross_file_session(self):
        records=[]
        t=self.engine.tk
        t.createcommand("take",records.append)
        t.eval("proc puts {line} {take $line}")
        with tempfile.TemporaryDirectory() as tmp:
            sx=Path(tmp)/"parameter.sx"
            self.engine.argument=t.call("list",str(REF/"clock.raw"),str(REF/"ramp.raw"),str(sx))
            self.engine.source(REF/"x_variable.tcl")
            self.assertEqual(records,(REF/"x_variable.expected").read_text().splitlines())
            v=t.eval("sx_current_wv")
            p=t.eval("sx_first_panel [sx_current_wv]")
            self.chart.update(v)
            self.assertEqual(self.chart.panels[p].xline.signal.name,"v(out)")
            self.assertEqual(len(self.chart.panels[p].lines),1)
            run=self.chart.make_run(v)
            self.assertEqual(run[2]["selected"],[0])
            self.assertEqual(run[1].signals[run[2]["layouts"]["tabs"][0]["panels"][0]["x_signal"]].name,"v(out)")
            canvas=self.chart.views[v].canvas
            coords=canvas.coords(canvas.find_withtag("trace")[0])
            xa,ya=self.chart.axis_maps[p]
            self.assertAlmostEqual(coords[0],xa.pixel(.25),places=6)
            self.assertAlmostEqual(coords[1],ya.pixel(1),places=6)
            self.assertAlmostEqual(coords[-2],xa.pixel(.75),places=6)
            self.assertAlmostEqual(coords[-1],ya.pixel(3),places=6)
            self.assertEqual(sx.read_text().count("wdf "),3)  # two source catalog rows plus src=wdf
        self.assertEqual(self.errors,[])

    def test_log_coordinates_gui_measure_menu_and_round_trip(self):
        t=self.engine.tk
        t.eval("""
            set f [sx_open_sim_file_read [sx_get_cmd_arg]]
            set w [sx_first_wave $f]
            set v [sx_new_wv]
            set p [sx_new_panel linear 1:1]
            set l [sx_append_line $p $w]
            sx_set_line_parm $l -show_point on
            sx_xaxis_attribute $p -scale log
            sx_yaxis_attribute $p -scale log
            sx_xaxis_attribute $p -grid off
            sx_update_wv $v
        """)
        self.root.update()
        v,p,l=(t.eval("set "+key) for key in ("v","p","l"))
        canvas=self.chart.views[v].canvas
        box,_=self.chart.hits[v][p]
        expected=box[0]+(box[2]-box[0])*math.log(2)/math.log(17)
        xs=[(canvas.coords(item)[0]+canvas.coords(item)[2])/2 for item in canvas.find_withtag("samples")]
        self.assertAlmostEqual(xs[1],expected,places=6)
        menu=tk.Menu(canvas,tearoff=False)
        self.chart.graph_actions(menu,p,6e-9,2.)
        entry=next(i for i in range(menu.index("end")+1) if menu.type(i)=="cascade" and menu.entrycget(i,"label").startswith("测量"))
        choices=menu.nametowidget(menu.entrycget(entry,"menu"))
        choices.invoke("阈值频率")
        self.root.update()
        self.assertTrue(any("250M" in canvas.itemcget(i,"text") for i in canvas.find_withtag("annotation")))
        self.chart.store_run(v)
        editor=self.viewer.layouts()
        self.root.update()
        self.assertTrue(editor.source_grid.axis_maps["panel_0"][0].log)
        self.assertTrue(any("250M" in editor.canvas.itemcget(i,"text") for i in editor.canvas.find_withtag("annotation")))
        with tempfile.TemporaryDirectory() as folder:
            sx=Path(folder)/"measure.sx"
            self.engine.tk.call("sx_save_session",str(sx),"-relpath")
            runs,index,_,_=read_sx(sx)
            pane=runs[index][2]["layouts"]["tabs"][0]["panels"][0]
            self.assertEqual(pane["sx_panel"]["xaxis"],"log")
            self.assertEqual(pane["graph_measures"][0]["op"],"freq")
        self.assertEqual(self.errors,[])


if __name__=="__main__":
    unittest.main()
