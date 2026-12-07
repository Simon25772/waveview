"""ACE design handles and conservative linear SPICE flattening."""
from pathlib import Path
from tempfile import TemporaryDirectory
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Waveform Studio.app/Contents/Resources"))
from batch_tcl import Interpreter
from flat_spice import flatten, write_flat_spice
from netlist_probe import read_netlist
from waveview import Dataset, Signal


SOURCE = """* local hierarchy
.subckt FILTER input output g PARAMS: rval=1k cv=1p
R1 input internal 'rval'
C1 internal g 'cv'
Vsense internal output DC 0
Fcopy follower g Vsense 2
Rlocal follower g 1k
.ends
.param resist=2k
V1 in 0 DC 0 AC 1 PWL(0 0 2n 1 4n 1)
XU in out 0 FILTER PARAMS: rval='resist*2' cv=2p
Rload out 0 5k
.tran 1n 5n
.end
"""


class TclDesignTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.spice = self.root / "hierarchy.sp"
        self.spice.write_text(SOURCE)

    def test_flat_spice_passes_ports_through_and_preserves_parameters_and_control_source(self):
        graph = read_netlist(self.spice)
        result = flatten(graph)
        self.assertEqual(result.notes, [])
        self.assertEqual(len(result.statements), 7)
        self.assertEqual(result.names[("out",)], "out")
        self.assertIn("in n__XU__internal 4000", result.deck())
        self.assertTrue(any(statement.startswith("F") and " V__" in statement for statement in result.statements))
        self.assertIn("* CONTROL OMITTED:", result.deck())
        self.assertIn(" AC 1 PWL(", result.deck())
        output = self.root / "flat.sp"
        write_flat_spice(output, graph)
        loaded = read_netlist(output)
        self.assertEqual(len(loaded.scopes), 1)
        self.assertEqual(len(loaded.scopes[()].cell.devices), 7)
        with self.assertRaisesRegex(ValueError, "输入网表"):
            write_flat_spice(self.spice, graph)
        self.assertEqual(self.spice.read_text(), SOURCE)

    def test_missing_include_and_unsupported_device_reported_before_default_export(self):
        self.spice.write_text("* missing sections\n.include lost.spi\nRload x 0 1k\nD1 x 0 foo\n.end\n")
        graph = read_netlist(self.spice)
        out = self.root / "flat.sp"
        with self.assertRaisesRegex(ValueError, "lost.spi"):
            write_flat_spice(out, graph)
        self.assertFalse(out.exists())
        result = write_flat_spice(out, graph, partial=True)
        self.assertEqual(len(result.statements), 1)
        self.assertIn("D1", out.read_text())

    def test_native_object_and_local_connectivity_queries(self):
        interpreter = Interpreter()
        call = interpreter.tk.call
        self.assertEqual(call("sx_current_design"), "NULL")
        call("sx_design_dir", str(self.root))
        handle = call("sx_import_design", "-design", "filter", "-spice", self.spice.name)
        self.assertEqual(call("sx_is_obj", handle), 1)
        self.assertEqual(call("sx_current_design", "filter"), handle)
        self.assertEqual(call("sx_get_instance_definition", "XU"), "FILTER")
        self.assertEqual(float(call("sx_get_instance_parameter", "XU", "rval")), 4000)
        call("sx_design_scope", "topcell/XU")
        self.assertEqual(float(call("sx_get_instance_parameter", "R1", "r")), 4000)
        assert "XU/output" in call("sx_trace_connection", "output")
        pins = call("sx_dump_connections", "output")
        self.assertTrue(any(row[:2] == ("Rload", "+") for row in pins))
        dataset = Dataset([Signal("v(out)", [0], [0])], 0, 0, "s")
        interpreter.current = interpreter.add(Path("sample"), "sample", dataset)
        source, = call("sx_design_signal", "output")
        self.assertEqual(call("sx_get_wave_fullname", source), "v(out)")
        result = call("wvs_export_flat_spice", str(self.root / "tcl-flat.sp"))
        self.assertEqual(int(result), 7)
        oracled = self.root / "native-style.sp"
        self.assertEqual(call("sx_write_flatten_netlist", str(oracled)), "")
        self.assertIn("XU/R1 (hierarchy.sp:3)", oracled.read_text())
        self.assertEqual(call("sx_get_wave_schematic_name", source), "XU/output")
        self.assertEqual(call("sx_show_parasitic", "output")[0][:4], ("Rload", "R", "0", 5000.))
        self.assertIn(("Rload", "r", "5k", 5000., "hierarchy.sp:12"), call("sx_param_report", "output"))

    def test_hierarchy_port_mapping_and_passive_path(self):
        call = Interpreter().tk.call
        call("sx_import_design", "-spice", str(self.spice))
        call("sx_design_scope", "topcell/XU")
        self.assertEqual(call("wvs_design_ports"), (("input", "in", "in"), ("output", "out", "out"),
                                                    ("g", "0", "0")))
        self.assertEqual(call("wvs_trace_passive_path", "input", "output"),
                         (("in", "XU/R1", "XU/internal"), ("XU/internal", "XU/C1", "0"),
                          ("0", "Rload", "out")))
        self.assertEqual(call("wvs_trace_passive_path", "input", "input"), "")

    def test_partial_export_avoids_dangling_current_control(self):
        self.spice.write_text("* uncertain stimulus\nVref x 0 SINEFILE(file)\nF1 y 0 Vref 2\nR1 y 0 1k\n.end\n")
        result = flatten(read_netlist(self.spice))
        self.assertEqual(result.statements, ["R1 y 0 1000"])
        self.assertTrue(any("F1" in note and "Vref" in note for note in result.notes))

    def test_mos_width_length_reports_resolved_geometry(self):
        self.spice.write_text("* MOS inspection\n.param w0=1u\nM1 d g 0 0 NMOS w='2*w0' l=.5u m=3\n.end\n")
        call = Interpreter().tk.call
        call("sx_import_design", "-design", "mos", "-spice", str(self.spice))
        ((name, width, length, multiplier),) = call("sx_report_net_wl", "d")
        self.assertEqual(name, "M1")
        self.assertAlmostEqual(float(width), 2e-6)
        self.assertAlmostEqual(float(length), .5e-6)
        self.assertEqual(float(multiplier), 3)
        from design_reports import parameter_rows

        rows = list(parameter_rows(read_netlist(self.spice), (), mos_only=True))
        self.assertEqual([(row[0], row[1], row[3]) for row in rows],
                         [("M1", "w", 2e-6), ("M1", "l", .5e-6), ("M1", "m", 3.)])

    def test_bind_design_to_waveform_file_and_handle(self):
        interpreter = Interpreter()
        call = interpreter.tk.call
        design = call("sx_import_design", "-spice", str(self.spice))
        path = Path(__file__).with_name("fixtures") / "mixed_bridge.tr0"
        source = call("sx_bind_waveform", design, str(path.resolve()))
        self.assertIn(source, interpreter.files)
        alternate = Dataset([Signal("v(out)", [0], [7])], 0, 0, "s")
        other = interpreter.add(Path("other"), "other", alternate)
        interpreter.current = other
        matched, = call("sx_design_signal", "out")
        self.assertEqual(interpreter.waves[matched][0], source)
        self.assertEqual(call("sx_bind_waveform", design, other), "")
        matched, = call("sx_design_signal", "out")
        self.assertEqual(interpreter.waves[matched][0], other)
        self.assertEqual(call("sx_bind_waveform", design, str(path.resolve())), "")
        self.assertEqual(call("sx_bind_waveform", design, "missing.raw")[0], "NULL")


if __name__ == "__main__":
    unittest.main()
