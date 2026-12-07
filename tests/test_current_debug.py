import math
from pathlib import Path
import sys
import unittest
ROOT=Path(__file__).resolve().parent
sys.path.insert(0,str(ROOT.parent/'Waveform Studio.app/Contents/Resources'))
from current_debug import currents
from file_input import load_plots
from netlist_probe import read_netlist


class NativeCurrents(unittest.TestCase):
    def test_saved_and_voltage_derived_currents(self):
        g=read_netlist(ROOT/'fixtures/current_debug.sp')
        ds=load_plots(ROOT/'fixtures/current_debug.tr0')[0][1]
        node=next(iter(g.match('tap')))
        rows=currents(g,ds,node,1.5e-9)
        by_name={name:value for name,_,value,_ in rows}
        # HSPICE .MEAS reported these signed branch magnitudes at 1.5 ns.
        for name,expected in [('R1',-1.160e-3),('R2',8.399e-4),('C1',3.201e-4)]:
            self.assertTrue(math.isclose(by_name[name],expected,rel_tol=.0001))
        self.assertLess(abs(sum(by_name.values())),1e-9)
        ds.signals=[s for s in ds.signals if s.name.startswith('v(')]
        avg=currents(g,ds,node,1e-9,2e-9)
        self.assertTrue(all(val is not None for _,_,val,_ in avg))
        self.assertLess(abs(sum(val for _,_,val,_ in avg)),2e-6)
        self.assertTrue(all('节点电压' in method for _,_,_,method in avg))
