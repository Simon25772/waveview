"""Text/PWL, gzip, diagnostic and Touchstone regression cases."""
import gzip
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Waveform Studio.app/Contents/Resources"))
from error_report import read_error_report
from file_input import load_plots


class ExtendedTextIOTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def write(self, filename, content):
        path = self.root / filename
        path.write_text(content)
        return path

    def test_real_table_matches_waveview_engineering_time(self):
        (_, data), = load_plots(self.write("real.dat", "#format table\nTIME vin\n0 0\n3ns .75\n"))
        self.assertEqual(data.unit, "s")
        self.assertAlmostEqual(data.end, 3e-9)
        self.assertEqual(data.signals[0].values, [0, .75])

    def test_complex_and_two_dimensional_waveview_tables(self):
        (_, data), = load_plots(self.write("complex.dat", "#format complex-ri\nFREQ answer\n1meg 3 4\n2meg 0 -1\n"))
        self.assertEqual(data.signals[2].values, [5, 1])
        self.assertAlmostEqual(data.signals[3].values[0], 53.13010235415598)
        sweep = self.write("sweep.dat", "#format 2dsweep-ma TEMP\nFREQ answer\n"
                           "#sweep 25\n1meg 5 45\n2meg 3 0\n"
                           "#sweep 75\n1meg 2 90\n2meg 3 0\n")
        (_, first), (_, second) = load_plots(sweep)
        self.assertEqual([first.sweep_parameters, second.sweep_parameters], [{"TEMP":25}, {"TEMP":75}])
        self.assertAlmostEqual(second.signals[1].values[0], 2)

    def test_measurements_without_x_column_and_cmt_names(self):
        table = self.write("meter.txt", "#format table #dataonly #cmt_name\n# vout iout\n.25 1u\n.5 2u")
        (_, data), = load_plots(table)
        self.assertEqual([(s.name, s.time) for s in data.signals], [("vout", [0, 1]), ("iout", [0, 1])])
        csv = self.write("headerless.csv", "1,2\n3,4\n")
        (_, selected), = load_plots(csv, text_options={"x_column": False, "start": 2, "step": 0.25, "unit": "s"})
        self.assertEqual(selected.signals[1].time, [2, 2.25])
        self.assertEqual(selected.signals[1].values, [2, 4])

    def test_literal_voltage_and_current_pwl(self):
        table = self.write("pulses.sp", "* literal PWL fixtures\nVin source 0 PWL(0 0 3n .75 8n .5)\n"
                           "Iload sink 0 PWL(0 1u 3n 4u\n+ 8n 0)\n.end\n")
        (_, data), = load_plots(table)
        self.assertEqual([s.name for s in data.signals], ["Vin", "Iload"])
        self.assertAlmostEqual(data.signals[0].time[-1], 8e-9)
        self.assertEqual(data.signals[0].values, [0, .75, .5])
        self.assertEqual(data.signals[1].values, [1e-6, 4e-6, 0])

    def test_gzip_dispatch_and_cleanup(self):
        path = self.root / "device.csv.gz"
        with gzip.open(path, "wt") as stream:
            stream.write("Time,v(out)\n0,0\n1,5\n")
        (_, data), = load_plots(path)
        self.assertEqual(data.signals[0].values, [0, 5])
        path.write_bytes(path.read_bytes()[:-2])
        with self.assertRaises(ValueError):
            load_plots(path)

    def test_error_records_retain_wrapped_and_encoded_diagnostics(self):
        path = self.write("diagnostics.errt", "* XA setup check\nViolation#1: setup: Ref=V(CLK) Sig=V(DATA) Tsig=30n\n"
                          "Tref=35n Tsig-Tref=-5n\n")
        (timing,) = read_error_report(path)
        self.assertEqual((timing.signal, timing.reference, timing.category), ("V(DATA)", "V(CLK)", "setup"))
        self.assertAlmostEqual(timing.time, 30e-9)
        self.assertAlmostEqual(timing.reference_time, 35e-9)
        path = self.write("codes.err", "* NanoSim\n1e-9 11 2 node 2e-9 0.4 1.2 1e-9\n")
        (code,) = read_error_report(path)
        self.assertIn("(11/2)", code.category)
        self.assertEqual(code.signal, "node")

    def test_touchstone_2_full_matrix_order_and_absolute_noise_resistance(self):
        table = self.write("two-port.ts", "[Version] 2.0\n# GHz S RI R 50\n[Number of Ports] 2\n"
                           "[Two-Port Data Order] 12_21\n[Number of Frequencies] 1\n"
                           "[Number of Noise Frequencies] 1\n[Reference] 50 75\n[Network Data]\n"
                           "1 .1 .01 .2 .02 .3 .03 .4 .04\n[Noise Data]\n.5 1.5 .4 45 20\n[End]\n")
        (name, data), (_, noise) = load_plots(table)
        signals = {s.name: s.values[0] for s in data.signals}
        self.assertIn("50/75",name)
        self.assertEqual(signals["S(1,2) · Re"], .2)
        self.assertEqual(signals["S(2,1) · Re"], .3)
        self.assertEqual(noise.signals[-1].values, [20])

    def test_touchstone_symmetric_upper_and_legacy_noise_resistance(self):
        table = self.write("matrix.ts", "[Version] 2.0\n# MHz S RI R 50\n[Number of Ports] 3\n"
                           "[Number of Frequencies] 1\n[Matrix Format] Upper\n[Network Data]\n"
                           "1 .1 0 .2 0 .3 0\n .4 0 .5 0\n .6 0\n[End]\n")
        (_, data), = load_plots(table)
        signals = {s.name:s.values[0] for s in data.signals}
        self.assertEqual(signals["S(2,3) · Re"], signals["S(3,2) · Re"])
        legacy = self.write("legacy.s2p", "# GHz S RI R 75\n1 0 0 1 0 1 0 0 0\n2 0 0 1 0 1 0 0 0\n1 2 .5 40 .4\n")
        (_, network), (_, noise) = load_plots(legacy)
        self.assertEqual(network.end, 2e9)
        self.assertEqual(noise.signals[-1].values,[30])


if __name__ == "__main__":
    unittest.main()
