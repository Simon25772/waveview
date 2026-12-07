from pathlib import Path
import sys
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'Waveform Studio.app/Contents/Resources'))
from bus_mnemonic import parse,render
from table_view import coordinates,cell
from waveview import Signal,Dataset
from equation_builder import evaluate


class EditorToolsTests(unittest.TestCase):
    def test_independent_grid_and_mnemonics(self):
        a=Signal('a',[0.,2.,4.],[0.,10.,20.])
        b=Signal('b',[1.,3.],['00','1x'],'bus')
        self.assertEqual(list(coordinates([a,b],0.,4.)),[0,1,2,3,4])
        self.assertEqual(list(coordinates([a,b],0.,4.,2.)),[3,4])
        self.assertEqual((cell(a,1,4),cell(b,3.5,4)),(5.,'1x'))
        code=parse("# control\n'hFF Error\n'b0000 Idle\n")
        self.assertEqual(render('11111111','助记符',code),'Error')
        self.assertEqual(render('11','有符号十进制'),'-1')
        self.assertEqual(render('1x','助记符',code),'1x')
        with self.assertRaises(ValueError):parse('3 data\n0x03 conflict')

    def test_irregular_reference_and_nested_axis_transforms(self):
        s=Signal("v(in)",[0.,1.,1.5,3.],[0.,1.,5.,-1.])
        d=Dataset([s],0.,3.,"ns")
        self.assertAlmostEqual(evaluate('globalmean(v(in))',d),1.25)
        self.assertAlmostEqual(evaluate('mean(v(in))',d),5/3)
        self.assertEqual(evaluate('round(2.5)',d),2)
        for v,w in zip(evaluate('derivative(v(in))',d).values,[1.,4.5,2.,-4.]):
            self.assertAlmostEqual(v/1.e9,w)
        self.assertEqual(evaluate('cross(v(in),1,1)',d),1e-9)
        trace=evaluate('xshift(v(in),1n)-v(in)',d)
        self.assertEqual(trace.time,[0.,1.,1.5,2.,2.5,3.,4.])
        self.assertAlmostEqual(trace.values[1],-1.)
