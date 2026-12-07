"""Waveform-browser file operations exercised in a live Tk instance."""
from pathlib import Path
import sys
import tempfile
import tkinter as tk
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Waveform Studio.app/Contents/Resources"))
from desktop_settings import Preferences
from waveview import Viewer


class BrowserFileTests(unittest.TestCase):
    def setUp(self):
        area = tempfile.TemporaryDirectory()
        self.addCleanup(area.cleanup)
        self.area = Path(area.name)
        self.config = patch.dict("os.environ", {"WAVEFORM_STUDIO_PREFS": str(self.area / "prefs.json")})
        self.config.start()
        self.addCleanup(self.config.stop)
        self.root = tk.Tk()
        self.addCleanup(self.root.destroy)
        self.viewer = Viewer(self.root)
        self.root.withdraw()
        self.browser = self.viewer.browser

    def open(self, name):
        source = self.area / name
        source.write_text("time,clk,out\n0,0,1\n1,1,2\n")
        self.assertTrue(self.viewer.open_path(source))
        self.root.update()
        return source

    def test_siglist_and_filter_pinning(self):
        self.open("alpha.csv")
        v = self.viewer
        v.selected = {0}
        target = self.area / "selection.sig"
        self.assertTrue(self.browser.save_siglist(target))
        self.assertEqual(target.read_text(), "signal = clk\n")
        v.selected.clear()
        self.assertTrue(self.browser.open_siglist(target))
        self.assertEqual(v.selected_indices(), [0])
        v.query.set("out")
        v.list.selection_set(0)
        self.browser.pin_signals()
        v.query.set("clk")
        self.assertEqual(v.row_indices, [0, 1])
        self.browser.store_filter("clock", "cl*")
        self.browser.toggle_fixed_filter()
        self.open("beta.csv")
        self.assertEqual(v.query.get(), "clk")
        self.assertEqual(Preferences(v).signal_filters, {"clock":"cl*"})

    def test_group_gathers_matching_signals_and_roundtrips_bookmark(self):
        source = self.open("alpha.csv")
        self.open("beta.csv")
        v = self.viewer
        first, last = len(v.runs) - 2, len(v.runs) - 1
        self.browser.set_file_group((first, last), "corners")
        self.assertEqual(self.browser.collect_group([0]), 2)
        self.assertEqual(v.basket[-2:], [(first, 0), (last, 0)])
        self.assertEqual(self.browser.collect_group([0]), 0)
        self.browser.mirror_group([0], "only")
        v.switch(first)
        self.assertEqual(v.selected_indices(), [0])
        v.preferences.bookmarks["run"] = str(source)
        v.preferences.save()
        self.assertEqual(Preferences(v).bookmarks["run"], str(source))
        self.assertTrue(v.preferences.manage_bookmarks().winfo_exists())

    def test_marching_refreshes_an_inactive_source_without_switching_files(self):
        source = self.open("alpha.csv")
        v = self.viewer
        tracked = v.current
        self.browser.start_marching(.1, 2)
        self.open("beta.csv")
        shown = v.current
        source.write_text("time,clk,out\n0,0,1\n1,1,2\n2,0,4\n")
        wait = tk.BooleanVar(self.root)
        self.root.after(340, lambda:wait.set(True))
        self.root.wait_variable(wait)
        self.assertEqual(v.current, shown)
        self.assertEqual(v.runs[tracked][1].signals[1].values, [1., 2., 4.])
        self.assertIsNone(self.browser.march_id)
