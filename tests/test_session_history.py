from contextlib import chdir
from pathlib import Path
import shutil
import tempfile
import tkinter as tk
import unittest
import sys
REF=Path(__file__).resolve().parent/'reference'
sys.path.insert(0,str(REF.parents[1]/'Waveform Studio.app/Contents/Resources'))
from waveview import Viewer
from batch_tcl import Interpreter


class HistoryTests(unittest.TestCase):
    def test_source_view_roundtrip(self):
        source_root=tk.Tk()
        target_root=None
        try:
            with tempfile.TemporaryDirectory() as tmp:
                # Include Tcl special characters in a real file name.
                path=Path(tmp)/'weird $a [abc] {open}.raw'
                shutil.copyfile(REF/'ramp.raw',path)
                v=Viewer(source_root)
                v.open_path(path)
                v.cursors=[.75e-9,2.5e-9]
                v.left,v.right=.5e-9,2.5e-9
                v.selected={1}
                v.draw()
                source_root.update()
                record=Path(tmp)/'desktop.tcl'
                v.journal.save(record)
                target_root=tk.Tk()
                dest=Viewer(target_root)
                inst=Interpreter(dest)
                with dest.journal.mute():inst.source(record)
                self.assertEqual(dest.cursors,v.cursors)
                self.assertEqual(dest.selected,{1})
                self.assertEqual((dest.left,dest.right),(v.left,v.right))
                self.assertEqual(dest.data.signals[1].name,'v(out)')
                inst.tk.eval('sx_log {set recorded yes}')
                self.assertIn('set recorded yes',dest.journal.lines)
        finally:
            if target_root:target_root.destroy()
            source_root.destroy()

    def test_reference_cross_file_and_user_functions(self):
        with chdir(REF):
            i=Interpreter()
            result=[]
            i.tk.createcommand('wvs_collect',result.append)
            i.tk.eval('proc puts {txt} {wvs_collect $txt}')
            for name in ('user_function','crossgrid'):
                result.clear()
                i.tk.eval((REF/(name+'.tcl')).read_text().removesuffix('exit\n'))
                expected=(REF/(name+'.expected')).read_text().splitlines()
                if name=='crossgrid':
                    self.assertEqual(len(result),len(expected))
                    for a,b in zip(result,expected):
                        label,values=a.rsplit(' ',1)
                        ref,nums=b.rsplit(' ',1)
                        self.assertEqual(label,ref)
                        for pair1,pair2 in zip(values.split(','),nums.split(','),strict=True):
                            for x,y in zip(pair1.split('/'),pair2.split('/')):
                                self.assertAlmostEqual(float(x),float(y),delta=max(1e-19,abs(float(y))*3e-6))
                else:self.assertEqual(result,expected)
            i.equation_library.load_text('Offset = 0.3\nF(x,k) = x*k+Offset\nG(x) = F(x,2)')
            self.assertAlmostEqual(float(i.tk.eval('sx_equation {G(1.5)}')),3.3)
            i.tk.eval('proc sign_peak {s} {sx_meas_max $s}; sx_create_function smax -proc sign_peak -arguments {{s signal|analog}} -returntype scalar')
            self.assertAlmostEqual(float(i.tk.eval("sx_equation {smax('1|v(t)'*2)}")),14.)
            i.equation_library.load_text('F(x) = F(x)')
            with self.assertRaisesRegex(tk.TclError,'循环'):
                i.tk.eval('sx_equation {F(1)}')
