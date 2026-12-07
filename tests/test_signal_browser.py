"""GUI regressions for browsing, plotting, drag order and session restoration."""

from pathlib import Path
import sys
import tempfile
import tkinter as tk
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Waveform Studio.app/Contents/Resources"))
from waveview import Dataset, Signal, Viewer
from workspace_io import read_session, write_session


class BrowserTests(unittest.TestCase):
    def setUp(self):
        try:
            self.root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(f"Tk display unavailable: {exc}")
        self.addCleanup(self.root.destroy)
        self.errors = []
        self.root.report_callback_exception = lambda *args: self.errors.append(args)
        self.v = Viewer(self.root)
        signals = [Signal(name, [0, 1], [0, 2]) for name in
                   ("top.u.in", "top.u.out", "top.v.bias", "io.rdy", "vdd", "vss")]
        self.v.load(Dataset(signals, 0, 1), "DUT")
        self.root.update()

    def click(self, row, timestamp, state=0):
        widget = self.v.list
        _, y, _, height = widget.bbox(row)
        for binding, when in (("<ButtonPress-1>", timestamp), ("<ButtonRelease-1>", timestamp + 20)):
            widget.event_generate(binding, x=8, y=y+height//2, state=state, time=when)
        self.root.update()

    def test_drag_group_to_middle_and_restore_file(self):
        v = self.v
        v.select_none()
        self.click(0, 1000)
        self.assertEqual(v.selected_indices(), [])
        self.click(0, 1080)
        self.click(3, 2100)
        self.click(3, 2180)
        self.assertEqual(v.selected_indices(), [0, 3])
        self.click(4, 3100)
        self.click(5, 4100, state=1)
        self.assertEqual(v.browser.rows(), [4, 5])
        widget, chart = v.list, v.canvas
        _, y, _, height = widget.bbox(4)
        widget.event_generate("<ButtonPress-1>", x=8, y=y+height//2, time=5100)
        dx = chart.winfo_rootx() + v.GUTTER + 20 - widget.winfo_rootx()
        dy = chart.winfo_rooty() + 43 + v.ROW + 5 - widget.winfo_rooty()
        widget.event_generate("<B1-Motion>", x=dx, y=dy, state=256, time=5200)
        widget.event_generate("<ButtonRelease-1>", x=dx, y=dy, time=5300)
        self.root.update()
        self.assertEqual(v.selected_indices(), [0, 4, 5, 3])

        tree = v.browser.tree
        node = v.browser.scope_nodes[v.current]["top.u"]
        tree.see(node)
        tree.selection_set(node)
        self.root.update()
        v.query.set("*in")
        self.assertEqual(v.row_indices, [0])
        # Persist both the display order and the browser scope/query.
        v.capture()
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "test.wvs"
            write_session(path, v.runs, v.current)
            runs, current, _ = read_session(path)
            v.runs, v.current = runs, None
            v.switch(current)
        self.root.update()
        self.assertEqual(v.selected_indices(), [0, 4, 5, 3])
        self.assertEqual(v.scope.get(), "top.u")
        self.assertEqual(v.row_indices, [0])
        self.assertEqual(v.highlighted, {4, 5})
        self.click(0, 6100)
        v.browser.menu.invoke(1)  # Remove the highlighted signal from the chart.
        self.assertEqual(v.selected_indices(), [4, 5, 3])
        v.add_signals([Signal("top.derived.power", [0, 1], [3, 4])])
        self.assertEqual(v.selected_indices(), [4, 5, 3, 6])
        self.assertIn("top.derived", v.browser.scope_nodes[v.current])
        self.assertFalse(self.errors)

    def test_select_dataset_and_scopes_from_tree(self):
        v = self.v
        tree = v.browser.tree
        # Simulate restoring a workspace; indexing one dataset should leave
        # the others collapsed and unindexed until activated or expanded.
        v.capture()
        v.runs = list(v.runs)
        v.current = None
        v.switch(0)
        self.root.update()
        self.assertEqual(v.browser.indexed_counts[1], 0)
        dut = v.browser.scope_nodes[1][""]
        tree.focus(dut)
        tree.event_generate("<<TreeviewOpen>>")
        self.root.update()
        self.assertEqual(v.browser.indexed_counts[1], 6)
        self.assertEqual(v.current, 0)
        gate = v.browser.scope_nodes[1]["top.u"]
        tree.see(gate)
        tree.selection_set(gate)
        self.root.update()
        self.assertEqual((v.current, v.scope.get(), v.run_picker.current()), (1, "top.u", 1))
        self.assertEqual(v.row_indices, [0, 1])
        self.click(1, 1300)
        tree.selection_set(v.browser.scope_nodes[0][""])
        self.root.update()
        self.assertEqual((v.current, v.scope.get()), (0, "全部层级"))
        v.run_picker.current(1)
        v.run_picker.event_generate("<<ComboboxSelected>>")
        self.root.update()
        self.assertEqual(tree.selection(), (gate,))
        self.assertEqual(v.browser.rows(), [1])
        self.assertTrue(tree.item(tree.parent(gate), "open"))
        # Selecting the file name exposes all signals.
        tree.selection_set(dut)
        self.root.update()
        self.assertEqual(v.row_indices, list(range(6)))
        self.assertFalse(self.errors)

    def test_direct_plot_retains_native_shift_range_selection(self):
        v = self.v
        v.direct_plot.set(True)
        v.browser.change_mode()
        self.click(2, 1000)
        self.click(4, 2000, state=1)
        self.assertEqual(v.selected_indices(), [2, 3, 4])
        self.assertFalse(self.errors)


if __name__ == "__main__":
    unittest.main()
