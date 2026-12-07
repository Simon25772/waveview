"""Compare editable axes and graphical measurements with independently run ACE fixtures."""
from pathlib import Path
import tempfile
import sys
import tkinter as tk
import unittest

RES=Path(__file__).resolve().parents[1]/"Waveform Studio.app/Contents/Resources"
REF=Path(__file__).resolve().parent/"reference"
sys.path.insert(0,str(RES))
from batch_tcl import Interpreter
from sx_session import read_sx
from waveview import Viewer


class AdvancedChartTests(unittest.TestCase):
    def setUp(self):
        try:
            self.root=tk.Tk()
        except tk.TclError as exc:
            self.skipTest(str(exc))
        self.addCleanup(self.root.destroy)
        self.errors=[]
        self.root.report_callback_exception=lambda *args:self.errors.append(args)
        self.viewer=Viewer(self.root)
        self.engine=Interpreter(self.viewer,str(REF))
        self.t=self.engine.tk
        self.charts=self.engine.charts
        self.records=[]
        self.t.createcommand("collect",self.records.append)
        self.t.eval("proc puts {s} {collect $s}")

    def test_reference_power_edges_and_sweeps(self):
        self.engine.source(REF/"advanced_graph.tcl")
        self.assertEqual(self.records,(REF/"advanced_graph.expected").read_text().splitlines())
        self.assertEqual({cmd for cmd in (REF/"ace_commands.txt").read_text().splitlines() if cmd.startswith("sx_gmeas_")},
                         set(self.t.splitlist(self.t.call("info","commands","sx_gmeas_*"))))
        self.assertEqual(self.errors,[])

    def test_current_scaling_persisted_and_zoom_undo(self):
        c=self.charts
        f=self.t.call("sx_open_sim_file_read",str(REF/"power-linear.raw"))
        waves=self.engine.files[f].waves
        v=c.new();p=c.panel(v);a=c.line(p,waves[0]);i=c.line(p,waves[-1])
        c.set_range(p,"x",2,11);c.set_full(p,"x",0,40);c.set_full(p,"y",-5,99)
        c.right_axis(p,"show");c.axis_label(p,"y2","Current");c.update(v)
        self.root.update()
        canvas=c.views[v].canvas
        self.assertEqual(len(canvas.find_withtag("right_axis")),5)
        self.assertEqual(c.limits(p,"y2"),(.001,.031))
        traces=[item for item in canvas.find_withtag(i) if "trace" in canvas.gettags(item)]
        self.assertTrue(traces)
        left,top,right,bottom=c.hits[v][p][0]
        self.assertAlmostEqual(canvas.coords(traces[0])[1],bottom-(bottom-top)/30,places=5)
        canvas.event_generate("<MouseWheel>",x=round((left+right)/2),y=round((top+bottom)/2),delta=120)
        self.root.update()
        self.assertLess(c.limits(p,"x")[1]-c.limits(p,"x")[0],9)
        self.t.call("sx_undo");self.assertEqual(c.limits(p,"x"),(2,11))
        # The original excludes programmatic setters from its undo history.
        c.set_range(p,"x",3,8);self.t.call("sx_undo");self.assertEqual(c.limits(p,"x"),(3,8))
        with tempfile.TemporaryDirectory() as folder:
            sx=Path(folder)/"dual.sx";self.t.call("sx_save_session",str(sx),"-relpath")
            runs,active,_,_=read_sx(sx)
            pane=runs[active][2]["layouts"]["tabs"][0]["panels"][0]
            self.assertEqual(pane["sx_panel"]["axis2"],"true")
            self.assertEqual(pane["sx_panel"]["y2label"],"Current")
            self.assertEqual(float(pane["sx_panel"]["uymin"]),-5)
            self.t.call("sx_load_session",str(sx))
            p=c.views[c.current()].panels[0]
            self.assertEqual(c.limits(p,"x",True),(0,40));self.assertEqual(c.limits(p,"y2"),(.001,.031))
        self.assertEqual(self.errors,[])

    def test_drag_length_and_plot_distributions(self):
        c=self.charts
        f=self.t.call("sx_open_sim_file_read",str(REF/"clock.raw"))
        v=c.new();p=c.panel(v);line=c.line(p,self.engine.files[f].waves[0]);ref=c.line(p,self.engine.files[f].waves[1])
        m=c.measure(line,"length",("-x1","2n","-x2","4n","-refline",ref))
        self.assertIn("LEN:1.25",c.query(m))
        c.update(v);self.root.update()
        canvas=c.views[v].canvas
        items=canvas.find_withtag("coordinate:-x1");self.assertEqual(len(items),1)
        x,y,xx,yy=canvas.coords(items[0])
        xa,ya=c.axis_maps[p]
        canvas.event_generate("<Button-1>",x=round((x+xx)/2),y=round((y+yy)/2))
        canvas.event_generate("<B1-Motion>",x=round(xa.pixel(5e-9)),y=round(ya.pixel(1)))
        canvas.event_generate("<ButtonRelease-1>",x=round(xa.pixel(5e-9)),y=round(ya.pixel(1)))
        self.root.update()
        self.assertNotIn("LEN:1.25",c.query(m))
        ydiff=c.measure(line,"ydiff",("-refline",ref,"-x","2n"))
        self.assertIn("D:-1.75",c.query(ydiff))
        mf=c.measure(line,"fvst",("-x1","1n","-x2","17n","-y","2"))
        wave=c.measure_distribution(mf)
        self.assertAlmostEqual(self.engine.signal(wave).values[0],250e6,places=5)
        mj=c.measure(line,"jitter",("-x","7n","-width","12n","-y","2"))
        w=c.measure_distribution(mj)
        self.assertEqual(len(self.engine.signal(w).values),3)
        self.root.update()
        self.assertTrue(c.views[c.current()].canvas.find_withtag("bin"))
        self.assertEqual(self.errors,[])

    def test_swept_ydiff(self):
        self.engine.source(REF/"swept_ydiff.tcl")
        self.assertEqual(self.records,(REF/"swept_ydiff.expected").read_text().splitlines())
        self.assertEqual(self.errors,[])


    def test_original_versus_delay_and_zero_length(self):
        self.engine.source(REF/"delay_plot.tcl")
        self.assertEqual(self.records,(REF/"delay_plot.expected").read_text().splitlines())
        self.assertEqual(self.errors,[])


    def test_open_from_main_view_menu(self):
        self.viewer.open_path(REF/"power-linear.raw")
        self.viewer.selected={0,3}
        self.viewer.plot_order=[3,0]
        menu=self.root.nametowidget(self.root.cget("menu"))
        view_menu=menu.nametowidget(menu.entrycget("视图","menu"))
        view_menu.invoke("交互测量面板…")
        self.root.update()
        charts=self.viewer.measurement_engine.charts
        v=charts.current()
        p=charts.views[v].panels[0]
        self.assertEqual([charts.lines[l].signal.name for l in charts.panels[p].lines],["i(load)","fundamental"])
        self.assertEqual(charts.lines[charts.panels[p].lines[0]].file.title,"DC transfer characteristic")
        self.assertIsNotNone(charts.views[v].canvas.find_withtag("trace"))
        self.assertEqual(self.viewer.measurement_chart(),v)
        self.assertEqual(self.errors,[])
