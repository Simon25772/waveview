from contextlib import chdir
from pathlib import Path
import subprocess
import sys
import tkinter as tk
import unittest

REF=Path(__file__).resolve().parent/'reference'
APP=REF.parents[1]/'Waveform Studio.app/Contents/Resources'
sys.path.insert(0,str(APP))
from batch_tcl import Interpreter
from waveview import Viewer


class EyeCommandTests(unittest.TestCase):
    def test_twophase_ensemble_against_original(self):
        result=subprocess.run([sys.executable,'-B',str(APP/'waveview.py'),'-ace_no_gui',str(REF/'eye.tcl')],cwd=REF,
                              capture_output=True,text=True,timeout=30)
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertEqual(result.stdout.splitlines(),(REF/'eye.expected').read_text().splitlines())

    def test_native_panel_and_voltage_margin_cursors(self):
        root=tk.Tk()
        try:
            viewer=Viewer(root)
            e=Interpreter(viewer)
            output=[]
            e.tk.createcommand('collect_eye_result',output.append)
            e.tk.eval('proc puts {v} {collect_eye_result $v}')
            with chdir(REF):e.tk.eval((REF/'eye_gui.tcl').read_text().removesuffix('exit\n'))
            self.assertEqual(output,(REF/'eye_gui.expected').read_text().splitlines())
            root.update()
            view=e.charts.views[e.charts.active]
            self.assertTrue(view.canvas.find_withtag('trace'))
            scope=viewer.eye_workbench()
            self.assertTrue(scope.winfo_exists())
        finally:root.destroy()
