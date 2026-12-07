"""Native S-2021.09 equation outputs and cross-domain regression cases."""
import math
import subprocess
from pathlib import Path
import sys
import unittest

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"Waveform Studio.app/Contents/Resources"))
from equation_builder import evaluate
from spice_import import read_raw
from waveview import Dataset, Signal


class FormulaDspTests(unittest.TestCase):
    def setUp(self):
        self.data=read_raw(ROOT/"tests/reference/dsp.raw")[0][1]

    def compare(self,actual,expected,min_tol=1e-22):
        self.assertEqual(len(actual),len(expected))
        # Match roundoff near zero against the scale of that particular axis.
        floor=max(map(abs,expected),default=0)*2e-13+min_tol
        for a,b in zip(actual,expected):
            self.assertTrue(math.isclose(a,b,rel_tol=5e-10,abs_tol=floor),(a,b))

    def test_native_equation_results(self):
        lines=(ROOT/"tests/reference/dsp.expected").read_text().splitlines()
        self.assertEqual(len(lines),62)
        for line in lines:
            kind,expr,raw=line.split("\t")
            with self.subTest(expr=expr):
                result=evaluate(expr,self.data)
                ref=list(map(float,raw.split(",")))
                if kind=="S":
                    self.compare([result],ref)
                else:
                    scale=1e-9 if result.axis_unit=="ns" else 1.
                    self.compare([v*scale for v in result.time],ref[::2])
                    self.compare(result.values,ref[1::2],1e-14 if "fft(" in expr else 1e-22)

    def test_native_results_via_local_tcl_cli(self):
        reference=ROOT/"tests/reference"
        run=subprocess.run([sys.executable,"-B",str(ROOT/"Waveform Studio.app/Contents/Resources/waveview.py"),
                            "-ace_no_gui",str(reference/"dsp.tcl")],cwd=reference,
                           capture_output=True,text=True,timeout=30)
        self.assertEqual(run.returncode,0,run.stderr)
        expected=(reference/"dsp.expected").read_text().splitlines()
        actual=run.stdout.splitlines()
        self.assertEqual(len(actual),len(expected))
        for got,ref in zip(actual,expected):
            kind,expr,values=got.split("\t")
            refkind,refexpr,refvalues=ref.split("\t")
            with self.subTest(expr=expr):
                self.assertEqual((kind,expr),(refkind,refexpr))
                a=list(map(float,values.split(",")))
                b=list(map(float,refvalues.split(",")))
                if kind=="S":
                    self.compare(a,b)
                else:
                    self.compare(a[::2],b[::2])
                    self.compare(a[1::2],b[1::2],1e-14 if "fft(" in expr else 1e-22)

    def test_frequency_axis_survives_components_and_named_intermediates(self):
        n=16
        self.data=Dataset([Signal("a",list(range(n+1)),
                                  [math.sin(2*math.pi*3*i/n) for i in range(n+1)])],0,n,"ns")
        result=evaluate("F=fft(a,0,16n,16)",self.data)
        self.assertEqual((result.kind,result.axis_unit),("complex","Hz"))
        self.assertAlmostEqual(result.values[3].imag,-1)
        self.data.signals.append(result)
        self.assertAlmostEqual(evaluate("x_at_ymax(mag(F))",self.data),187.5e6)
        self.assertEqual(evaluate("xval(real(F))",self.data).values,result.time)
        with self.assertRaisesRegex(ValueError,"单位"):
            evaluate("real(F)+a",self.data)

    def test_invalid_data_and_parameters(self):
        a=self.data.signals[0]
        a.values[1]=math.nan
        for expr in ("fft(v(p),0,8n,2)","risetime(v(p),1,5)","risetrig(v(p),3,0)",
                     "histo(v(p),0)","fft(v(hp),0,8n,5)","histo(v(lp),3,1,1)",
                     "fft(v(hp),0,8n,8,unrecognized)","dutycycle(v(hp),50,0)"):
            with self.subTest(expr=expr), self.assertRaises(ValueError):
                evaluate(expr,self.data)
        self.assertGreater(evaluate("risetrig(clip(v(p),3n,22n),3,1)",self.data),9e-9)


if __name__=="__main__":
    unittest.main()
