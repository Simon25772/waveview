"""Closed mask interiors, multi-path crossings and source-synchronous aperture timing."""
from pathlib import Path
import math
import sys
import unittest
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"Waveform Studio.app/Contents/Resources"))
from eye_mask import Mask,cycle_origins,first_hit,mask_test,parse_masks
from waveview import Signal


class EyeTests(unittest.TestCase):
    def setUp(self):
        self.box=Mask("box",[(.4,.2),(.6,.2),(.6,.8),(.4,.8),(.4,.2)],True)

    def test_interior_collinear_vertical_gaps_and_nonconvex_path(self):
        self.assertEqual(first_hit([(0,.5),(1,.5)],self.box),(.4,.5))
        self.assertEqual(first_hit([(.5,0),(.5,1)],self.box),(.5,.2))
        self.assertEqual(first_hit([(0,.2),(.5,.2)],self.box),(.4,.2))
        self.assertEqual(first_hit([(.5,.5),(.51,.51)],self.box),(.5,.5))
        self.assertIsNone(first_hit([(0,.5),(.5,math.nan),(1,.5)],self.box))
        open_line=Mask('line',[(.1,.1),(.9,.1)],False)
        self.assertIsNone(first_hit([(.3,.3),(.8,.3)],open_line))
        self.assertEqual(first_hit([(.5,.1)],open_line),(.5,.1))
        concave=Mask('u',[(0,0),(1,0),(1,1),(.75,1),(.75,.25),(.25,.25),(.25,1),(0,1),(0,0)],True)
        self.assertIsNone(first_hit([(.4,.5),(.6,.5)],concave))

    def test_mask_syntax_and_units(self):
        s='mask "custom" direct\n"a", 0.5n, 1\n"b", 1n, -1\nnewpath\n"c",0,0\n"d",0,.5\n'
        m=parse_masks(s,1e-9,0,1)
        self.assertEqual(m[0].points,[(.5,1),(1,-1)])
        self.assertFalse(m[0].closed)
        self.assertEqual(len(m),2)
        m=parse_masks('mask "t" normalized\n"1",0,.25\n"2",1,.75',1e-9,-2,2)
        self.assertEqual(m[0].points,[(0,-1),(1,1)])

    def test_all_uis_checked_even_when_preview_skips_violation(self):
        sig=Signal("data",list(range(1001)),[float(i==501) for i in range(1001)])
        cycles,missing=cycle_origins((0,1000),1,0,.5)
        rows,hits,preview=mask_test([sig],cycles,1,[self.box],.5,(0,1000),.5,missing)
        self.assertLess(len(preview),len(cycles))
        self.assertEqual((rows[0][1],rows[0][3]),("FAIL",2))
        self.assertEqual([h[1] for h in hits],[500,501])
        sig.values[501]=math.nan
        rows,_,_=mask_test([sig],cycles,1,[self.box],.5,(0,1000),.5)
        self.assertEqual((rows[0][1],rows[0][4]),("INDETERMINATE",2))

    def test_ddr_setup_and_hold_for_shifted_clock(self):
        data=Signal("DQ",list(range(7)),list("0101010"),"digital")
        clk=Signal("DQS",[0,.5,1.5,2.5,3.5,4.5,5.5],list("0101010"),"digital")
        cycles,missing=cycle_origins((0,6),1,.1,.5,clk)
        rows,hits,_=mask_test([data],cycles,1,[self.box],.5,(0,6),.5,missing)
        self.assertEqual(rows[0][1],"PASS")
        self.assertEqual(len(cycles),5)
        self.assertAlmostEqual(rows[0][6],.6)
        self.assertAlmostEqual(rows[0][7],.4)
if __name__=="__main__":unittest.main()
