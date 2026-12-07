"""Regressions for extended simulator imports without proprietary tools."""
import math
from pathlib import Path
import struct
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Waveform Studio.app/Contents/Resources"))
from simulation_formats import handles, read_extra
from file_input import load_plots


class SimulationFormatTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name)

    def test_measurements_wrapped_alter_rows(self):
        path = self.path / "example.mt0"
        path.write_text(
            "$DATA1 SOURCE='HSPICE' PARAM_COUNT=0\n"
            ".TITLE 'RC example'\n"
            "rise t_propagate\n"
            "temper alter#\n"
            "8e-9 FAILED\n"
            "25 1\n"
            "1.1D-8 2e-6\n"
            "30 2\n"
        )
        self.assertTrue(handles(path))
        (name, dataset), = read_extra(path)
        self.assertEqual((name, dataset.unit), ("RC example", "alter"))
        rise, delay, temperature = dataset.signals
        self.assertEqual(rise.time, [1, 2])
        self.assertEqual(rise.values, [8e-9, 1.1e-8])
        self.assertTrue(math.isnan(delay.values[0]))
        self.assertEqual(temperature.values, [25, 30])

    def test_multiple_measurement_tables_and_repeated_alter_index(self):
        path = self.path / "example.ma1"
        path.write_text(
            "$DATA1 SOURCE='HSPICE'\n.TITLE 'gain'\nmax_gain alter#\n2 1\n3 1\n"
            "$DATA2 SOURCE='HSPICE'\n.TITLE 'bandwidth'\nmax_freq alter#\n4 3\n"
        )
        first, second = read_extra(path)
        self.assertEqual((first[0], first[1].unit), ("gain", "run"))
        self.assertEqual(first[1].signals[1].values, [1, 1])
        self.assertEqual((second[0], second[1].unit), ("bandwidth", "alter"))
        self.assertEqual(second[1].signals[0].values, [4])

    def test_repeated_print_headers_and_separate_analyses(self):
        path = self.path / "example.print"
        path.write_text(
            "Circuit: test\nIndex time v(in)\n------------\n0 0 0\n1 1e-9 2\n"
            "\fIndex time v(in)\n------------\n2 2e-9 3\n"
            "Index frequency vm(in)\n------------\n0 1e3 1\n1 1e4 .02\n"
        )
        (_, transient), (_, ac) = read_extra(path)
        self.assertEqual((transient.unit, transient.signals[0].values), ("s", [0, 2, 3]))
        self.assertEqual((ac.unit, ac.signals[0].time), ("Hz", [1000, 10000]))

    def test_malformed_measurements_are_rejected(self):
        path = self.path / "example.ms0"
        path.write_text(".TITLE 'missing column'\nmeasurement alter#\n0.1\n")
        with self.assertRaises(ValueError):
            read_extra(path)

    def test_psfxl_requires_matching_main_file(self):
        path = self.path / "example.tran.psfxl"
        path.write_bytes(b"")
        with self.assertRaisesRegex(ValueError, "PSF"):
            read_extra(path)

    def test_step_measurement_uses_single_parameter_axis(self):
        path = self.path / "step.mt0"
        path.write_text("$DATA1 SOURCE='HSPICE' PARAM_COUNT=1\n.TITLE 'steps'\n"
                        "load max_v alter#\n1k .8 1\n2k .6 1\n")
        (_, result), = read_extra(path)
        self.assertEqual(result.unit, "load")
        self.assertEqual(result.signals[0].time, [1000, 2000])
        self.assertEqual(result.signals[0].values, [.8, .6])

    def test_hspice_2013_monte_carlo_and_variation_metadata(self):
        def block(payload):
            size = len(payload)
            return struct.pack("<4I", 4, 51, 4, size) + payload + struct.pack("<I", size)

        binary = self.path / "model.tr0"
        header = b"000200000001000000002013 test 1 1 TIME v(out) MONTE_CARLO $&%#"
        run1 = struct.pack("<fdfdfd", 1, 0, .5, 4e-9, .6, 1e30)
        run2 = struct.pack("<fdfdfd", 2, 0, .7, 4e-9, .8, 1e30)
        binary.write_bytes(block(header) + block(run1[:14]) + block(run1[14:] + run2))
        (_, first), (_, second) = load_plots(binary)
        self.assertEqual(first.sweep_parameters, {"MONTE_CARLO": 1.})
        self.assertEqual(first.signals[0].time, [0., 4e-9])
        self.assertAlmostEqual(second.signals[0].values[-1], .8)

        table = self.path / "model.mc0"
        table.write_text("$DATA1 SOURCE='PrimeSim HSPICE'\n$OPTION MEASFORM=1\n.TITLE 'variation'\n"
                         "$ rng_params = ( 1, 2)\nindex r0:@:rv:@:ILNC\n1 0.\n2 -.8014\n")
        (_, variation), = load_plots(table)
        self.assertEqual(variation.unit, "index")
        self.assertEqual(variation.signals[0].name, "r0:@:rv:@:ILNC")
        self.assertEqual(variation.signals[0].values, [0., -.8014])

    def test_hspice_ava_contributors_and_saved_operating_point(self):
        annotation = self.path / "example.ava.annotate"
        annotation.write_text("<<val>> # Global_Variation 20.0000% Local_Variation 79.0000% IRV_Variation 1%\n"
                              " R1  78.0000%  0\n")
        (title, analysis), = load_plots(annotation)
        self.assertEqual(title, "AVA · val")
        self.assertEqual(analysis.signals[-1].values, [78.])

        saved_op = self.path / "example.ic0"
        saved_op.write_text("*** BEGIN: Saved Operating Point ***\n.option\n+ gmindc=1p\n"
                           ".nodeset\n+ in = 1.0000\n+ out = 500.0000m\n*** END: Saved Operating Point ***\n")
        (_, operating_point), = load_plots(saved_op)
        self.assertEqual(operating_point.operating_points["out"]["v"].value, .5)

    def test_wsf_ascii_under_stock_hspice_suffix(self):
        path = self.path / "fixture.tr0"
        path.write_text('header\n"WSFversion" "2.00"\n"#sweeps" "1"\n"simulator" "PrimeSim HSPICE"\n'
                        'type\n"#seconds" float 52 -1022 1023\n"#volts" float 23 -125 127\n'
                        'sweep\n"time" 1 inc 1 0\nvariable\n"network" group 2\n"in" 2\n"out" 2\n'
                        'VALUE\n1 0 2 1 2 .5\n1 1e-9 2 .75 2 .375\n'
                        'TRAILER "NOTE" "completed"\nEND\n')
        (_, data), = load_plots(path)
        self.assertEqual((data.unit, data.simulator_name), ("s", "PrimeSim HSPICE"))
        self.assertEqual(data.signals[1].values, [.5, .375])

    def test_hspice_wzo_and_legacy_rlgc(self):
        path = self.path / "line.wzo"
        path.write_text("** [line] Characteristic Impedance Matrix\n.MODEL ZO SP N=2 SPACING=POI MATRIX=SYMMETRIC\n"
                        "+ DATA=2\n+ 1e6\n+ 3 4\n+ -1 1 40 2\n+ 1e9\n+ 1 0\n+ 0 1 50 2\n")
        (name, data), = load_plots(path)
        self.assertEqual(name, "line")
        self.assertEqual(data.signals[2].values, [5., 1.])
        self.assertEqual(data.signals[8].values, [40., 50.])
        path = self.path / "line.rlgc"
        path.write_text("* matrix demo\n2\n1e-6; 2e-7, 1.25e-6\n[2e-10,-1e-11,2.5e-10]\n")
        (_, matrix), = load_plots(path)
        self.assertEqual(len(matrix.signals), 18)
        self.assertEqual(matrix.signals[1].values, [2e-7])
        self.assertEqual(matrix.signals[-1].values, [0.])

    def test_hsim_vector_groups_expand_bits_and_preserve_relative_times(self):
        path = self.path / "probe.vec"
        path.write_text("signal a b[3:0] c d\nradix 1 4 2\ntunit ns\nio iii\n"
                        "0 1 f3\n#4 0 Z1\n# 2 1 2X\n")
        (_, data), = load_plots(path)
        self.assertEqual(data.unit, "s")
        self.assertEqual([s.values for s in data.signals],
                         [["1", "0", "1"], ["1111", "zzzz", "0010"], ["1", "0", "x"], ["1", "1", "x"]])
        self.assertAlmostEqual(data.end, 6e-9)
        path.write_text("radix 14\nvname a b<3-0>\nperiod 50ps\n0a\n1z\n")
        (_, cyclical), = load_plots(path)
        self.assertAlmostEqual(cyclical.end, 5e-11, places=20)

    def test_hsim_style_key_value_and_table_measure_files(self):
        path = self.path / "test.mt.a2"
        path.write_text("$DATA1 SOURCE='PrimeSim HSPICE'\n$OPTION MEASFORM=2\n"
                        ".TITLE 'HSIM compatibility'\npeak = 0.6667\ntemper = 25.0000\nalter# = 2\n")
        (_, result), = load_plots(path)
        self.assertEqual(result.signals[0].time, [2.])
        self.assertEqual(result.signals[0].values, [.6667])
        path = self.path / "test.mt.all"
        path.write_text("peak temper alter#\n.5 25 1\n.667 25 2\n")
        (_, tabular), = load_plots(path)
        self.assertEqual(tabular.signals[0].values, [.5, .667])

    def test_hspice_listing_uses_engineering_suffix_and_cadence_print_columns(self):
        path = self.path / "report.lis"
        path.write_text(
            "freq voltage m volt phase\n b b\n"
            "1.00000k 1000.0000m -360.0000u\n1.00000x 999.9803m -359.9953m\ny\n"
            "time V(A) V(B)\n0 0 0\n1n 1 .5\n"
        )
        (_, ac), (_, tran) = read_extra(path)
        self.assertEqual(ac.signals[0].time, [1e3, 1e6])
        self.assertEqual(tran.signals[1].values, [0, .5])

    def test_waveview_export_table_preserves_digital_and_bus(self):
        path = self.path / "signals.dat"
        path.write_text("#format table ## [Custom WaveView] saved\n#logic 1 2\nTIME clock bus\n"
                        "0 0 00\n5e-9 1 11\n1e-8 x zz\n")
        (_, plot), = read_extra(path)
        self.assertEqual((plot.unit, plot.end), ("s", 1e-8))
        self.assertEqual([(s.kind, s.values) for s in plot.signals],
                         [("digital", ["0", "1", "x"]), ("bus", ["00", "11", "zz"])])

    def test_waveview_indexed_out_retains_analog_and_logic_codes(self):
        path = self.path / "legacy.out"
        path.write_text(";! output_format 5.3\n.time_resolution 1e-5\n"
                        ".index v(out) 0 v\n.index flag 1 l\n"
                        "0\n0 0\n1 0\n100000\n0 0.75\n1 10\n")
        (_, plot), = read_extra(path)
        self.assertEqual((plot.unit, plot.end), ("ns", 1))
        self.assertEqual([(s.kind, s.values) for s in plot.signals],
                         [("analog", [0, .75]), ("digital", ["0", "x"])])

    def test_citi_multidimensional_sweep_and_complex_projections(self):
        path = self.path / "chip.cti"
        path.write_text(
            "CITIFILE A.01.01\nNAME test\nVAR bias MAG 2\nVAR FREQ MAG 2\nDATA S[1,1] RI\n"
            "VAR_LIST_BEGIN\n1\n2\nEND\nSEG_LIST_BEGIN\nSEG 1e3 2e3 2\nSEG_LIST_END\n"
            "BEGIN\n3,4\n0,-2\n0,1\n-2,0\nEND\n"
        )
        (_, one), (_, two) = read_extra(path)
        self.assertEqual(one.sweep_parameters, {"bias": 1})
        self.assertEqual(one.signals[2].values, [5, 2])
        self.assertEqual((two.unit, two.end), ("Hz", 2e3))
        self.assertEqual(two.signals[3].values, [90, 180])

    def test_csdf_detects_hspice_suffix_and_decodes_legacy_pspice_hex_indices(self):
        path = self.path / "bandpass.ac0"
        names = ";".join(f"'V(node{i})'" for i in range(16))
        path.write_text("#H\nSOURCE='PSPICE' ANALYSIS='AC Sweep' SWEEPVAR='Frequency' NODES='16'\n"
                        f"#N\n{names}\n#C 10 2\n3 / 4:1 5 / 12:A\n#C 20 1\n0 / 3:10\n#;\n")
        (_, plot), = read_extra(path)
        self.assertTrue(handles(path))
        self.assertEqual((plot.unit, plot.start, plot.end), ("Hz", 10, 20))
        self.assertEqual({trace.name: trace.values for trace in plot.signals}["V(node9) · 幅值"], [13])
        self.assertEqual({trace.name: trace.values for trace in plot.signals}["V(node15) · Im"], [3])


if __name__ == "__main__":
    unittest.main()
