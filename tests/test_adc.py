"""Numerical regression tests for histogram linearity and coherent spectral metrics."""
import math
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Waveform Studio.app/Contents/Resources"))
from adc_tools import acquire, coherent_plan, dynamic_metrics, ramp_linearity
from special_plots import eye_metrics
from waveview import Signal


class ADCTests(unittest.TestCase):
    def test_endpoint_normalization_and_missing_code(self):
        counts = [14, 4, 6, 2, 0, 8, 4, 26]
        samples = [k for k, hits in enumerate(counts) for _ in range(hits)]
        actual, dnl, inl = ramp_linearity(samples, 3)
        self.assertEqual(actual, counts)
        self.assertEqual(dnl, [0, .5, -.5, -1, 1, 0])
        self.assertEqual(inl, [0, .5, 0, -1, 0, 0])
        with self.assertRaises(ValueError):
            ramp_linearity([1, 2, 3], 2)
        with self.assertRaises(ValueError):
            ramp_linearity([0, 1, 2.25, 3], 2)

    def test_clock_latched_bus_sampling_and_unknown(self):
        bus = Signal("adc", [0, 3, 5], ["00","10","11"], "bus")
        clock = Signal("clk", list(range(8)), list("01010101"), "digital")
        times, values = acquire(bus, clock, (0, 7), True)
        self.assertEqual(times, [1,3,5,7])
        self.assertEqual(values, [0,2,3,3])
        bus.values[1] = "xz"
        with self.assertRaises(ValueError):
            acquire(bus, clock, (0,7), True)
        with self.assertRaises(ValueError):
            acquire(bus, clock, (0,7), False)

    def test_record_slicing_and_coherent_plan(self):
        self.assertEqual(coherent_plan(1280,350,128),(35,350,.1,128))
        self.assertEqual(coherent_plan(1280,340,128),(33,330,.1,128))
        self.assertEqual(coherent_plan(1280,340,128,False),(34,340,.1,64))
        for args in ((0,1,128),(1,1,128),(1,.2,97)):
            with self.assertRaises(ValueError):
                coherent_plan(*args)
        data=Signal("a",list(range(134)),[math.nan]*3+[1.]*128+[math.nan]*3)
        times,values=acquire(data,None,(0,133),False,3,128)
        self.assertEqual((times[0],times[-1],len(values)),(3,130,128))
        with self.assertRaises(ValueError):
            acquire(data,None,(0,133),False,4,128)
        with self.assertRaises(ValueError):
            acquire(data,None,(0,133),False,10,128)

    def test_spectral_harmonic_folding_and_noise(self):
        # bin 35 third harmonic becomes bin 23 after Nyquist folding.
        n, k = 128, 35
        x = list(range(n))
        y = [2048 + math.sin(2*math.pi*k*i/n) + .01*math.sin(2*math.pi*3*k*i/n) +
             .001*math.cos(2*math.pi*11*i/n) for i in x]
        rows, aliases = dynamic_metrics(x, y, "us", order=3)
        result = {key: value for key, value, unit in rows}
        self.assertEqual(aliases, [23,58])
        self.assertEqual(result["基波频点"], 35)
        self.assertAlmostEqual(result["基波频率"], 35e6 / 128)
        self.assertAlmostEqual(result["THD"], -40)
        self.assertAlmostEqual(result["SFDR"], 40)
        self.assertAlmostEqual(result["SNR"], 60)
        sinad = -10*math.log10(.01**2+.001**2)
        self.assertAlmostEqual(result["SINAD"], sinad)
        self.assertAlmostEqual(result["ENOB（满量程正弦）"], (sinad-1.76)/6.02)

    def test_spectrum_denominator_and_grid_guards(self):
        x = list(range(128))
        y = [math.sin(2*math.pi*i/4) for i in x]
        with self.assertRaisesRegex(ValueError, "折叠"):
            dynamic_metrics(x,y,"ns",3)
        with self.assertRaises(ValueError):
            dynamic_metrics(x[:-1], y[:-1], "ns")
        with self.assertRaises(ValueError):
            dynamic_metrics(x, [3.] * len(x), "ns")
        x[3] += .1
        with self.assertRaises(ValueError):
            dynamic_metrics(x,y,"ns",2)

    def test_binary_eye_metrics_use_only_known_full_cycles(self):
        paths = [[(0,0),(.02,0),(.02,1),(1,1)],
                 [(0,0),(.04,0),(.04,1),(1,1)],
                 [(0,1),(.03,1),(.03,0),(1,0)],
                 [(0,1),(.01,1),(.01,0),(1,0)],
                 [(0,math.nan),(1,0)], [(0,9),(.5,9)]]
        n, threshold, height, width = eye_metrics(paths, 1.)
        self.assertEqual((n,threshold,height), (4,.5,1))
        self.assertAlmostEqual(width,.97)


if __name__ == "__main__":
    unittest.main()
