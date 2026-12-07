"""Regression, row matching and quantiles for tabular and nested parametric sweeps."""
import math
import sys
import unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"Waveform Studio.app/Contents/Resources"))
from statistical_tools import regress,table_columns,sweep_columns,qq,NORMALIZE
from waveview import Dataset,Signal


class StatisticalTests(unittest.TestCase):
    def test_regression_and_normalization(self):
        x=[1,2,3,4,math.nan];y=[8,6,4,2,8]
        n,b,r,r2,adj,sensitivity=regress(x,y,NORMALIZE[1])
        self.assertEqual((n,b,r,r2,adj,sensitivity),(4,-2,-1,1,1,-1))
        self.assertIsNone(regress([1,1],[2,3],NORMALIZE[0])[1])
        self.assertIsNone(regress([1,2],[-1,1],NORMALIZE[1])[-1])
    def test_coordinate_join_and_qq(self):
        y=Dataset([Signal("y",[1,2,3],[12,14,16])],1,3,"run")
        x=Dataset([Signal("x",[2,3,4],[2,3,4])],2,4,"run")
        ids,yy,columns=table_columns(y,x,0,[0])
        self.assertTrue(math.isnan(columns[0][1][0]))
        self.assertEqual(columns[0][1][1:],[2,3])
        probs=qq([math.nan,1,3,2])
        self.assertEqual(probs[1],(0.,2))
        self.assertAlmostEqual(probs[0][0],-.967421566101701)
    def test_sweep_parameter_and_missing_channel(self):
        runs=[]
        for k in (1,2,3):
            d=Dataset([Signal("V" if k!=2 else "other",[0,1],[k,k+1])],0,1,"ns",{"gain":k})
            runs.append((str(k),d,None))
        ids,yy,cols=sweep_columns(runs,"V","加权平均值",["gain"])
        self.assertEqual(cols,[("gain",[1,2,3])])
        self.assertTrue(math.isnan(yy[1]))
        self.assertEqual((yy[0],yy[2]),(1.5,3.5))
if __name__=="__main__":unittest.main()
