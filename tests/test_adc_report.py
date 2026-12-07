"""ADC acquisition, INI replay, plotted report, and actual toolbox image exports."""
import math
from pathlib import Path
import sys
import tempfile
import tkinter as tk
from tkinter import ttk
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"Waveform Studio.app/Contents/Resources"))
from adc_tools import dynamic_metrics,uniform_acquire
from adc_report import dynamic_graphs,load_setup
from analysis_tools import open_analysis
from batch_tcl import Interpreter
from waveview import Dataset,Signal,Viewer


def descendants(widget):
    for child in widget.winfo_children():
        yield child
        yield from descendants(child)


class ADCAcquisition(unittest.TestCase):
    def test_uniform_pwl_latch_and_half_open_duration(self):
        times,values=uniform_acquire(Signal("v",[0,2,3,8],[0,4,6,16]),(0,8),"us",4)
        self.assertEqual(times,[0,2,4,6])
        self.assertEqual(values,[0,4,8,12])
        bus=Signal("code",[0,3,5],["00","10","11"],"bus")
        self.assertEqual(uniform_acquire(bus,(0,8),"us",4,.5e6)[1],[0,0,2,3])
        bus.values[1]="xx"
        with self.assertRaisesRegex(ValueError,"未知"):uniform_acquire(bus,(0,8),"us",4,.5e6)
        with self.assertRaisesRegex(ValueError,"超出停止"):uniform_acquire(bus,(0,2),"us",4,1e6)

    def test_sine_fit_residual_and_nyquist_power(self):
        n,k=128,9
        t=list(range(n))
        y=[1.7+math.cos(math.tau*k*i/n+.3)+.01*(-1)**i for i in t]
        spectra=[]
        rows,_=dynamic_metrics(t,y,"us",3,k,spectra)
        graphs=dynamic_graphs(t,y,"us",spectra[0],rows)
        error=graphs["采样误差"][1][0][2]
        self.assertLess(max(abs(value-.01*(-1)**i) for i,value in enumerate(error)),1e-13)
        powers=graphs["功率谱"][1][0][2]
        self.assertEqual(powers[k],0.)
        self.assertAlmostEqual(powers[-1],-40+10*math.log10(2))


class ADCDesktop(unittest.TestCase):
    def test_ac_tcl_analysis_updates_dynamic_gui_and_bin_export(self):
        try:root=tk.Tk()
        except tk.TclError as exc:self.skipTest(str(exc))
        self.addCleanup(root.destroy)
        viewer=Viewer(root)
        engine=Interpreter(viewer)
        f=engine.tk.call("sx_open_sim_file_read",str(ROOT/"tests/reference/adc.raw"))
        w=engine.tk.call("sx_find_wave_in_file",f,"v(a)")
        vals=engine.tk.call("sx_adc_ac_noise",w,"-numpts","128","-measdata","-start","0",
                            "-fin","39062.5","-fclk","1e6","-snr","3","-thd","3","-numbits","8")
        self.assertEqual(len(vals),5)
        from adc_report import show_dashboard
        view=show_dashboard(viewer)
        self.assertEqual(tuple(view.chooser["values"]),("采样信号","采样误差","功率谱"))
        view.chooser.set("功率谱")
        view.index.set(True)
        view.draw()
        self.assertEqual(view.series()[0],"bin")
        with tempfile.TemporaryDirectory() as tmp:
            out=Path(tmp)/"spectrum.bmp"
            engine.tk.call("sx_dump_adc",str(out),"bmp")
            self.assertEqual(out.read_bytes()[:2],b"BM")
        view.open_wave()
        self.assertEqual(viewer.data.unit,"bin")
        self.assertEqual(viewer.data.signals[0].time,list(range(65)))

    def test_settings_display_and_export_via_gui_and_ace(self):
        try:root=tk.Tk()
        except tk.TclError as exc:self.skipTest(str(exc))
        self.addCleanup(root.destroy)
        viewer=Viewer(root)
        codes=[k for k in range(8) for _ in range(4)]
        sig=Signal("A%code",list(range(32)),codes)
        data=Dataset([Signal("dummy",list(range(32)),[0]*32),sig],0,31,"us")
        viewer.load(data,"ADC")
        open_analysis(viewer)
        win=viewer._analysis_window
        book=next(w for w in descendants(win) if isinstance(w,ttk.Notebook))
        tab=next(book.nametowidget(t) for t in book.tabs() if book.tab(t,"text")=="ADC")
        book.select(tab)
        selectors=[w for w in descendants(win) if isinstance(w,ttk.Combobox)]
        selectors[0].current(1)
        entries=[w for w in descendants(tab) if isinstance(w,ttk.Entry) and not isinstance(w,ttk.Combobox)]
        bits=entries[0];bits.delete(0,"end");bits.insert(0,"3")
        setup=next(w for w in descendants(tab) if isinstance(w,ttk.Menubutton))
        menu=tab.nametowidget(setup.cget("menu"))
        root.update()
        with tempfile.TemporaryDirectory() as temp:
            tmp=Path(temp)
            config=tmp/"configuration.ini"
            with patch("tkinter.filedialog.asksaveasfilename",return_value=config):menu.invoke(0)
            stored=load_setup(config)
            self.assertEqual((stored["bits"],stored["input"],stored["unit"]),("3","A%code","us"))
            selectors[0].current(0);bits.delete(0,"end");bits.insert(0,"5")
            with patch("tkinter.filedialog.askopenfilename",return_value=config):menu.invoke(1)
            self.assertEqual((selectors[0].current(),bits.get()),(1,"3"))
            next(w for w in descendants(tab) if isinstance(w,ttk.Button) and w["text"]=="结果图…").invoke()
            root.update()
            dashboard=viewer._adc_dashboard
            self.assertEqual(set(dashboard.chooser["values"]),{"采样信号","码直方图","DNL","INL"})
            dashboard.chooser.set("DNL");dashboard.chooser.event_generate("<<ComboboxSelected>>");root.update()
            self.assertTrue(dashboard.canvas.find_withtag("curve"))
            self.assertEqual(len(dashboard.canvas.find_withtag("metric")),7)
            interp=Interpreter(viewer)
            magic={"jpg":b"\xff\xd8\xff","png":b"\x89PNG","bmp":b"BM"}
            for ext,signature in magic.items():
                target=tmp/("ADC "+ext)
                result=interp.tk.call("sx_dump_adc",str(target),ext)
                self.assertEqual(result,"")
                self.assertTrue(target.read_bytes().startswith(signature))
            gui_png=tmp/"GUI.png"
            with patch("tkinter.filedialog.asksaveasfilename",return_value=gui_png):
                next(w for w in descendants(dashboard.window) if isinstance(w,ttk.Button) and w["text"]=="导出图像…").invoke()
            self.assertTrue(gui_png.read_bytes().startswith(magic["png"]))
            dashboard.open_wave()
            self.assertEqual(viewer.data.unit,"code")
            self.assertEqual(viewer.data.signals[0].values,[0.]*6)
            with self.assertRaises(tk.TclError):interp.tk.call("sx_dump_adc",str(tmp/"x"),"unknown")
            # Stored files describe inputs and survive signal reordering. A bad
            # replay must never partially change the controls.
            viewer.switch(next(i for i,r in enumerate(viewer.runs) if r[1] is data))
            config.write_text(config.read_text().replace("A%code","missing").replace("bits = 3","bits = 4"))
            with patch("tkinter.filedialog.askopenfilename",return_value=config):menu.invoke(1)
            self.assertEqual((selectors[0].current(),bits.get()),(1,"3"))


if __name__=="__main__":unittest.main()
