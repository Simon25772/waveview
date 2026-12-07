"""IBIS table and Liberty NLDM trace restoration."""
from pathlib import Path
import math
import sys
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Waveform Studio.app/Contents/Resources"))
from file_input import load_plots


class ModelImportTests(unittest.TestCase):
    def test_ibis_fixture_tables_and_missing_process_corners(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "chip.ibs"
            path.write_text("[IBIS Ver] 5.0\n[Model] inv\n[Power Clamp]\n0 1m NA 2m\n2 3m 2m 4m\n"
                            "[Rising Waveform]\nR_fixture = 50\n0 0 NA NA\n1n 1.8 NA NA\n[End]\n")
            (_, current), (_, rising) = load_plots(path)
            self.assertEqual((current.unit, rising.unit), ("V", "s"))
            self.assertEqual(rising.result_properties["R_fixture"], "50")
            self.assertEqual(rising.signals[0].values, [0, 1.8])
            self.assertEqual(len(rising.signals), 1)
            self.assertTrue(math.isnan(current.signals[1].values[0]))

    def test_liberty_2d_axes_inherit_template_and_preserve_condition(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "library.lib"
            path.write_text('/* Example */\nlibrary (lib) { time_unit : "1ns"; capacitive_load_unit (1,pf);\n'
                            'lu_table_template (t) { variable_1 : input_net_transition;\n'
                            'variable_2 : total_output_net_capacitance; index_1 ("0.01, 0.1");\n'
                            'index_2 ("0.1, 0.2, 0.5"); }\ncell (gate) { pin (Y) { timing () {\n'
                            'related_pin : "A"; when : "!B"; cell_rise (t) {\n'
                            'values ("0.2, 0.3, 0.5", "0.7, 0.8, 1.0"); }\n'
                            '} } } }\n')
            (title, dataset), = load_plots(path)
            self.assertEqual(title, "gate · F")
            first, second = dataset.signals
            self.assertIn("A → Y · cell_rise · !B", first.name)
            self.assertAlmostEqual(first.time[-1], 0.5e-12)
            self.assertAlmostEqual(second.values[-1], 1e-9)
