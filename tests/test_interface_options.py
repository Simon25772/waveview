from contextlib import chdir
from pathlib import Path
import tempfile
import tkinter as tk
import sys
import unittest

REF=Path(__file__).resolve().parent/'reference'
sys.path.insert(0,str(REF.parents[1]/'Waveform Studio.app/Contents/Resources'))
from waveview import Viewer
from batch_tcl import Interpreter


class InterfaceTests(unittest.TestCase):
    def test_original_preference_and_bindings(self):
        root=tk.Tk()
        try:
            v=Viewer(root)
            e=Interpreter(v)
            lines=[]
            e.tk.createcommand('report_line',lines.append)
            e.tk.eval('proc puts {s} {report_line $s}')
            # Use a private configuration regardless of local desktop preferences.
            from interface_options import CHOICES,DEFAULT_KEYS
            v.options.values={k:a[0] for k,a in CHOICES.items()}
            v.options.keys=DEFAULT_KEYS.copy()
            with tempfile.TemporaryDirectory() as tmp,chdir(tmp):
                e.tk.eval((REF/'preferences.tcl').read_text().removesuffix('exit\n'))
            self.assertEqual(lines,(REF/'preferences.expected').read_text().splitlines())
            e.tk.eval('sx_bindkey KEY-F6 {set ::pressed yes} -down -waveform')
            v.canvas.focus_force()
            root.update()
            v.canvas.event_generate('<KeyPress-F6>')
            root.update()
            self.assertEqual(e.tk.eval('set ::pressed'),'yes')
        finally:root.destroy()
