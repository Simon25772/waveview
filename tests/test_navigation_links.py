"""Original navigation commands and live, cross-source Tk window synchronization."""
from pathlib import Path
import sys
import shutil
import tempfile
import tkinter as tk
from tkinter import ttk
import unittest

RES = Path(__file__).resolve().parents[1] / "Waveform Studio.app/Contents/Resources"
REF = Path(__file__).resolve().parent/"reference"
sys.path.insert(0,str(RES))
from batch_tcl import Interpreter
from sx_session import read_sx,write_sx_runs
from panel_layouts import open_layouts
from waveview import Dataset, Signal, Viewer
from workspace_io import read_session, write_session


def descendants(widget):
    yield widget
    for child in widget.winfo_children():
        yield from descendants(child)


class NavigationTests(unittest.TestCase):
    def setUp(self):
        try:
            self.root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(str(exc))
        self.addCleanup(self.root.destroy)
        self.errors = []
        self.root.report_callback_exception = lambda *args:self.errors.append(args)
        self.v = Viewer(self.root)
        self.root.update()

    def test_navigation_reference(self):
        engine = Interpreter(self.v,str(REF/"clock.raw"))
        records = []
        engine.tk.createcommand("capture_nav",records.append)
        engine.tk.eval("proc puts {line} {capture_nav $line}")
        engine.source(REF/"navigation.tcl")
        self.assertEqual(records,(REF/"navigation.expected").read_text().splitlines())
        self.root.update()
        self.assertEqual(self.errors,[])

    def test_native_linked_session(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp=Path(tmp)
            shutil.copyfile(REF/"clock.raw",tmp/"clock.raw")
            shutil.copyfile(REF/"clock.raw",tmp/"clock_copy.raw")
            shutil.copyfile(REF/"linked.sx",tmp/"saved.sx")
            runs,*_=read_sx(tmp/"saved.sx")
            clocks=runs[-2:]
            for name,data,state in clocks:
                self.assertEqual(state["navigation_link"],dict(group="A",range=True,cursors=True))
                self.assertAlmostEqual(state["cursors"][1],11.4543325526932e-9,delta=1e-20)
                self.assertEqual(state["layouts"]["tabs"][0]["sx_mode"],"stack")
            write_sx_runs(tmp/"roundtrip.sx",clocks)
            saved=(tmp/"roundtrip.sx").read_text()
            self.assertEqual(saved.count("synced=1"),4)
            self.assertEqual(len({r[2]["sx_refs"][0][0] for r in clocks}),2)

    def test_linked_runs_and_independent_windows(self):
        v=self.v
        v.runs=[]
        v.current=None
        for unit,factor in (("ns",1.),("s",1e-9),("Hz",1.)):
            axis=[x*factor for x in range(11)]
            v.load(Dataset([Signal("drive",axis,[x*x for x in axis],"analog")],0,axis[-1],unit),unit)
        v.switch(0)
        first=open_layouts(v)
        v.switch(1)
        second=open_layouts(v)
        self.root.update()
        dialog=v.navigation.open()
        next(w for w in descendants(dialog) if isinstance(w,ttk.Button) and "全部数据集" in w.cget("text")).invoke()
        self.assertEqual([r[2].get("navigation_link",{}).get("group") for r in v.runs],["A","A",None])
        x,y=round(first.pixel(4)),80
        first.canvas.event_generate("<ButtonPress-1>",x=x,y=y)
        first.canvas.event_generate("<ButtonRelease-1>",x=x,y=y)
        self.root.update()
        self.assertAlmostEqual(v.cursors[0],4e-9,delta=2e-11)
        self.assertEqual(second.cursors,v.cursors)
        self.assertIsNone(v.runs[2][2]["cursors"][0])
        first.canvas.event_generate("<MouseWheel>",x=x,y=y,delta=120)
        self.root.update()
        self.assertGreater(first.left,0)
        self.assertAlmostEqual(v.left,first.left*1e-9,delta=1e-21)
        self.assertAlmostEqual(second.right,first.right*1e-9,delta=1e-21)
        old=first.left,first.right
        v.navigation.configure_run(v.runs[0],"A",False,True)
        v.zoom(.5)
        self.root.update()
        self.assertEqual((first.left,first.right),old)
        v.cursors[1]=6e-9
        v.draw_cursors()
        self.assertAlmostEqual(first.cursors[1],6)
        v.switch(2)
        self.assertEqual((v.left,v.right),(0,10))
        with tempfile.TemporaryDirectory() as tmp:
            f=Path(tmp)/"linked.wvs"
            v.capture()
            write_session(f,v.runs,v.current)
            runs,active,basket=read_session(f)
            self.assertEqual(active,2)
            self.assertEqual(runs[0][2]["navigation_link"],dict(group="A",range=False,cursors=True))
            self.assertAlmostEqual(runs[0][2]["cursors"][1],6)
        self.assertEqual(self.errors,[])

    def test_select_line_and_move_anchor_pair(self):
        engine=Interpreter(self.v)
        t,chart=engine.tk,engine.charts
        f=t.call("sx_open_sim_file_read",str(REF/"clock.raw"))
        v=t.call("sx_current_wv")
        p=t.call("sx_append_panel",v,"linear","1:1")
        dest=t.call("sx_append_panel",v,"linear","2:1")
        first=t.call("sx_first_wave",f)
        l=t.call("sx_append_line",p,first)
        b=t.call("sx_append_line",p,t.call("sx_next_wave",first))
        metric=t.call("sx_gmeas_diff",l,"-x1","1n","-x2","3n","-refline",b)
        chart.update(v)
        self.root.update()
        canvas=chart.views[v].canvas
        def legend():
            item=next(i for i in canvas.find_withtag("legend") if l in canvas.gettags(i))
            x1,y1,x2,y2=canvas.bbox(item)
            return (x1+x2)//2,(y1+y2)//2
        x,y=legend()
        def click():
            canvas.event_generate("<ButtonPress-1>",x=x,y=y)
            canvas.event_generate("<ButtonRelease-1>",x=x,y=y)
        self.assertEqual(t.call("sx_get_sel_line",p),"")
        self.root.after(70,click)
        stop=self.root.after(1500,chart.cancel_pick)
        self.assertEqual(t.call("sx_select_line",v),l)
        self.root.after_cancel(stop)
        self.assertEqual(t.call("sx_get_sel_line",p),"")
        click()
        self.assertEqual(t.call("sx_get_sel_line",p),l)
        t.call("sx_wv_dsel",v)
        self.assertEqual(t.call("sx_get_sel_line",p),"")
        x,y=legend()
        box,_=chart.hits[v][dest]
        tx,ty=int((box[0]+box[2])/2),int((box[1]+box[3])/2)
        canvas.event_generate("<ButtonPress-1>",x=x,y=y)
        canvas.event_generate("<B1-Motion>",x=tx,y=ty)
        canvas.event_generate("<ButtonRelease-1>",x=tx,y=ty)
        self.root.update()
        self.assertEqual(chart.panels[p].lines,[])
        self.assertEqual(chart.panels[dest].lines,[l,b])
        self.assertEqual(t.call("sx_get_panel_of_line",l),dest)
        self.assertIn("250M",t.call("sx_query_gmeas",metric))
        chart.transfer(l,p,True)
        self.assertEqual(len(chart.panels[p].lines),2)
        self.assertEqual(len(chart.measures),2)
        self.assertEqual(self.errors,[])

    def test_detached_chart_gestures_and_shared_cursor(self):
        engine=Interpreter(self.v)
        t,chart=engine.tk,engine.charts
        f=t.call("sx_open_sim_file_read",str(REF/"clock.raw"))
        f2=t.call("sx_open_sim_file_read",str(REF/"ramp.raw"))
        a,b=t.call("sx_first_wave",f),t.call("sx_first_wave",f2)
        v=t.call("sx_current_wv")
        p=t.call("sx_new_panel","linear","1:1")
        t.call("sx_append_line",p,a)
        q=t.call("sx_new_wv")
        r=t.call("sx_new_panel","linear","1:1")
        t.call("sx_append_line",r,b)
        chart.link_all(v,"Bias")
        chart.detach(q)
        chart.current(v)
        self.root.update()
        self.assertNotEqual(chart.views[q].canvas.winfo_toplevel(),chart.window)
        self.assertTrue(chart.views[q].canvas.find_withtag("trace"))
        canvas=chart.views[v].canvas
        box,_=chart.hits[v][p]
        mid=round((box[1]+box[3])/2)
        lo,hi=round(box[0]+(box[2]-box[0])*.25),round(box[0]+(box[2]-box[0])*.75)
        canvas.event_generate("<Shift-ButtonPress-1>",x=lo,y=mid)
        canvas.event_generate("<B1-Motion>",x=hi,y=mid)
        canvas.event_generate("<ButtonRelease-1>",x=hi,y=mid)
        self.root.update()
        self.assertEqual(chart.panels[p].limits["x"], chart.panels[r].limits["x"])
        left,right=chart.panels[r].limits["x"]
        self.assertAlmostEqual(left,5e-9,delta=3e-11)
        self.assertAlmostEqual(right,13e-9,delta=3e-11)
        marker=t.call("sx_add_cursor",p,"8n")
        self.root.update()
        xa=chart.axis_maps[r][0]
        window=chart.views[q].canvas
        y=round(sum(chart.hits[q][r][0][1::2])/2)
        window.event_generate("<ButtonPress-1>",x=round(xa.pixel(8e-9)),y=y)
        window.event_generate("<B1-Motion>",x=round(xa.pixel(9e-9)),y=y)
        window.event_generate("<ButtonRelease-1>",x=round(xa.pixel(9e-9)),y=y)
        self.root.update()
        self.assertAlmostEqual(chart.cursors[marker].x,9e-9,delta=3e-11)
        for key in (v,q):
            self.assertTrue(chart.views[key].canvas.find_withtag("cursor"))
        chart.dock(q)
        self.root.update()
        self.assertIsNone(chart.views[q].floating)
        self.assertEqual(chart.views[q].canvas.winfo_toplevel(),chart.window)
        with tempfile.TemporaryDirectory() as tmp:
            sx=Path(tmp)/"linked.sx"
            t.call("sx_save_session",str(sx),"-relpath")
            t.call("sx_load_session",str(sx))
            self.assertEqual([view.group for view in chart.views.values()],["Bias","Bias"])
        self.root.update()
        self.assertEqual(self.errors,[])


if __name__ == "__main__":
    unittest.main()
