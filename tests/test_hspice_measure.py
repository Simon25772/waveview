"""Independent HSPICE S-2021.09-SP1 .mt0 results from our own retained circuit."""
import math
from pathlib import Path
import sys
import unittest

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"Waveform Studio.app/Contents/Resources"))
from hspice_import import read_hspice
from hspice_measure import evaluate_cards,parse_cards
from simulation_formats import read_measure
from waveview import Dataset,Signal
from frequency_metrics import bode_margins,two_port


class MeasureTests(unittest.TestCase):
    def test_native_oracle(self):
        deck=ROOT/"tests/fixtures/measure_delay.sp"
        cards=parse_cards(deck.read_text())
        runs=read_hspice(deck.with_suffix(".tr0"))
        rows=evaluate_cards(cards,runs)
        expected={s.name:s.values[0] for s in read_measure(deck.with_suffix(".mt0"))[0][1].signals}
        self.assertEqual(len(rows),17)
        for _,_,name,value,_,status in rows:
            self.assertEqual(status,"完成",name)
            self.assertTrue(math.isclose(value,expected[name],rel_tol=1e-8,abs_tol=1e-20),(name,value,expected[name]))

    def test_differential_comparison_ac_scaling_and_failure(self):
        s=Dataset([Signal('x',[0,1,2],[0,2,3]),Signal('y',[0,1,2],[2,1,0])],0,2,'ns')
        text=""".meas tran crossing when v(x)=v(y) rise=1
.meas tran delta find v(x,y) at=1n
.meas tran noedge when v(x)=99 rise=last
.meas tran invalid param='noedge * 2'
.meas tran reject avg v(x) bogus=123"""
        rows=evaluate_cards(parse_cards(text),[("data",s)])
        self.assertAlmostEqual(rows[0][3],2e-9/3)
        self.assertEqual(rows[1][3],1)
        self.assertTrue(all(row[3] is None for row in rows[2:]))
        s=Dataset([Signal("v(out) · 幅值",[1.,2.,3.],[2.,1.,.5]),
                   Signal("v(out) · 相位 °",[1.,2.,3.],[-80.,-110.,-140.])],1,3,"MHz")
        rows=evaluate_cards(parse_cards("""
.meas ac ugf when vdb(out)=0 fall=1
.meas ac phase find vp(out) at=ugf
.meas ac pm param='180 + phase'
.meas tran wrong max v(out)
"""),[("sweep",s)])
        self.assertEqual([row[3] for row in rows],[2e6,-110.,70.,None])

    def test_three_pole_loop_and_matched_attenuator(self):
        freq=[10**(1+i/100) for i in range(401)]
        loop=[math.sqrt(8)/(1+1j*f/1000)**3 for f in freq]
        rows=bode_margins(freq,loop)
        self.assertEqual([row[0] for row in rows],["相位裕度","增益裕度"])
        self.assertAlmostEqual(rows[0][1],1000.,places=5)
        self.assertAlmostEqual(rows[0][2],45.,places=6)
        self.assertLess(abs(rows[1][2]-20*math.log10(math.sqrt(8))),.001)
        result={label:value for label,value,_ in two_port(0j,.5+0j,.5+0j,0j)}
        self.assertEqual(result["输入 VSWR"],1.)
        self.assertEqual(result["Rollett K"],2.125)
        self.assertEqual(result["μ 源端"],4.)
        self.assertEqual(result["|Δ|"],.25)
        self.assertAlmostEqual(result["最大可用增益 MAG"],-6.020599913,places=8)
        self.assertTrue(math.isinf(result["输入回波损耗"]))

if __name__=="__main__":
    unittest.main()
