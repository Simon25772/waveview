"""Original ACE ADC, FFT, bus/logic conversion and coherent calculator results."""
import math
from pathlib import Path
import subprocess
import sys
import unittest

ROOT=Path(__file__).resolve().parents[1]
RES=ROOT/"Waveform Studio.app/Contents/Resources"
sys.path.insert(0,str(RES))
from equation_builder import evaluate
from spice_import import read_raw


class Converters(unittest.TestCase):
    def test_native_ace_and_equation_fixtures(self):
        ref=ROOT/"tests/reference"
        for name,count in (("converters",30),("adc_harmonics",10)):
            run=subprocess.run([sys.executable,"-B",str(RES/"waveview.py"),"-ace_no_gui",str(ref/(name+".tcl"))],
                               cwd=ref,capture_output=True,text=True,timeout=30)
            self.assertEqual(run.returncode,0,run.stderr)
            lines=(ref/(name+".expected")).read_text().splitlines()
            self.assertEqual(len(lines),count)
            self.assertEqual(len(run.stdout.splitlines()),count)
            for fst,snd in zip(run.stdout.splitlines(),lines):
                kind,label,raw=fst.split("\t")
                typ,other,expected=snd.split("\t")
                with self.subTest(case=label):
                    self.assertEqual((kind,label),(typ,other))
                    a,b=raw.split(","),expected.split(",")
                    self.assertEqual(len(a),len(b))
                    bitwise=label.startswith("a2d") or label in ("sampled2","multievent","threshold","unknown","unknown_sampled")
                    for i,(x,y) in enumerate(zip(a,b)):
                        if bitwise and i%2:
                            self.assertEqual(x,y)
                        else:
                            tol=1e-14 if label.startswith("fft") else 1e-22
                            self.assertTrue(math.isclose(float(x),float(y),rel_tol=2e-9,abs_tol=tol),(i,x,y))

    def test_noncoherent_and_invalid_conversions(self):
        d=read_raw(ROOT/"tests/reference/adc.raw")[0][1]
        for expr in ("snr(v(a),0,128u,128,40000)","thd(v(a),0,128u,128,39062.5,500000,hann)",
                     "a2d(v(a),1,1,3)","d2a(v(a),0,1)"):
            with self.subTest(expr=expr),self.assertRaises(ValueError):
                evaluate(expr,d)


if __name__=="__main__": unittest.main()
