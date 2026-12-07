"""Verify passive design solutions against independently generated HSPICE measurements."""
import math
from pathlib import Path
import sys
import unittest

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"Waveform Studio.app/Contents/Resources"))
from design_rc import Branch,extract,reduce_topology,solve
from netlist_probe import read_netlist
from simulation_formats import read_measure


class DesignTests(unittest.TestCase):
    def test_rc_hspice_oracle(self):
        deck=ROOT/"tests/fixtures/rc_network.sp"
        expected={}
        for suffix in (".ma0",".ms0"):
            expected.update((s.name,s.values[0]) for s in read_measure(deck.with_suffix(suffix))[0][1].signals)
        branches,issues,excluded=extract(read_netlist(deck))
        self.assertEqual((issues,excluded),([],3))
        self.assertEqual(dict((r.name,r.value) for r in branches)["Xr/R1"],1000)
        mapping,network=reduce_topology(branches)
        resistor=solve(mapping,network,("res",),("0",),"R")
        capacitor=solve(mapping,network,("cap",),("0",),"C")
        ac=solve(mapping,network,("mix",),("0",),"AC",1e7)
        self.assertTrue(math.isclose(resistor["equivalent"],-1/expected["rin_i"],rel_tol=1e-9))
        self.assertTrue(math.isclose(capacitor["equivalent"],-expected["capac_i"]/(2*math.pi*1e7),rel_tol=1e-9))
        self.assertTrue(math.isclose(ac["drive"].real,-expected["mixed_r"],rel_tol=1e-9))
        self.assertTrue(math.isclose(ac["drive"].imag,-expected["mixed_i"],rel_tol=1e-9))
        for ans in (resistor,capacitor,ac):
            self.assertLess(ans["residual"],1e-12*abs(ans["drive"]))
            self.assertLess(ans["balance"],1e-12*abs(ans["drive"]))

    def test_thresholds_strict_and_alias_short_circuit(self):
        a,b,c,d=(("a",),("b",),("c",),("d",))
        br=[Branch("r1","R",a,b,.1,""),Branch("r2","R",b,c,10,""),
            Branch("r3","R",c,d,11,""),Branch("c1","C",c,d,.5e-12,""),
            Branch("c2","C",b,c,1e-12,"")]
        mapping,network=reduce_topology(br,.5,10,1e-12)
        self.assertEqual([v[-1] for v in network],["短接","保留","断开 R","断开 C","保留"])
        self.assertEqual(solve(mapping,network,a,b,"R")["equivalent"],0)
        self.assertEqual(solve(mapping,network,a,c,"R")["equivalent"],10)
        self.assertTrue(math.isinf(solve(mapping,network,a,d,"R")["equivalent"]))
        self.assertEqual(solve(mapping,network,a,d,"C")["equivalent"],0)

    def test_sparse_solver_chain(self):
        nodes=[(str(i),) for i in range(180)]
        br=[Branch(f"R{i}","R",a,b,2.,"") for i,(a,b) in enumerate(zip(nodes,nodes[1:]))]
        m,rr=reduce_topology(br)
        ans=solve(m,rr,nodes[0],nodes[-1],"R")
        self.assertAlmostEqual(ans["equivalent"],358.,places=7)
        self.assertLess(ans["residual"],1e-10)
if __name__=="__main__":
    unittest.main()
