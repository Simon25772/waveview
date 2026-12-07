"""ACE numeric and Tcl return-shape regression cases."""
import cmath
import math
from pathlib import Path
import sys
import tempfile
import tkinter as tk
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Waveform Studio.app/Contents/Resources"))
from batch_tcl import Interpreter
from waveview import Dataset, Signal


class MeasurementCommandTests(unittest.TestCase):
    def setUp(self):
        self.engine = Interpreter()
        self.call = self.engine.tk.call
        times = [0,1,3,4,5,6,7,8,11,13,14,15,16,17,18,21,23,24,25,26,27,28]
        values = [0,0,2,2,2,1,0,0,0,2,2,2,1,0,0,0,2,2,2,1,0,0]
        reference = [0,0,1,2,2,2,1,0,0,1,2,2,2,1,0,0,1,2,2,2,1,0]
        data = Dataset([Signal("VIN", times, values), Signal("v(out)", times, reference)],
                       0, 28, "ns")
        run = self.engine.add(Path("golden"), "golden", data)
        self.engine.current = run
        self.a = self.engine.find(run, "VIN")
        self.b = self.engine.find(run, "v(out)")

    def rows(self, procedure, *args):
        values = self.call(procedure, self.a, *args, "-outstyle", "list", "xy", "-count", "all")
        return [tuple(map(float, self.engine.tk.splitlist(row))) for row in self.engine.tk.splitlist(values)]

    def test_vendor_threshold_exact_falling_sample_and_period(self):
        self.assertEqual(len(self.rows("sx_meas_threshold", "-y", "1", "-trigger", "fall")), 6)
        rises = self.rows("sx_meas_threshold", "-y", "1", "-trigger", "rise")
        self.assertEqual([round(x * 1e9, 8) for x, _ in rises], [2, 12, 22])
        points = self.rows("sx_meas_period")
        self.assertEqual([round(x * 1e9, 8) for x, _ in points], [12, 22])
        self.assertEqual([round(y * 1e9, 8) for _, y in points], [10, 10])
        percent = self.rows("sx_meas_period", "-y", "75", "-ytype", "percent")
        self.assertAlmostEqual(percent[0][0] * 1e9, 12.5)

    def test_vendor_duty_width_slew_delay_and_scalar_results(self):
        self.assertAlmostEqual(self.rows("sx_meas_duty")[0][1], 40)
        self.assertAlmostEqual(self.rows("sx_meas_duty", "-negative")[0][1], 60)
        self.assertEqual([round(y * 1e9, 8) for _, y in self.rows("sx_meas_width")], [4, 6, 4, 6, 4])
        falling = self.rows("sx_meas_slewrate", "-edgetype", "down")
        self.assertEqual([round(y / 1e9, 8) for _, y in falling], [-1, -1, -1])
        result = self.call("sx_meas_delay", self.a, self.b, "1", "1", "0,20ns", "0,20ns")
        self.assertAlmostEqual(float(result) * 1e9, 1)
        delays = self.rows("sx_meas_delay2", "-refwave", self.b, "-trigger", "rise", "-reftrigger", "rise", "-y1", "1", "-y2", "1")
        self.assertEqual([round(y * 1e9, 8) for _, y in delays], [-1, -1, -1])
        self.assertAlmostEqual(float(self.call("sx_meas_max", self.a, "-xrange", "0,2ns")), 1)
        self.assertAlmostEqual(float(self.call("sx_meas_average", self.a)), .8571428571428571)
        self.assertEqual(self.call("sx_get_unit", self.b), "V")

    def test_default_output_wave_and_fail_null(self):
        wave = self.call("sx_meas_freq", self.a)
        count = int(self.call("sx_is_obj", wave))
        self.assertEqual(count, 1)
        values = self.engine.tk.splitlist(self.call("sx_wave_to_list", wave, "-out", "y"))
        self.assertEqual(len(values), 2)
        self.assertTrue(all(math.isclose(float(value), 1e8) for value in values))
        self.assertTrue(math.isclose(float(self.call("sx_meas_freq", self.a, "-outstyle", "list", "y", "-count", "last")), 1e8))
        with self.assertRaises(tk.TclError):
            self.call("sx_meas_threshold", self.a, "-y", "99")
        self.call("sx_meas_fail_return_NULL")
        self.assertEqual(self.call("sx_meas_threshold", self.a, "-y", "99"), "NULL")

    def test_frequency_margins_and_linear_amplitude_crossing(self):
        times = [1000, 2000, 3000, 4000, 5000]
        values = [cmath.rect(mag, math.radians(phase))
                  for mag, phase in [(10,-90), (2,-140), (.5,-170), (.2,-190), (.1,-240)]]
        run = self.engine.add(Path("loop"), "loop", Dataset([
            Signal("v(loop) · Re", times, [value.real for value in values]),
            Signal("v(loop) · Im", times, [value.imag for value in values]),
        ], 1000, 5000, "Hz"))
        wave = self.engine.find(run, "v(loop) · Re")
        self.assertAlmostEqual(float(self.call("sx_meas_lowpass", wave, "-y", "1")), 2666.666666666667)
        self.assertAlmostEqual(float(self.call("sx_meas_lowpass", wave, "-y", "1", "-offset", "1")), 2000)
        self.assertAlmostEqual(float(self.call("sx_meas_gain_m", wave)), -20 * math.log10(.35))
        self.assertAlmostEqual(float(self.call("sx_meas_phase_m", wave)), 20)

    def test_yield_reuses_parametric_run_and_count_modes(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "sweep.dat"
            source.write_text("#format 2dsweep temp\nTIME Y\n#sweep 20\n0 0\n1n 1\n2n 1\n"
                              "#sweep 40\n0 0\n1n 2\n2n 2\n")
            run = self.engine.open(str(source))
        wave = self.engine.find(run[0], "Y")
        summary = self.call("sx_meas_yield", wave, "-y1", "1", "-y2", "1", "-outstyle", "list", "yield")
        self.assertEqual(len(summary), 1)
        self.assertEqual(summary[0], ((2 / 3,), (0.,)))
        result = self.call("sx_meas_yield", wave, "-y1", "1", "-y2", "1", "-trace", "1",
                           "-outstyle", "list", "npass")
        self.assertEqual(result, (((2,), (0,)),))
        waveform = self.call("sx_meas_yield", wave, "-y1", "1", "-y2", "1", "-outstyle",
                             "waveform", "xval", "index", "yval", "yield")
        self.assertEqual(self.engine.signal(waveform).time, [20, 40])

    def test_analysis_type_filters_a_mixed_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "analyses.print"
            source.write_text("Index time V(out)\n0 0 0\n1 1e-9 1\nIndex frequency V(out)\n0 1e3 1\n")
            self.call("sx_analysis_type", "AC")
            run = self.engine.open(str(source))
        self.assertEqual(self.engine.files[run].data.unit, "Hz")


if __name__ == "__main__":
    unittest.main()
