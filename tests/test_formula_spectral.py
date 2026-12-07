"""Spectrum, inverse transforms and Welch's method, including complex baseband data."""
import cmath
import math
from pathlib import Path
import random
import subprocess
import sys
import unittest

ROOT=Path(__file__).resolve().parents[1]
RES=ROOT/"Waveform Studio.app/Contents/Resources"
sys.path.insert(0,str(RES))
from equation_builder import evaluate
from formula_spectral import discrete_fourier
from spice_import import read_raw
from waveview import Dataset,Signal


class SpectralTests(unittest.TestCase):
    def test_original_waveforms_through_cli(self):
        ref=ROOT/"tests/reference"
        run=subprocess.run([sys.executable,"-B",str(RES/"waveview.py"),"-ace_no_gui",str(ref/"spectral.tcl")],
                           cwd=ref,capture_output=True,text=True,timeout=30)
        self.assertEqual(run.returncode,0,run.stderr)
        expected=(ref/"spectral.expected").read_text().splitlines()
        self.assertEqual(len(expected),56)
        self.assertEqual(len(expected),len(run.stdout.splitlines()))
        for a,b in zip(run.stdout.splitlines(),expected):
            _,expr,raw=a.split("\t")
            typ,label,original=b.split("\t")
            with self.subTest(expr=expr):
                self.assertEqual(expr,label)
                x=list(map(float,raw.split(",")))
                y=list(map(float,original.split(",")))
                self.assertEqual(len(x),len(y))
                for parity in (0,1):
                    tolerance=4e-13*max(map(abs,y[parity::2]))+1e-22
                    for v,w in zip(x[parity::2],y[parity::2]):
                        # Native Kaiser windows use an approximate I0 kernel.
                        rel_tol=2e-8 if "kaiser" in expr.lower() else 4e-10
                        self.assertTrue(math.isclose(v,w,rel_tol=rel_tol,abs_tol=tolerance),(v,w))

    def test_bluestein_against_direct_dft(self):
        rng=random.Random(101)
        for n in (2,3,4,7,13,24,33,53):
            y=[complex(rng.random(),rng.random()) for _ in range(n)]
            expected=[sum(v*cmath.exp(-2j*math.pi*k*i/n) for i,v in enumerate(y)) for k in range(n)]
            discrete_fourier(y)
            for a,b in zip(y,expected): self.assertAlmostEqual(abs(a-b),0,places=10)

    def test_spectral_density_integral_and_ifft(self):
        n=256
        y=[.5+math.sin(2*math.pi*3*i/n) for i in range(n+1)]
        d=Dataset([Signal("v",list(range(n+1)),y)],0,n,"ns")
        p=evaluate("psd(v,0,256n,256,rectangle,1,256)",d)
        self.assertEqual(p.axis_unit,"Hz")
        self.assertAlmostEqual(sum(p.values)*p.time[1],.75)
        x=evaluate("ift(fft(v,0,256n,256),3906250,127)",d)
        self.assertEqual(x.axis_unit,"s")
        self.assertEqual(len(x.time),n)
        for a,b in zip(x.values,y): self.assertAlmostEqual(a,b,places=10)
        for expr in ("dft(v,0,256n,0)","psd(v,0,0,256)","fourEval(fft(v,0,256n,256),0,8n,0)"):
            with self.assertRaises(ValueError):evaluate(expr,d)


if __name__=="__main__":unittest.main()
