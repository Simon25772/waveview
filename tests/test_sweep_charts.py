from pathlib import Path
import sys
import tempfile
import tkinter as tk
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Waveform Studio.app/Contents/Resources"))
from hspice_import import read_hspice
from sweep_charts import build_grid, contours, factor_between
from waveview import Dataset, Signal, Viewer
from workspace_io import read_session, write_session


class SweepTests(unittest.TestCase):
    def test_grid_uses_true_parameters_irregular_coordinates_and_unit_conversion(self):
        a = Signal("v", [0, 2, 4], [0, 2, 4])
        b = Signal("v", [500, 1000, 3000], [11, 12, 16])
        self.assertEqual(factor_between("ps","ns"), .001)
        grid = build_grid([(35,b,.001),(-10,a,1)], 32)
        self.assertEqual(grid.parameters, [-10,35])
        self.assertEqual(grid.axis, [.5,1,2,3])
        self.assertEqual(grid.values, [[.5,1,2,3],[11,12,14,16]])
        with self.assertRaises(ValueError):
            build_grid([(2,a,1),(2,b,.001)],32)
        # A gap between displayed coordinates must remain a visible break.
        c = Signal("v", list(range(101)), [3]*51+[float("nan")]+[3]*49)
        grid = build_grid([(0,c,1),(2,c,1)], 9)
        self.assertTrue(grid.resampled)
        self.assertIn(None,grid.values[0])

    def test_numeric_contour_geometry(self):
        segments = list(contours([0,2],[5,9],[[0,2],[0,2]],1))
        self.assertTrue(all(p[0] == 1 for segment in segments for p in segment))
        self.assertEqual({p[1] for seg in segments for p in seg},{5,7,9})
        self.assertFalse(list(contours([0,2],[5,9],[[0,None],[0,2]],1)))

    def test_post_parameter_coordinates_and_workspace_roundtrip(self):
        # Two complete POST=2 ASCII sweeps of the same output with different gain.
        header = "0001000100010000    2001   0 1 TIME v(out) gain $&%#\n"
        with tempfile.TemporaryDirectory() as td:
            path = Path(td)/"gain.tr0"
            vals = [1,0,0,1,1,1e30,4,0,0,1,4,1e30]
            path.write_text(header+" ".join(f"{n:.5E}" for n in vals))
            results = read_hspice(path)
            self.assertEqual([d.sweep_parameters for _,d in results],[{"gain":1},{"gain":4}])
            state = dict(left=0, right=1, cursors=[None,None], selected=[0])
            path = Path(td)/"test.wvs"
            write_session(path, [(name,data,state) for name,data in results], 0)
            loaded, _, _ = read_session(path)
            self.assertEqual(loaded[1][1].sweep_parameters, {"gain":4})

    def test_live_surface_contours_and_outer_slice(self):
        try:
            root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(str(exc))
        self.addCleanup(root.destroy)
        errors=[]
        root.report_callback_exception=lambda *err: errors.append(err)
        v=Viewer(root)
        for gain, temp in ((1,25),(3,25),(2,70),(4,70)):
            sig = Signal("vo", [0,1,2], [0,gain,gain*2])
            v.load(Dataset([sig],0,2,"s",{"gain":gain,"temp":temp}),f"G{gain} T{temp}")
        chart=v.sweeps()
        root.update()
        self.assertEqual(chart.parameter.get(),"gain")
        self.assertEqual(chart.grid.parameters,[1,3])
        chart.mode.current(1)
        chart.mode.event_generate("<<ComboboxSelected>>")
        root.update()
        self.assertTrue(any(chart.canvas.type(i)=="polygon" for i in chart.canvas.find_all()))
        chart.slice.current(2)
        chart.slice.event_generate("<<ComboboxSelected>>")
        root.update()
        self.assertEqual(chart.grid.parameters,[2,4])
        chart.mode.current(2)
        chart.mode.event_generate("<<ComboboxSelected>>")
        root.update()
        self.assertGreater(len(chart.canvas.find_all()),15)
        x,y,_,_=chart.points[0]
        for action in ("<ButtonPress-1>","<ButtonRelease-1>"):
            chart.canvas.event_generate(action,x=round(x),y=round(y))
        self.assertIn("gain = 2",chart.status.cget("text"))
        self.assertFalse(errors)


if __name__ == "__main__":
    unittest.main()
