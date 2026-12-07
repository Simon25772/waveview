"""CircuitCheck parsing and normalized time coordinates."""
from pathlib import Path
from tempfile import TemporaryDirectory
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Waveform Studio.app/Contents/Resources"))
from circuit_check import export_soa, parse_soa


REPORT = """***-----------------  voltage_rule    -------------------***
Element : (mux1.driver) of model : 'MOD' in sub : 'buf',
violates constraint : '(vgs, -2, 2, 3)'
@ the following time window(s) :
{
  Time Window #1 : (4.5, 9.25) --> time span=4.75 ns
  Peak constraint values : low @(-1.0), high @(3.500)
}
{
  Time Window #2 : (13, 21) --> time span=8 ns
}
"""


class CircuitCheckTests(unittest.TestCase):
    def test_soa_records_keep_rule_scope_window_peaks_and_times(self):
        first, second = tuple(parse_soa(REPORT.splitlines()))
        self.assertEqual((first.rule, first.instance, first.model, first.circuit, first.window),
                         ("voltage_rule", "mux1.driver", "MOD", "buf", 1))
        self.assertAlmostEqual(first.start, 4.5e-9, 17)
        self.assertAlmostEqual(first.stop, 9.25e-9, 17)
        self.assertEqual((first.low, first.high, second.low, second.high), (-1.0, 3.5, None, None))
        with TemporaryDirectory() as folder:
            path = Path(folder) / "report.csv"
            export_soa(path, (first, second))
            self.assertIn("window,start_s,stop_s,low,high", path.read_text())
