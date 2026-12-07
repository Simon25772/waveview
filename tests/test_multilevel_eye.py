from pathlib import Path
import csv
import math
import sys
import tempfile
import tkinter as tk
import unittest
from unittest.mock import patch

TEST=Path(__file__).resolve().parent
FIX=TEST/"fixtures"
RES=TEST.parent/"Waveform Studio.app/Contents/Resources"
sys.path.insert(0,str(RES))
from batch_tcl import Interpreter
from file_input import load_plots
from pam4_eye import analyze,export,reference_symbol
from stateye import Matrix
from waveview import Signal,Viewer


class PAMEyeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data=load_plots(FIX/"pam-link.tr0")[0][1]
        cls.signals={s.name:s for s in cls.data.signals}

    def test_hspice_receiver_errors_and_three_openings(self):
        r=analyze(self.signals["v(rx)"],1e-9,reference=self.signals["v(code)"])
        i=r["index"]
        self.assertEqual((r["count"],r["compared"][i],r["bit_errors"][i],r["symbol_errors"][i]),(64,64,2,2))
        self.assertEqual([e.errors for e in r["eyes"]],[2,1,1])
        self.assertEqual([round(e.width,3) for e in r["eyes"]],[.842,.898,.873])
        self.assertEqual([round(e.height,3) for e in r["eyes"]],[.257,.297,.337])
        self.assertEqual([e.reference_height for e in r["eyes"]],[0,0,0])
        self.assertTrue(all(sum(column)==64 for column in r["density"]))
        self.assertLess(r["bit_errors"][i],max(r["bit_errors"]))
        self.assertEqual(sum(r["population"]),64)
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/"eye.csv";export(path,r,"s")
            with path.open() as file:rows=list(csv.reader(file))
            self.assertIn(["phase_UI","amplitude_midpoint","count"],rows)
            self.assertEqual(sum(int(row[-1]) for row in rows[-65*96:]),65*64)

    def test_unlabeled_reference_and_independent_centers(self):
        raw=self.signals["v(rx)"]
        widths=analyze(raw,1e-9,timing="width")
        self.assertEqual(sum(widths["compared"]),0)
        self.assertTrue(all(e.reference_height is None for e in widths["eyes"]))
        self.assertGreater(len({e.phase for e in widths["eyes"]}),1)
        self.assertEqual(reference_symbol(Signal("bits",[0,1],["01","xz"],"bus"),1),None)
        with self.assertRaisesRegex(ValueError,"递增"):
            analyze(raw,1e-9,levels=(0,1,1,3))
        with self.assertRaisesRegex(ValueError,"四"):
            analyze(Signal("two",[0,1,2,3,4,5],[0,1,0,1,0,1]),1)
        missing=Signal("gap",raw.time,[math.nan if 9e-9<=t<=10e-9 else y for t,y in zip(raw.time,raw.values)])
        data=analyze(missing,1e-9)
        self.assertLess(sum(data["density"][data["index"]]),64)

    def test_density_measurement_against_native_two_channels(self):
        for stem,expected in (("stateye-link",.445790),("stateye-loaded",.591995)):
            with self.subTest(stem=stem):
                path=FIX/(stem+".dat.gz")
                engine=Interpreter(argument=str(path))
                self.assertEqual(engine.tk.call("info","commands","sx_measure_stateye"),("sx_measure_stateye",))
                f=engine.sources.open(str(path))
                w=engine.find(f,"stateye-2")
                source=[engine.files[k].data for k in engine.sources.group(w)]
                m=Matrix.from_runs(source,"stateye-2")
                self.assertEqual((len(m.time),len(m.voltage)),(400,200))
                g=m.middle_gap()
                self.assertAlmostEqual(g[0],expected,delta=2e-6)
                self.assertIsNotNone(m.ber)
                result=engine.tk.call("sx_measure_stateye",w,"type=ddr4","subtype=VIHL_AC","vref=.22","vac=.02")
                self.assertAlmostEqual(float(result.partition("VIHL_AC=")[2]),expected,delta=2e-6)
                records=[]
                engine.tk.createcommand("capture_stateye",records.append)
                engine.tk.eval("proc puts {msg} {capture_stateye $msg}")
                engine.source(TEST/"reference"/"stateye_metrics.tcl")
                self.assertEqual(records,(TEST/"reference"/(stem+".expected")).read_text().splitlines())
                with self.assertRaises(tk.TclError):
                    engine.tk.call("sx_measure_stateye",w,"type=pam4")
                with self.assertRaises(tk.TclError):
                    engine.tk.call("sx_measure_stateye",w,"type=ddr4","subtype=VIHL_AC","zero=.05")
                with self.assertRaisesRegex(ValueError,"概率"):
                    m.middle_gap(1)

    def test_gui_main_menu_curves_and_matrix_selection(self):
        try:root=tk.Tk()
        except tk.TclError as exc:self.skipTest(str(exc))
        self.addCleanup(root.destroy)
        errors=[]
        root.report_callback_exception=lambda *args:errors.append(args)
        viewer=Viewer(root)
        viewer.open_path(FIX/"pam-link.tr0")
        root.update()
        menu=root.nametowidget(root.cget("menu"))
        analysis=menu.nametowidget(menu.entrycget("分析","menu"))
        import pam4_window,stateye_window
        boxes=[]
        def keep_pam(v):
            w=pam4_window.PAMWindow(v);boxes.append(w);return w
        with patch("pam4_window.open_pam4",side_effect=keep_pam):
            analysis.invoke("PAM4 眼图与误码统计…")
        pam=boxes[-1]
        for key,name in (("signal","v(rx)"),("ref","v(code)")):
            pam.controls[key].set(next(k for k,s in pam.names.items() if s.name==name))
        pam.controls["ui"].set("1n")
        self.assertIsNotNone(pam.run())
        root.update();self.assertEqual(len(pam.table.get_children()),3)
        self.assertTrue(pam.canvas.find_withtag("density"));self.assertTrue(pam.canvas.find_withtag("opening"))
        pam.mode.set("错码率随相位");pam.draw()
        self.assertTrue(pam.canvas.find_withtag("error_curve"));self.assertIn("2/128",pam.status.get())
        viewer.open_path(FIX/"stateye-link.dat.gz")
        def keep_stat(v):
            w=stateye_window.StatWindow(v);boxes.append(w);return w
        with patch("stateye_window.open_stateye",side_effect=keep_stat):
            analysis.invoke("StatEye 概率矩阵…")
        grid=boxes[-1];root.update()
        self.assertTrue(grid.canvas.find_withtag("stat_density"))
        grid.canvas.event_generate("<Button-1>",x=160,y=110)
        self.assertIn("BER",grid.status.get())
        grid.mode.set("水平 BER 切片");grid.draw()
        self.assertTrue(grid.canvas.find_withtag("ber_slice"))
        self.assertEqual(errors,[])
