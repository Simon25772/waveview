"""Workspace and GUI checks for named waveform panel layouts."""
import math
from pathlib import Path
import sys
import tempfile
import tkinter as tk
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Waveform Studio.app/Contents/Resources"))
from panel_layouts import move_traces, new_layouts, new_panel, reuse_tab, validate_layouts
from waveview import Signal, Viewer, demo
from workspace_io import read_session, write_session


class LayoutTests(unittest.TestCase):
    def test_move_template_and_validation(self):
        book = new_layouts([0, 1, 2], 0, 5, [None, 2])
        tab = book["tabs"][0]
        panels = tab["panels"]
        panels.append(new_panel("Group B"))
        move_traces(panels, [1, 2], 1)
        self.assertEqual(panels[0]["traces"], [0])
        self.assertEqual(panels[1]["traces"], [1, 2])
        validate_layouts(book, 3)
        source = [Signal(n, [], []) for n in ("dup", "missing", "dup")]
        target = [Signal(n, [], []) for n in ("other", "dup", "dup")]
        copied, skipped = reuse_tab(tab, source, target)
        self.assertEqual([p["traces"] for p in copied["panels"]], [[1], [2]])
        self.assertEqual(skipped, 1)
        self.assertEqual(tab["panels"][1]["traces"], [1, 2])
        panels[0]["traces"].append(1)
        with self.assertRaises(ValueError):
            validate_layouts(book, 3)
        panels[0]["traces"].pop()
        book["range"] = [math.nan, 5]
        with self.assertRaises(ValueError):
            validate_layouts(book, 3)

    def test_layout_edit_switch_zoom_and_save(self):
        try:
            root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(str(exc))
        self.addCleanup(root.destroy)
        errors = []
        root.report_callback_exception = lambda *exc: errors.append(exc)
        viewer = Viewer(root)
        chart = viewer.layouts()
        root.update()
        with patch("panel_layouts.simpledialog.askstring", return_value="Digital"):
            chart.edit_name("panel", "add")
        chart.table.selection_set(("2", "3"))
        chart.move_selected(chart.target)
        root.update()
        self.assertEqual(chart.panel_rows(), [("波形", [0, 1]), ("Digital", [2]), ("Digital", [3])])
        self.assertEqual(chart.table.set("2", "panel"), "Digital")
        chart.shift_panel(-1)
        self.assertEqual(chart.panel_rows()[0], ("Digital", [2]))
        with patch("panel_layouts.simpledialog.askstring", return_value="Inspection"):
            chart.edit_name("tab", "copy")
        root.update()
        chart.target = 1
        chart.mode.set("stack")
        chart.set_mode()
        self.assertEqual(len(chart.panel_rows()), 4)
        chart.zoom(.5)
        root.update()
        chart.canvas.event_generate("<ButtonPress-1>", x=200, y=80)
        chart.canvas.event_generate("<ButtonRelease-1>", x=200, y=80)
        root.update()
        cursor = chart.cursors[0]
        self.assertIsNotNone(cursor)
        chart.notebook.select(0)
        root.update()
        self.assertEqual(len(chart.panel_rows()), 3)
        self.assertEqual(chart.cursors[0], cursor)
        self.assertEqual(chart.right - chart.left, 10)
        chart.notebook.select(1)
        root.update()
        viewer.load(demo(), "Independent run")
        second = viewer.layouts()
        root.update()
        self.assertEqual(len(second.book["tabs"]), 1)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "wave.wvs"
            viewer.capture()
            write_session(path, viewer.runs, viewer.current)
            runs, _, _ = read_session(path)
            viewer.current = None
            viewer.runs = runs
            viewer.switch(0)
            restored = viewer.layouts()
        root.update()
        self.assertEqual(restored.tab["name"], "Inspection")
        self.assertEqual([p["name"] for p in restored.panels], ["Digital", "波形"])
        self.assertEqual(len(restored.panel_rows()), 4)
        self.assertEqual(restored.cursors[0], cursor)
        self.assertEqual(restored.right - restored.left, 10)
        viewer.add_signals([Signal("derived", [0, 1], [3, 4])])
        self.assertIs(viewer.layouts(), restored)
        self.assertTrue(restored.table.exists("4"))
        self.assertFalse(errors)


if __name__ == "__main__":
    unittest.main()
