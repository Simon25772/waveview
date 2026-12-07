"""SPICE listing diagnostics and structural netlist rules."""
from pathlib import Path
from tempfile import TemporaryDirectory
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Waveform Studio.app/Contents/Resources"))
from batch_tcl import Interpreter
from spice_lint import export_report, lint_local, read_lint_report
from netlist_probe import read_netlist


class SpiceLintTests(unittest.TestCase):
    def setUp(self):
        workspace = TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.root = Path(workspace.name)

    def test_read_native_log_variants(self):
        report = self.root / "report.log"
        report.write_text(
            "WARNING[PNR]: [/scratch/fixture.sp:4] {scope_device=XU.R2} resistance (0) non-positive : 'XU.R2'\n"
            "WARNING[DFN]: [/scratch/fixture.sp:4] {scope_signal=XU.dead} node 'XU.dead' is dc floated\n"
            '  **error** (bad.sp:4) Definition of model/subckt "missing" is not found for the element "xf".\n'
            'ERROR (SFE-23):\n  "input.scs" 4: invalid model reference\n'
            '    ERROR (SFE-23): "invalid.scs" 3: The instance `R0\' references an undefined model.\n'
        )
        rows = read_lint_report(report)
        self.assertEqual([(row.code, row.line, row.object) for row in rows],
                         [("PNR", 4, "XU.R2"), ("DFN", 4, "XU.dead"), ("HSPICE", 4, "xf"),
                          ("SFE-23", 4, ""), ("SFE-23", 3, "R0")])
        call = Interpreter().tk.call
        self.assertEqual(call("wvs_read_spice_diagnostics", str(report))[0][:5],
                         ("WARNING", "PNR", "/scratch/fixture.sp", 4, "XU.R2"))
        export = self.root / "out.csv"
        export_report(export, rows)
        self.assertIn("HSPICE,bad.sp,4,xf", export.read_text())

    def test_local_rules_reference_actual_hierarchy(self):
        deck = self.root / "fixture.sp"
        deck.write_text("* fixture\n.subckt c in g\nR1 in in 1k\nC1 in g -5p\n.ends\nX0 top 0 c\n"
                        "X1 top 0 missing\nR5 lone 0 1k\n.end\n")
        rows = lint_local(read_netlist(deck))
        self.assertEqual({(row.code, row.object) for row in rows},
                         {("TSD", "X0/R1"), ("PNC", "X0/C1"), ("XREF", "X1"), ("DGN", "lone")})
        call = Interpreter().tk.call
        call("sx_import_design", "-spice", str(deck))
        self.assertEqual(len(call("wvs_spice_lint")), 4)
