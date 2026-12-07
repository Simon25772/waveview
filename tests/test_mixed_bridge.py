"""Licensed VCS VCD to generated PWL to licensed HSPICE response."""
import math
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import tkinter as tk
from tkinter import ttk
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "Waveform Studio.app/Contents/Resources"))
from analysis_tools import sample
from file_input import load_plots
from mixed_signal import logic_stimulus, threshold_logic
from waveview import Signal, Viewer

FIXTURES = HERE / "fixtures"


class MixedBridgeTests(unittest.TestCase):
    def test_vcs_to_hspice_rc(self):
        data = load_plots(FIXTURES / "mixed_bridge.vcd")[0][1]
        signal, = data.signals
        self.assertEqual(signal.name, "toggle.drive")
        self.assertEqual(list(signal.values), ["0", "1", "0"])
        deck = logic_stimulus(signal, data.unit, data.end, 0, 1, 10e-12)
        expected = [(0, 0), (1e-9, 0), (1.01e-9, 1), (4e-9, 1), (4.01e-9, 0)]
        actual = [tuple(map(float, line[2:].split())) for line in deck.splitlines()[2:-1]]
        for (time, level), (goal, voltage) in zip(actual, expected, strict=True):
            self.assertTrue(math.isclose(time, goal, rel_tol=1e-12))
            self.assertEqual(level, voltage)
        tran = load_plots(FIXTURES / "mixed_bridge.tr0")[0][1]
        traces = {s.name: s for s in tran.signals}
        vout = traces["v(out)"]
        self.assertAlmostEqual(sample(traces["v(in)"], 2e-9), 1., places=6)
        self.assertAlmostEqual(sample(vout, 2e-9), 1 - math.exp(-.995), delta=.002)
        logic = threshold_logic(vout, .5)
        self.assertEqual(list(logic.values), ["0", "1", "0"])
        self.assertAlmostEqual(logic.time[1] * 1e9, 1.005 + math.log(2), delta=.01)
        self.assertAlmostEqual(logic.time[2] * 1e9, 4.647, delta=.02)

    def test_xcelium_spectre_live_ams_result_import(self):
        data = load_plots(FIXTURES / "mixed_ams.psf")[0][1]
        binary = load_plots(FIXTURES / "mixed_ams.tran")[0][1]
        self.assertEqual([s.name for s in binary.signals], [s.name for s in data.signals])
        self.assertEqual(len(binary.signals[0].time), 407)
        for trace, ascii_trace in zip(binary.signals, data.signals):
            for a, b in zip(trace.values, ascii_trace.values):
                self.assertAlmostEqual(a, b, places=6)
        out = next(signal for signal in data.signals if signal.name == "ams_bridge.node")
        self.assertEqual(data.unit, "s")
        self.assertAlmostEqual(data.end * 1e9, 8.)
        self.assertAlmostEqual(sample(out, 2e-9), 1.)
        self.assertAlmostEqual(sample(out, 6e-9), 0.)
        logic = threshold_logic(out, .5)
        self.assertEqual(logic.values, ["0", "1", "0"])
        self.assertAlmostEqual(logic.time[1] * 1e9, 1.005, delta=.002)
        self.assertAlmostEqual(logic.time[2] * 1e9, 4.005, delta=.002)

    def test_ambiguous_and_overlapping_inputs(self):
        with self.assertRaisesRegex(ValueError, "X 或 Z"):
            logic_stimulus(Signal("invalid", [0, 1], ["0", "x"], "digital"), "ns", 2, 0, 1, .1e-9)
        with self.assertRaisesRegex(ValueError, "间隔"):
            logic_stimulus(Signal("overlap", [0, 1, 2], ["0", "1", "0"], "digital"), "ns", 3, 0, 1, 2e-9)
        with self.assertRaisesRegex(ValueError, "节点"):
            logic_stimulus(Signal("bad node", [0], ["0"], "digital"), "ns", 1, 0, 1, .1e-9,
                           node="vdd 0")

    def test_file_menu_exports_signal_as_spice_source(self):
        try:
            root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(str(exc))
        self.addCleanup(root.destroy)
        root.withdraw()
        viewer = Viewer(root)
        viewer.open_path(FIXTURES / "mixed_bridge.vcd")
        menu = root.nametowidget(root["menu"])
        file_menu = root.nametowidget(menu.entrycget(0, "menu"))
        command = next(i for i in range(file_menu.index("end") + 1)
                       if file_menu.entrycget(i, "label") == "数字波形转 SPICE 激励…")
        file_menu.invoke(command)
        top = next(w for w in root.winfo_children() if isinstance(w, tk.Toplevel))
        button = next(w for f in top.winfo_children() for w in f.winfo_children()
                      if isinstance(w, ttk.Button))
        with TemporaryDirectory() as folder:
            path = Path(folder) / "digital_drive.inc"
            with patch("tkinter.filedialog.asksaveasfilename", return_value=str(path)):
                button.invoke()
            expected = logic_stimulus(viewer.data.signals[0], "ps", 4000, 0, 1, 10e-12)
            self.assertEqual(path.read_text(), expected)
