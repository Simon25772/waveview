from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'Waveform Studio.app/Contents/Resources'))
from analysis_tools import sample
from channel_sim import Bench,Stage


class ChannelSimulationTests(unittest.TestCase):
    def test_loaded_rc_against_hspice(self):
        b=Bench(pattern='01011010',bit_count=8,samples_per_ui=128)
        netlist=Path(__file__).with_name('fixtures').joinpath('channel_rc.sp').read_text()
        self.assertEqual(b.netlist(),netlist.split('.meas tran')[0]+'.end\n')
        sig=b.simulate().signals[-1]
        # HSPICE S-2021.09-SP1 .MEASURE at the receiver of the exact exported netlist.
        for time,volts in zip((.625,.75,1.125,2.,2.6,3.4),
                (.3134175943,.5958355963,.5592221022,.8361220996,.6862826230,.7808808836)):
            self.assertAlmostEqual(sample(sig,time*1e-9),volts,delta=8e-6)

    def test_dc_divider_setup_and_pattern(self):
        b=Bench(stages=[Stage('板',50.,0.)],pattern='10',bit_count=3,source_ohm=50.,load_ohm=100.)
        d=b.simulate()
        for a,c in zip(d.signals[0].values,d.signals[-1].values):self.assertAlmostEqual(c,.5*a)
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/'channel'
            b.save(p)
            self.assertEqual(Bench.load(p),b)
        for pattern,cycle in [('PRBS7',127),('PRBS15',32767)]:
            b=Bench(pattern=pattern,bit_count=cycle+7,samples_per_ui=4,stages=[Stage('pcb',10,1)])
            ui,t,v=b.stimulus()
            from bisect import bisect_right
            sequence=[v[bisect_right(t,(i+.9)*ui)-1] for i in range(cycle+7)]
            self.assertEqual(sequence[:7],sequence[cycle:])
            self.assertEqual(sum(sequence[:cycle]),(cycle+1)//2)
