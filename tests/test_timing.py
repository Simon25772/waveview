"""Regression checks for causal edge pairing, unknown intervals, and jitter units."""
import math
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Waveform Studio.app/Contents/Resources"))
from timing_tools import describe, edge_runs, jitter, propagation_delay
from waveview import Signal


def logic(times, states):
    return Signal("logic", times, list(states), "digital")


class TimingTests(unittest.TestCase):
    def test_delay_does_not_reuse_target_or_pair_across_unknowns(self):
        a = logic([0, 1, 2, 3, 4, 6, 7, 9], "01010101")
        b = logic([0, 3.5, 4.5, 6.2, 6.5, 7, 8, 9.25], "010x0101")
        inputs, _ = edge_runs(a, (0, 10), True)
        outputs, _ = edge_runs(b, (0, 10), True)
        delays = propagation_delay(inputs, outputs)
        self.assertEqual([(x, value) for _,x,value in delays], [(3,.5), (9,.25)])

    def test_opposite_edges_and_boundary_interpolation(self):
        a = Signal("ramp", [0, 4], [0, 2])
        b = Signal("inverter", [0, 4], [3, -1])
        source, _ = edge_runs(a, (1, 3), True, .5)
        target, _ = edge_runs(b, (1, 3), False, 1)
        self.assertEqual(propagation_delay(source, target), [(1,1,1)])
        digital, _ = edge_runs(logic([0,1,3], "010"), (1,3), True)
        self.assertEqual(digital[0].edges, [1])

    def test_jitter_against_explicit_reference(self):
        a = logic([0, 1, 2, 12, 13, 21, 22, 31], "01010101")
        runs, _ = edge_runs(a, (0, 32), True)
        series, nominal = jitter(runs, 10)
        self.assertEqual(nominal, 10)
        self.assertEqual([v for _,_,v in series["周期误差"]], [1,-1,0])
        self.assertEqual([v for _,_,v in series["相邻周期差"]], [-2,1])
        self.assertEqual([v for _,_,v in series["时间间隔误差 TIE"]], [0,1,0,0])
        self.assertAlmostEqual(describe(series["周期误差"])[2], math.sqrt(2/3))
        self.assertEqual(jitter(runs)[1], 10)

    def test_jitter_resets_at_unknown_segment(self):
        a = logic([0,1,2,3,4,5,8,11,12,13], "01010z0101")
        runs, _ = edge_runs(a, (0,15), True)
        rows, period = jitter(runs)
        self.assertEqual(period, 2)
        self.assertEqual(rows["相邻周期差"], [])
        self.assertEqual([v for _,_,v in rows["时间间隔误差 TIE"]], [0,0,0,0])

    def test_no_edges_fabricated_inside_analog_gaps(self):
        a = Signal("dropout", [0,1,2,3,4,5,6], [0,1,math.nan,0,1,0,1])
        runs, threshold = edge_runs(a, (0,6), True)
        self.assertEqual(threshold, .5)
        self.assertEqual([r.edges for r in runs], [[.5], [3.5,5.5]])
        self.assertEqual(jitter(runs)[1], 2)


if __name__ == "__main__":
    unittest.main()
