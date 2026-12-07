"""Numerical, signal-state and interchange regression tests."""
import math
from pathlib import Path
import random
import struct
import sys
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1] / "Waveform Studio.app/Contents/Resources"))
from analysis_tools import sample
from processing_tools import adc, combine, dac, extract, read_mat, reduce_signal, shift, smooth, write_m, write_mat
from waveview import Dataset, Signal


class ProcessingTests(unittest.TestCase):
    def test_quantization_saturation_unknown_and_noninteger_grid(self):
        s=Signal("a",[0,1,2,3,4],[-1.,0.,.5,1.,math.nan])
        q=adc(s,(0,4),2,0,1,.5)
        self.assertEqual(q.values,["00","00","00","01","10","11","11","xx","xx"])
        self.assertEqual(adc(s,(0,.3),2,0,1,.1).time[-1],.3)
        self.assertEqual(adc(s,(5,5),4,0,1,1).values,["xxxx"])

    def test_concat_extract_and_resampled_dac(self):
        a=Signal("a",[1,2,4],["1","z","0"],"digital")
        b=Signal("b",[0,2,3],["0z","x1","11"],"bus")
        bus=combine([a,b],(0,4))
        self.assertEqual(bus.values,["x0z","10z","zx1","z11","011"])
        self.assertEqual(extract(bus,1,0).values,["0z","0z","x1","11","11"])
        self.assertEqual(extract(bus,2,2).values,["x","1","z","z","0"])
        result=dac(b,(0,4),2,-1,2)
        self.assertTrue(math.isnan(sample(result,3)))
        self.assertEqual(sample(result,4),5)
        held=dac(b,(0,5),2,-1)
        self.assertEqual(sample(held,4.999),5)
        self.assertTrue(math.isnan(sample(held,2.999)))

    def test_center_smoothing_and_shift(self):
        s=Signal("s",list(range(6)),[0.,2.,4.,math.nan,10.,12.])
        avg=smooth(s,3)
        self.assertEqual(avg.values[:3],[1.,2.,3.])
        self.assertTrue(math.isnan(avg.values[3]))
        self.assertEqual(avg.values[4:],[11.,11.])
        moved=shift(s,-3,2)
        self.assertEqual(moved.time,list(range(-3,3)))
        self.assertEqual(moved.values[0],2)

    def test_epsilon_reconstruction_and_jumps(self):
        rng=random.Random(23)
        ts=[.01*i for i in range(700)]
        ys=[math.sin(t)+rng.uniform(-.01,.01) for t in ts]
        ys[53]=math.nan
        s=Signal("a",ts,ys)
        r=reduce_signal(s,.04)
        self.assertLess(len(r.time),100)
        for x,y in zip(ts,ys):
            v=sample(r,x)
            if math.isfinite(y):
                self.assertLessEqual(abs(v-y),.04+1e-12)
            else:
                self.assertTrue(math.isnan(v))
        s=Signal("step",[0,1,1,2],[0,0,1,1])
        r=reduce_signal(s,.01)
        self.assertEqual(r.time,s.time)
        self.assertEqual(r.values,s.values)

    def test_native_mat_and_m_script(self):
        with TemporaryDirectory() as d:
            data=Dataset([Signal("V(out)",[0.,1.],[1.,math.nan]),
                          Signal("bus\nquit",[0,2],["1z0","xx1"],"bus")],0,4,"ns")
            mat=Path(d)/"wave.mat"; m=mat.with_suffix(".m")
            write_mat(mat,data,data.signals)
            got=read_mat(mat)[0][1]
            self.assertEqual((got.start,got.end,got.unit),(0,4,"ns"))
            self.assertTrue(math.isnan(got.signals[0].values[1]))
            self.assertEqual(got.signals[1],data.signals[1])
            write_m(m,data,data.signals)
            self.assertNotIn("\nquit",m.read_text())
            self.assertIn("s1_V_out_ = [",m.read_text())

    def test_external_big_endian_int16_matrix(self):
        with TemporaryDirectory() as d:
            p=Path(d)/"big.mat"
            p.write_bytes(struct.pack(">5i",1030,3,2,0,2)+b"Q\0"+struct.pack(">6h",1,2,3,-2,0,2))
            s=read_mat(p)[0][1].signals[0]
            self.assertEqual(s.time,[1,2,3])
            self.assertEqual(s.values,[-2,0,2])
            p.write_bytes(p.read_bytes()[:-1])
            with self.assertRaises(ValueError):
                read_mat(p)
if __name__=="__main__":
    unittest.main()
