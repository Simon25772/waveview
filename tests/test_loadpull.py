"""Load-pull geometry from HSPICE HB phasors and known scalar Γ fields."""
import csv
import math
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "Waveform Studio.app/Contents/Resources"))
from equation_builder import evaluate
from file_input import load_plots
from formula_sweeps import bind_groups
from loadpull import contour_paths, export_paths, grid_samples, measured_grid
from waveview import Dataset, Signal


class LoadPull(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = load_plots(ROOT / "tests/reference/hb_2d.hb0")[0][1]
        cls.runs = cls.data.sweep_family

    def test_hspice_reflections_and_power_match_independent_rlc_model(self):
        grid = measured_grid(self.runs, "i(vsense)", "v(out)", (1,), "i(vsense)", "v(out)",
                             50, "cpwrcontour", "mag")
        self.assertEqual(len(self.runs), 25)
        self.assertEqual([len(grid.rows), len(grid.columns)], [5, 5])
        omega = 2 * math.pi * 1e6
        for i, inductance in enumerate(grid.rows):
            for j, resistance in enumerate(grid.columns):
                load = complex(resistance, omega*inductance - 1/(omega*3.18309886184e-9))
                gamma = (load-50)/(load+50)
                self.assertLess(abs(grid.gamma[i][j]-gamma), 1.5e-5)
                # 1 V peak open-circuit sinusoid, 50 Ohm Thevenin resistance.
                self.assertAlmostEqual(grid.values[i][j], .5*resistance/abs(load+50)**2, delta=1e-8)
        # A straight chord between samples underestimates the exact squared radius.
        # The variance identity bounds the deviation in P by triangle diameter^2 / (8 R).
        bound = max(max(abs(a-b) for a in corners for b in corners)**2/400
                    for i in range(4) for j in range(4)
                    for corners in ([grid.gamma[i][j], grid.gamma[i+1][j],
                                     grid.gamma[i][j+1], grid.gamma[i+1][j+1]],))
        for level, path in contour_paths(grid):
            for z in path:
                residual = (1-abs(z)**2)/400 - level
                self.assertGreaterEqual(residual, -6e-9)
                self.assertLessEqual(residual, bound)
        for expr in ("cPwrContour(i(vsense),v(out),1)", "reflectionContour(i(vsense),v(out),1)"):
            result = evaluate(expr, self.data)
            self.assertTrue(all(m.kind == "complex" for m in result.family_members))
            self.assertTrue(all(m.time[0] == 0 and m.time[-1] > 0 for m in result.family_members))

    def test_scalar_contours_affine_field_and_csv(self):
        plots = []
        for x in [-.9, -.4, .2, .8]:
            for y in [-.8, .05, .7]:
                s = Signal("field", [0.], [.2+x+.5*y])
                plots.append(("PSS", Dataset([s], 0, 0, "Hz", {"gamma_real":x, "gamma_imag":y})))
        data = bind_groups(plots)[0][1]
        result = evaluate("loadpull(field,.3,-.3,3,off)", data)
        paths = []
        for label, curve in zip(result.family_labels, result.family_members):
            level = float(label.partition(" · ")[0])
            self.assertTrue(all(abs(.2+v.real+.5*v.imag-level) < 2e-12 for v in curve.values))
            paths.append((level, curve.values))
        self.assertEqual(sorted({level for level, curve in paths}), [-.3, 0., .3])
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "contour.csv"
            export_paths(path, paths, "W")
            with path.open(encoding="utf-8-sig", newline="") as f:
                rows = list(csv.DictReader(f))
            self.assertEqual(len(rows), sum(len(curve) for _,curve in paths))
            self.assertEqual(rows[0]["unit"], "W")
            self.assertEqual(float(rows[0]["gamma_real"]), paths[0][1][0].real)
        closed = evaluate("loadpull(field,0,0,1,on)", data)
        for m in closed.family_members:
            self.assertEqual(m.values[0], m.values[-1])

    def test_missing_cells_and_invalid_parameters(self):
        records = [(j,i,complex(i,j),j+.5*i) for j in range(4) for i in range(3)
                   if (j,i) != (1,2)]
        grid = grid_samples(records)
        for level, path in contour_paths(grid, 1, 2.7, 9):
            self.assertTrue(all(abs(v.imag+.5*v.real-level)<4e-12 for v in path))
        for expr in ("cPwrContour(i(vsense),v(out),6)", "loadpull(n0)",
                     "reflectionContour(i(vsense),v(out),1,i(vsense),v(out),1,0,2,0)",
                     "cPwrContour(i(vsense),v(out),1,i(vsense),v(out),2,0,2.5)"):
            with self.subTest(expr=expr), self.assertRaises(ValueError):
                evaluate(expr,self.data)


if __name__ == "__main__":
    unittest.main()
