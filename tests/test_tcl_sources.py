"""Native ACE source metadata and local exported-table round trips."""
import math
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Waveform Studio.app/Contents/Resources"))
from batch_tcl import Interpreter
from file_input import load_plots
from waveview import Dataset, Signal


class TclSourceTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.engine = Interpreter()
        self.call = self.engine.tk.call

    def test_native_sweep_metadata_extraction_and_file_group_count(self):
        path = self.root / "source.dat"
        path.write_text("#format 2dsweep temp\nTIME Y\n#sweep 20\n0 1\n1n 1.5\n"
                        "#sweep 40\n0 2\n1n 2.5\n#sweep 60\n0 4\n1n 4.5\n")
        source = self.call("sx_open_sim_file_read", str(path))
        self.assertEqual(source, self.call("sx_first_wdf"))
        self.assertEqual(self.call("sx_find_wdf", str(path), "tran"), source)
        self.assertEqual(self.call("sx_next_wdf", source), "NULL")
        self.assertEqual(self.call("sx_get_sim_file_index", source), 0)
        wave = self.call("sx_find_wave_in_file", source, "Y")
        self.assertEqual(self.call("sx_get_num_sweeps", source), 3)
        self.assertEqual(self.call("sx_get_num_sweeps", wave), 3)
        self.assertEqual(self.call("sx_get_sweep_parameters", wave), ("temp",))
        self.assertEqual(self.call("sx_get_sweep_conditions", source), ("20", "40", "60"))
        self.assertEqual(self.call("sx_get_sweep_conditions", source, "withname"), ("temp=20", "temp=40", "temp=60"))
        self.assertEqual(self.call("sx_get_sweep_condition", source, 0, "withname"), "temp=20")
        selected = self.call("sx_find_trace_in_file", source, "Y", "temp=40")
        self.assertEqual(self.call("sx_extract_trace", wave, "temp=40"), selected)
        self.assertAlmostEqual(float(self.call("sx_get_real_at_x", selected, 0)), 2)
        self.assertEqual(self.call("sx_extract_trace", wave, "-trace", 9), "NULL")
        self.assertEqual(self.call("sx_extract_trace", wave, "40"), "NULL")
        self.call("sx_close_sim_file", source)
        self.assertEqual(self.call("sx_first_wdf"), "NULL")

    def test_waveform_studio_tcl_csv_round_trip_preserves_logic_and_name(self):
        run = self.engine.add(Path("authored"), "authored", Dataset([
            Signal("v(out) · Re", [1, 2], [3, 4]),
            Signal("logic.bus[3:0]", [0, 1, 2], ["1010", "0011", "10xz"], "bus"),
        ], 0, 2, "ns"))
        self.engine.current = run
        self.call("sx_export_csv", "on")
        path = self.root / "self-export.csv"
        self.call("sx_export_data", str(path), "*", "-radix", "hex")
        (_, reopened), = load_plots(path)
        self.assertEqual(reopened.unit, "s")
        self.assertAlmostEqual(reopened.end, 2e-9)
        a, bus = reopened.signals
        self.assertEqual(a.name, "v(out) · Re")
        self.assertTrue(math.isnan(a.values[0]))
        self.assertEqual(a.values[1:], [3, 4])
        self.assertEqual((bus.kind, bus.values), ("bus", ["1010", "0011", "10xz"]))

    def test_waveform_studio_non_x_table_is_reopened_with_sample_index(self):
        run = self.engine.add(Path("authored"), "authored", Dataset([
            Signal("v(x)", [10, 15], [.3, .8]),
        ], 10, 15, "ns"))
        self.engine.current = run
        path = self.root / "self-export.dat"
        self.call("sx_export_data", str(path), "*", "-nox")
        (_, reopened), = load_plots(path)
        self.assertEqual(reopened.unit, "sample")
        self.assertEqual(reopened.signals[0].time, [0, 1])
        self.assertEqual(reopened.signals[0].values, [.3, .8])


if __name__ == "__main__":
    unittest.main()
