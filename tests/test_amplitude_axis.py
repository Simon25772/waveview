import math
from pathlib import Path
import sys
import tkinter as tk
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Waveform Studio.app/Contents/Resources"))
from amplitude_axis import draw_clipped, valid_axes
from waveview import Dataset, Signal, Viewer


class ClipTests(unittest.TestCase):
    def test_clip_in_log_space_and_no_bridge_at_nonpositive_values(self):
        lines = []
        class Recorder:
            def plot_points(self, path, color):
                lines.append(list(path))
        draw_clipped(Recorder(), [(0, .1), (1, 10), (2, 1000), (3, -1), (4, 10)],
                     1, 100, True, 0, "")
        self.assertEqual(len(lines), 2)
        for line in lines:
            self.assertTrue(all(20 <= y <= 83 for y in line[1::2]))
        self.assertAlmostEqual(lines[0][0], .5)
        self.assertAlmostEqual(lines[0][-2], 1.5)
        self.assertEqual(lines[1], [4, 51.5])

    def test_marker_transform_on_manual_log_track(self):
        try:
            root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(str(exc))
        self.addCleanup(root.destroy)
        v = Viewer(root)
        sig = Signal("s", [0, 1, 2, 3], [-1, 1, 10, 100])
        v.load(Dataset([sig], 0, 3), "gain")
        root.update()
        v.yscales["0"] = {"scale": "log", "limits": [1, 100]}
        v.draw()
        v.monitors.add(0, "y", 10)
        root.update()
        y = next(pos for axis, pos, i in v.monitors.hits if axis == "y")
        self.assertAlmostEqual(y, 43 + 51.5)
        self.assertAlmostEqual(v.monitors.y_value(0, y), 10)
        self.assertTrue(valid_axes(v.yscales, [sig]))
        self.assertFalse(valid_axes({"0":{"scale":"log","limits":[-1,100]}}, [sig]))
        v.load(Dataset([sig], 0, 3), "another")
        self.assertFalse(v.yscales)
        v.switch(1)
        self.assertEqual(v.yscales["0"]["limits"], [1,100])


if __name__ == "__main__":
    unittest.main()
