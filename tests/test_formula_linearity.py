"""Power, compression, stability margins and harmonics against recorded native results."""
import math
from pathlib import Path
import subprocess
import sys
import unittest

ROOT=Path(__file__).resolve().parents[1]
RES=ROOT/"Waveform Studio.app/Contents/Resources"
REF=ROOT/"tests/reference"
sys.path.insert(0,str(RES))
from equation_builder import evaluate,indexed_sources
from spice_import import read_raw
from waveview import Dataset,Signal


class PowerEquations(unittest.TestCase):
    def test_native_scalar_and_wave_results(self):
        run=subprocess.run([sys.executable,"-B",str(RES/"waveview.py"),"-ace_no_gui","power_equations.tcl"],
                           cwd=REF,text=True,capture_output=True,timeout=30)
        self.assertEqual(run.returncode,0,run.stderr)
        expected=(REF/"power_equations.expected").read_text().splitlines()
        self.assertEqual(len(expected),60)
        self.assertEqual(len(run.stdout.splitlines()),len(expected))
        for a,b in zip(run.stdout.splitlines(),expected):
            tag,expr,vals=a.split("\t")
            record,label,native=b.split("\t")
            with self.subTest(expr=expr):
                self.assertEqual((tag,expr),(record,label))
                first=[float(v) for v in vals.split(",")]
                second=[float(v) for v in native.split(",")]
                self.assertEqual(len(first),len(second))
                for v,w in zip(first,second):
                    self.assertTrue(math.isclose(v,w,rel_tol=2e-11,abs_tol=2e-13),(v,w))

    def test_dac_sampling_reference(self):
        run=subprocess.run([sys.executable,"-B",str(RES/"waveview.py"),"-ace_no_gui","dac_linearity.tcl"],
                           cwd=REF,text=True,capture_output=True,timeout=30)
        self.assertEqual(run.returncode,0,run.stderr)
        expected=(REF/"dac_linearity.expected").read_text().splitlines()
        self.assertEqual(len(expected),42)
        self.assertEqual(len(expected),len(run.stdout.splitlines()))
        for ours,theirs in zip(run.stdout.splitlines(),expected):
            _,expr,coords=ours.split("\t");_,name,points=theirs.split("\t")
            with self.subTest(expr=expr):
                self.assertEqual(name,expr)
                for a,b in zip(map(float,coords.split(",")),map(float,points.split(",")),strict=True):
                    self.assertTrue(math.isclose(a,b,rel_tol=1e-9,abs_tol=1e-12),(a,b))

    def test_dac_fitted_slope_negative_and_saturated(self):
        d=Dataset([Signal("a",[0,1,2,3,4],[8.,6.5,4.,3.,0.]),
                   Signal("flat",[0,1,2,3,4],[2.]*5)],0,4,"ns")
        result=evaluate("dnl(a,1n,method=end,unit=lsb,npts=5)",d)
        self.assertEqual(result.axis_unit,"amplitude")
        self.assertEqual(result.time,[0.,3.,4.,6.5])
        self.assertEqual(result.values,[.5,-.5,.25,-.25])
        static=evaluate("inl(flat,1n,method=fit,unit=abs,npts=4)",d)
        self.assertEqual(static.values,[0.,0.,0.])
        for e in ("inl(flat,1n,unit=lsb)","inl(a,0)","inl(a,1n,npts=1)","dnl(a,'2n')"):
            with self.subTest(expr=e),self.assertRaises(ValueError):evaluate(e,d)

    def test_complex_base_names_and_qualified_names(self):
        ac=read_raw(REF/"linear_complex.raw")[0][1]
        out=evaluate("imag(v(loop))",ac)
        component=next(s for s in ac.signals if s.name=="v(loop) · Im")
        self.assertEqual(out.values,component.values)
        other=Dataset([Signal("dummy",[0,1],[0.,1.])],0,1,"Hz")
        expr="phase_m('0|v(loop)')"
        self.assertAlmostEqual(evaluate(expr,other,indexed_sources(expr,[ac,other])),43+1/3)
        self.assertAlmostEqual(evaluate("gain_m(@{v(loop)})",ac),20*math.log10(2))

    def test_disjoint_noise_power_and_invalid_inputs(self):
        d=read_raw(REF/"linear_real.raw")[0][1]
        scale=1e200
        q=Dataset([Signal("Q",[1,2,3],[scale,2*scale,3*scale])],1,3,"Hz")
        self.assertAlmostEqual(evaluate("snr_f(Q,1,2,1,3)",q),10*math.log10(5/9))
        for expr in ("dBCP(v(p),1,-1,input)","dBCP(v(p),40,5,input)","ipn(v(p),v(h),1,2,input)",
                     "ipn(v(p),v(h),3,1,input)","ipn(v(p),v(h),3.2,4,input)",
                     "snr_f(v(n),1,2,1,2)","gain_m(v(n))","get_harmonic_freq(v(n),10)"):
            with self.subTest(expr=expr),self.assertRaises(ValueError):evaluate(expr,d)


if __name__=="__main__":unittest.main()
