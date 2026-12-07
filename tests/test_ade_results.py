"""Corner tables from real HSPICE results and heterogeneous datasets."""
import csv
import sys
import tempfile
import tkinter as tk
import unittest
from pathlib import Path
from tkinter import ttk
from unittest.mock import patch

RESOURCES = Path(__file__).resolve().parents[1] / "Waveform Studio.app/Contents/Resources"
sys.path.insert(0, str(RESOURCES))
from ade_results import results, sources, OPERATIONS
from file_input import load_plots
from waveview import Dataset, Signal, Viewer


class CornerResultsTests(unittest.TestCase):
    def test_hspice_aging_fixture_and_baseline(self):
        plots = load_plots(RESOURCES / "aging_divider.tr0")
        corners = sources(plots[2][1])
        rows = results(corners, "v(out)", lower=.49, baseline=1)
        self.assertEqual([row.corner for row in rows], ["age=0.0", "age=1.0", "age=5.0"])
        self.assertEqual([row.status for row in rows], ["通过", "通过", "超限"])
        for age, row in zip((0, 1, 5), rows):
            self.assertAlmostEqual(row.value, 1 / (2 + age * .02))
            self.assertAlmostEqual(row.delta, row.value - rows[1].value)
            self.assertAlmostEqual(row.percent, 100 * row.delta / rows[1].value)

    def test_scalar_measure_table_and_available_sample_ranges(self):
        names = [Signal("delay", [1, 2, 3], [0, float("nan"), 1.25])]
        rows = results(sources(Dataset(names, 1, 3, "alter")), "delay", upper=1.2)
        self.assertEqual([row.status for row in rows], ["通过", "无数据", "超限"])
        self.assertIsNone(rows[2].percent)
        traces = [Signal("out", [0, 2], [1., 3.])]
        corners = sources(Dataset(traces, 0, 2))
        self.assertEqual(results(corners, "out", OPERATIONS[1], coordinate=.5)[0].value, 1.5)
        self.assertIsNone(results(corners, "out", OPERATIONS[1], coordinate=5)[0].value)
        with self.assertRaises(ValueError):
            results(corners, "out", lower=10, upper=1)

    def test_example_menu_and_csv_export(self):
        try:
            root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(str(exc))
        self.addCleanup(root.destroy)
        root.withdraw()
        viewer = Viewer(root)
        main_menu = root.nametowidget(root["menu"])
        file_menu = root.nametowidget(main_menu.entrycget(0, "menu"))
        command = next(i for i in range(file_menu.index("end") + 1)
                       if file_menu.entrycget(i, "label") == "电阻寿命角点示例")
        file_menu.invoke(command)
        top = next(w for w in root.winfo_children() if isinstance(w, tk.Toplevel))
        controls = top.winfo_children()[0].winfo_children()
        selection = next(w for w in controls if isinstance(w, ttk.Combobox))
        selection.set("v(out)")
        _, lower, _ = [w for w in controls if type(w) is ttk.Entry]
        lower.insert(0, ".49")
        compute, export = [w for w in controls if isinstance(w, ttk.Button)]
        compute.invoke()
        tree = next(w for container in top.winfo_children() for w in container.winfo_children()
                    if isinstance(w, ttk.Treeview))
        self.assertEqual([tree.item(item, "values")[-1] for item in tree.get_children()],
                         ["通过", "通过", "超限"])
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "report.csv"
            with patch("ade_results.filedialog.asksaveasfilename", return_value=str(target)):
                export.invoke()
            with target.open(encoding="utf-8-sig", newline="") as stream:
                rows = list(csv.DictReader(stream))
            self.assertEqual(rows[-1]["检查"], "超限")
            self.assertAlmostEqual(float(rows[-1]["数值"]), 1 / 2.1)


if __name__ == "__main__":
    unittest.main()
