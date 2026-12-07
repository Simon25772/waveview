"""Cadence OCEAN run manifests and Spectre result listing."""
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Waveform Studio.app/Contents/Resources"))
from batch_tcl import Interpreter
from file_input import load_plots


class ADEImportTests(unittest.TestCase):
    def test_nested_manifest_reopens_the_catalogued_operations_and_conditions(self):
        with TemporaryDirectory() as folder:
            area = Path(folder)
            author = area / "psf"
            author.mkdir()
            manifest = author / "runObjFile"
            manifest.write_text(
                'HEADER\n"PSFversion" "1.00"\nTYPE\nVALUE\n'
                '"Root" "runObject" ( ("") "" ("rr") )\n'
                '"rr=1000" "runObject" ( () "Root" ("temp") ) PROP( "rr" 1000 )\n'
                '"rr=1000/temp=27" "runObject" ( ("../cold/psf/logFile") "rr=1000" () ) PROP( "temp" 27 )\n'
                '"rr=1000/temp=70" "runObject" ( ("../hot/psf/logFile") "rr=1000" () ) PROP( "temp" 70 )\n'
                'END\n'
            )
            for corner, voltage in (("cold", .5), ("hot", .55)):
                result = area / corner / "psf"
                result.mkdir(parents=True)
                (result / "logFile").write_text('HEADER\nTYPE\nVALUE\n"op" "analysisInst" '
                                                '( "dc" "measure.dc" "PSF" "" () "DC operating point" )\nEND\n')
                (result / "measure.dc").write_text(f'HEADER\n"analysis name" "op"\nTYPE\n"V" FLOAT DOUBLE '
                                                  f'PROP("units" "V")\nVALUE\n"out" "V" {voltage}\nEND\n')
                (result / "ignored.dc").write_text("unlisted legacy data")
            plots = load_plots(manifest)
            self.assertEqual(len(plots), 2)
            self.assertEqual([data.sweep_parameters for _, data in plots],
                             [{"rr": 1000., "temp": 27.}, {"rr": 1000., "temp": 70.}])
            self.assertIs(plots[0][1].sweep_family[1], plots[1][1])
            call = Interpreter().tk.call
            handle = call("sx_open_sim_file_read", str(manifest))
            self.assertEqual(call("sx_get_sweep_parameters", handle), ("rr", "temp"))
            self.assertEqual(call("sx_get_num_sweeps", handle), 2)
            (_, data), = load_plots(area / "hot/psf/logFile")
            self.assertEqual(data.operating_points["out"]["V"].value, .55)
