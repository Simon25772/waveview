"""Numeric and GUI regression checks for named markers and interval monitors."""
import math
from pathlib import Path
import sys
import tempfile
import tkinter as tk
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Waveform Studio.app/Contents/Resources"))
from monitors import crossings, interval_stats, slope
from waveview import Dataset, Signal, Viewer
from workspace_io import read_session, write_session


class MonitorTests(unittest.TestCase):
    def test_crossings_held_steps_plateaus_and_gaps(self):
        ramp = Signal("v", list(range(8)), [0., 1., 1., 2., math.nan, -1., 2., 0.])
        self.assertEqual(crossings(ramp, 1, 0, 7), [1., 5+2/3, 6.5])
        self.assertEqual(crossings(ramp, 1, 1.5, 3), [1.5])
        clock = Signal("clk", [0., 1., 3., 4., 6.], list("01x10"), "digital")
        self.assertEqual(crossings(clock, .5, 0, 6), [1., 6.])
        self.assertEqual(slope(ramp, 5.5), 3.)
        self.assertIsNone(slope(ramp, 3.5))
        self.assertIsNone(slope(clock, .5))
        jump = Signal("jump", [0., 1., 1., 2.], [0., 1., 2., 4.])
        self.assertIsNone(slope(jump, 1.))
        self.assertEqual(slope(jump, 2.), 2.)
        low, high, mean, rms = interval_stats(Signal("r", [0, 4], [0, 8]), (1, 3))
        self.assertEqual((low, high, mean), (2., 6., 4.))
        self.assertAlmostEqual(rms, math.sqrt(52/3))
        self.assertEqual(interval_stats(clock, (0, 3))[:3], (0., 1., 2/3))

    def test_drag_both_directions_monitor_updates_and_roundtrip(self):
        try:
            root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(str(exc))
        self.addCleanup(root.destroy)
        errors = []
        root.report_callback_exception = lambda *exc: errors.append(exc)
        v = Viewer(root)
        v.load(Dataset([Signal("ramp", [0, 1, 2, 3, 4], [0, 2, 4, 2, 0])], 0, 4), "ramp")
        root.update()
        m = v.monitors
        self.assertEqual(m.add(0, "x", 1), "X1")
        self.assertEqual(m.add(0, "y", 1), "Y1")
        m.open()
        root.update()
        m.add_stat()
        x = int(v.position(1))
        v.canvas.event_generate("<ButtonPress-1>", x=x, y=55)
        v.canvas.event_generate("<B1-Motion>", x=int(v.position(1.5)), y=55, state=256)
        v.canvas.event_generate("<ButtonRelease-1>", x=int(v.position(1.5)), y=55)
        root.update()
        self.assertAlmostEqual(m.settings["markers"][0]["at"], 1.5, places=2)
        # Move the threshold up by one quarter of the signal's Y range.
        y = next(value for axis, value, n in m.hits if axis=="y")
        v.canvas.event_generate("<ButtonPress-1>", x=350, y=round(y))
        v.canvas.event_generate("<B1-Motion>", x=350, y=round(y-63/4), state=256)
        v.canvas.event_generate("<ButtonRelease-1>", x=350, y=round(y-63/4))
        root.update()
        self.assertAlmostEqual(m.settings["markers"][1]["at"], 2, delta=.05)
        m.marker_table.selection_set("1")
        m.jump(1)
        a = v.cursors[0]
        m.jump(1)
        self.assertLess(a, v.cursors[0])
        v.cursors = [1, 3]
        v.draw_cursors()
        m.interval.set("ab")
        m.set_interval()
        self.assertEqual(m.stats_table.item("0", "values")[:4], ("ramp", "2", "4", "3"))
        v.capture()
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "test.wvs"
            write_session(path, v.runs, v.current)
            runs, active, _ = read_session(path)
        v.current = None
        v.runs = runs
        v.switch(active)
        m.update_table()
        self.assertEqual([item["name"] for item in m.settings["markers"]], ["X1","Y1"])
        self.assertEqual(m.stats_table.item("0", "values")[3], "3")
        self.assertFalse(errors)


if __name__ == "__main__":
    unittest.main()
