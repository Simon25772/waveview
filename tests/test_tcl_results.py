"""ACE result utilities, stable reload transactions, hierarchy and reduction."""
from pathlib import Path
from tempfile import TemporaryDirectory
import sys
import tkinter as tk
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Waveform Studio.app/Contents/Resources"))
from batch_tcl import Interpreter
from file_input import load_plots


class TclResultsTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.engine = Interpreter()
        self.call = self.engine.tk.call

    def test_schema_compatible_reload_retains_wave_object_and_handle(self):
        path = self.root / "result.csv"
        path.write_text("time,a,b\n0,0,1\n1,2,3\n")
        self.call("sx_set_data_directory", str(self.root))
        source = self.call("sx_open_sim_file_read", path.name)
        first = self.call("sx_find_wave_in_file", source, "a")
        signal = self.engine.signal(first)
        self.assertEqual(self.call("sx_get_current_result_dir"), str(self.root.resolve()))
        self.assertEqual(self.call("sx_selected_sim_file"), "NULL")
        path.write_text("time,b,a\n0,2,7\n2,3,8\n")
        self.assertEqual(self.call("sx_reload_wdf", source), source)
        self.assertEqual(self.call("sx_find_wave_in_file", source, "a"), first)
        self.assertIs(self.engine.signal(first), signal)
        self.assertEqual(signal.values, [7, 8])
        self.assertEqual(signal.time, [0, 2])
        path.write_text("time,c,a\n0,2,11\n2,3,12\n")
        with self.assertRaises(tk.TclError):
            self.call("sx_reload")
        self.assertEqual(signal.values, [7, 8])

    def test_source_hierarchy_file_matches_reference_vcd_output(self):
        path = self.root / "example.vcd"
        path.write_text("$timescale 1 ns $end\n$scope module top $end\n$var wire 1 ! clk $end\n"
                        "$scope module child $end\n$var wire 1 @ ready $end\n$upscope $end\n"
                        "$upscope $end\n$enddefinitions $end\n#0\n0!\n0@\n#4\n1!\n1@\n")
        file = self.call("sx_open_sim_file_read", str(path))
        output = self.root / "hier.txt"
        self.call("sx_dump_hier", file, str(output))
        self.assertEqual(output.read_text(), "top\ntop/child\n")

    def test_waveform_reduction_matches_reference_and_stays_separate(self):
        path = self.root / "curve.dat"
        path.write_text("#format table\nTIME a.x\n0 0\n1n 1\n2n 2\n3n 3.1\n4n 4\n5n 5\n")
        f = self.call("sx_open_sim_file_read", str(path))
        wave = self.call("sx_first_wave", f)
        self.assertEqual(self.engine.signal(wave).values, [0, 1, 2, 3.1, 4, 5])
        golden = {".01": [0, 2, 3.1, 4, 5], ".1": [0, 3.1, 5], ".2": [0, 5], "0": [0,1,2,3.1,4,5]}
        for tolerance, expected in golden.items():
            result = self.call("sx_reduce", wave, tolerance)
            self.assertNotEqual(result, wave)
            self.assertEqual(self.engine.signal(result).name, "a.x")
            self.assertEqual(self.engine.signal(result).values, expected)

    def test_spectre_operating_point_parameters_are_available_on_file_handles(self):
        path = self.root / "oppoint.info"
        path.write_text(
            'HEADER\n"analysis name" "oppoint"\nTYPE\n"resistor" STRUCT(\n'
            '"trise" FLOAT DOUBLE PROP("units" "C")\n'
            '"i" FLOAT DOUBLE PROP("units" "A")\n'
            '"res" FLOAT DOUBLE PROP("units" "Ohm")\n) PROP("key" "inst")\n'
            'VALUE\n"R0" "resistor" (nan 0.001 1000) PROP("model" "resistor")\nEND\n'
        )
        source = self.call("sx_open_sim_file_read", str(path))
        self.assertEqual(self.call("sx_get_op_parameters", source, "r0"), ("trise", "i", "res"))
        self.assertEqual(self.call("sx_get_op_values", source, "R0"), ("NaN", 0.001, 1000.0))
        self.assertEqual(self.call("sx_get_op_value", source, "R0", "res"), 1000.0)
        self.assertEqual(self.call("sx_get_op_value", source, "R0", "unknown"), "")
        self.assertEqual(load_plots(path)[0][1].operating_points["R0"]["res"].unit, "Ohm")

    def test_native_style_writer_keeps_data_after_source_close(self):
        path = self.root / "source.csv"
        path.write_text("time,a,b\n0,2,4\n1,3,5\n")
        source = self.call("sx_open_sim_file_read", str(path))
        output = self.root / "saved.csv"
        writer = self.call("sx_open_sim_file_write", str(output))
        self.assertEqual(self.call("sx_is_obj", writer), 1)
        self.assertEqual(self.call("sx_save_signal", writer, self.call("sx_find_wave_in_file", source, "b"), "-noprefix"), 1)
        self.call("sx_close_sim_file", source)
        self.call("sx_close_sim_file", writer)
        self.assertEqual(self.call("sx_is_obj", writer), 0)
        (_, result), = load_plots(output)
        self.assertEqual(result.signals[0].name, "b")
        self.assertEqual(result.signals[0].values, [4, 5])

    def test_vendor_writer_does_not_use_backend_without_explicit_selection(self):
        source = self.root / "source.csv"
        source.write_text("time,a,b\n0,2,4\n1,3,5\n")
        handle = self.call("sx_open_sim_file_read", str(source))
        wave = self.call("sx_find_wave_in_file", handle, "b")
        output = self.root / "saved.wdf"
        with self.assertRaisesRegex(tk.TclError, "wvs_vendor_backend"):
            self.call("sx_write_open", str(output))
        self.assertFalse(output.exists())
        self.call("wvs_vendor_backend", "ssh", "authorized-host")
        with patch.object(self.engine.results, "_write_vendor") as converter:
            writer = self.call("sx_write_open", str(output))
            self.call("sx_write_add_signal", writer, wave)
            self.call("wvs_vendor_backend", "off")
            self.call("sx_write_close", writer)
            target, signals, _, kind, host = converter.call_args.args
            self.assertEqual((target, kind, host), (output.resolve(), ".wdf", "authorized-host"))
            self.assertEqual([s.name for s in signals], ["b"])

    def test_headless_error_report_keeps_named_diagnostics(self):
        report = self.root / "tiny.errt"
        report.write_text("Violation #1: Setup: sig=foo ref=clk tsig=3e-9 tref=2e-9\n")
        handle = self.call("sx_open_err_file", str(report))
        self.assertEqual(self.call("sx_is_obj", handle), 1)
        (row,) = self.call("wvs_error_report_rows", handle)
        self.assertEqual(row[:7], (1, "Setup", "foo", "clk", "s", 3e-9, 2e-9))
        self.call("sx_close_sim_file", handle)
        self.assertEqual(self.call("sx_is_obj", handle), 0)


if __name__ == "__main__":
    unittest.main()
