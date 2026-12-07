"""Round-trip and numeric regressions for the app's waveform formats."""
import io
import math
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Waveform Studio.app/Contents/Resources"))
from analysis_tools import measure, spectrum
from mixed_signal import analog_codes, threshold_logic, write_vcd
from rf_tools import read_network
from waveview import Dataset, Signal, demo, read_csv, read_vcd
from workspace_io import export_samples, read_session, write_session


class WaveformTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def test_sample_csv_roundtrip_restores_logic_width_and_empty_traces(self):
        data = demo()
        data.signals.append(Signal("unused", [], [], "digital"))
        file = self.root / "events.csv"
        export_samples(file, data, data.signals)
        self.assertEqual(read_csv(file), data)

    def test_csv_axis_and_vcd_zero_extension(self):
        csv = self.root / "signal.csv"
        csv.write_text("time [us],A\n0,0\n1,1\n")
        self.assertEqual(read_csv(csv).unit, "us")
        file = self.root / "states.vcd"
        file.write_text("$timescale 10 ps $end\n$var wire 4 # state $end\n"
                        "$enddefinitions $end\n#0\nb1 #\n#2\nbz #")
        data = read_vcd(file)
        self.assertEqual(data.signals[0].values, ["0001", "zzzz"])
        out = io.StringIO()
        write_vcd(out, data.signals, data)
        file.write_text(out.getvalue())
        rebuilt = read_vcd(file)
        self.assertEqual(rebuilt.unit, "fs")
        self.assertEqual(rebuilt.signals[0].time, [0, 20000])
        self.assertEqual(rebuilt.signals[0].values, data.signals[0].values)

    def test_session_preserves_shared_coordinates_unknowns_and_basket(self):
        times = [0, 1, 2]
        data = Dataset([Signal("rf", times, [-math.inf, 0, 1]),
                        Signal("clk", times, ["1", "x", "z"], "digital")], 0, 2)
        view = dict(left=.25, right=1.75, cursors=[.4, 1.2], selected=[1])
        file = self.root / "saved.wvs"
        write_session(file, [["run", data, view]], 0, [(0, 1)])
        runs, active, basket = read_session(file)
        self.assertEqual((runs, active, basket), ([["run", data, view]], 0, [(0, 1)]))
        self.assertIs(runs[0][1].signals[0].time, runs[0][1].signals[1].time)

    def test_conversion_and_weighted_step_measurement(self):
        analog = Signal("in", [0, 4], [-1, 1])
        logic = threshold_logic(analog, 0)
        self.assertEqual(logic.time, [0, 2])
        converted = analog_codes(logic, 2, 4)
        measurements = {label: value for label, value, unit in measure(converted, (0, 4), "s")}
        self.assertAlmostEqual(measurements["加权平均值"], 1)
        self.assertAlmostEqual(measurements["有效值 RMS"], math.sqrt(2))

    def test_touchstone_two_port_order_and_units(self):
        file = self.root / "filter.s2p"
        file.write_text("# MHz S RI R 50\n1 0 0 0.5 0\n 0.1 0 0.2 0\n")
        data = read_network(file)[0][1]
        sigs = {s.name: s for s in data.signals}
        self.assertEqual(sigs["S(2,1) · Re"].values, [.5])
        self.assertEqual(sigs["S(1,2) · Re"].values, [.1])
        self.assertEqual(data.start, 1e6)
        self.assertEqual(data.unit, "Hz")

    def test_fft_frequency_and_amplitude_with_nanosecond_axis(self):
        times = list(range(64))
        signal = Signal("tone", times, [2*math.sin(2*math.pi*i/8) for i in times])
        frequency = spectrum(signal, (0, 63), "ns", "矩形窗").signals[0]
        peak = max(range(len(frequency.values)), key=frequency.values.__getitem__)
        self.assertAlmostEqual(frequency.time[peak], 125e6)
        self.assertAlmostEqual(frequency.values[peak], 2)


if __name__ == "__main__":
    unittest.main()
