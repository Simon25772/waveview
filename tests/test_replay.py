"""Measurement definitions retain source units, analysis conventions and missing rows."""
import math
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Waveform Studio.app/Contents/Resources"))
from waveview import Signal, Dataset
from replay_tools import GROUP, read_recipes, replay, write_recipes


def definition(metric, kind="analog", unit="ns", param=None, bounds=None):
    return dict(name=metric, metric=metric, signal="out", kind=kind, unit=unit,
                range=bounds,threshold=None,parameter=param,amplitude="dB")


def run(times, values, kind="analog", unit="ns"):
    return ["sweep", Dataset([Signal("out",times,values,kind)], times[0],times[-1],unit),None]


class ReplayTests(unittest.TestCase):
    def test_pulses_unknowns_clipping_and_unit_replay(self):
        samples=[0,1,3,4,4.5,5,6,7,9]
        states=list("010101x01")
        specs=[definition("平均高脉宽","digital"),definition("高毛刺数","digital",param=1)]
        runs=[run(samples,states,"digital"),run([t/1000 for t in samples],states,"digital","us")]
        rows=replay(specs,runs)
        self.assertAlmostEqual(rows[0][4],1.25)
        self.assertEqual(rows[1][4],1)
        self.assertAlmostEqual(rows[2][4],1.25)
        self.assertEqual(rows[2][5],"ns")
        self.assertEqual(rows[3][4],1)
        specs[0]["range"]=[2,4.75]
        self.assertAlmostEqual(replay(specs[:1],runs)[0][4],.5)
        specs[0]["range"]=[0,11]
        self.assertIn("完整区间",replay(specs[:1],runs)[1][-1])

    def test_defined_missing_ambiguous_and_persistence(self):
        spec=definition("有效值 RMS")
        with TemporaryDirectory() as tmp:
            path=Path(tmp)/"measure.json"
            write_recipes(path,[spec])
            self.assertEqual(read_recipes(path),[spec])
        good=run([0,1],[0,1])
        missing=run([0,1],[0,1])
        missing[1].signals[0].name="another"
        dup=run([0,1],[0,1])
        dup[1].signals.append(dup[1].signals[0])
        rows=replay([spec],[good,missing,dup])
        self.assertAlmostEqual(rows[0][4],1/math.sqrt(3))
        self.assertEqual([r[-1] for r in rows[1:]],["缺失信号","同名信号不唯一"])

    def test_step_direction_and_last_band_entry(self):
        specs=[definition("稳定时间",param=10),definition("终值过冲"),definition("初值反冲")]
        for sign in (1,-1):
            trace=run([0,1,2,3,4],[v*sign for v in (0,-.1,1.2,.8,1.)])
            vals=[r[4] for r in replay(specs,[trace])]
            for value,expected in zip(vals,(3.5,20,10)):
                self.assertAlmostEqual(value,expected)

    def test_band_edges_and_unwrapped_phase_slope(self):
        freq=[1,2,3,4,5]
        response=run(freq,[-9,-3,0,-1.5,-4.5],unit="MHz")
        metrics=["低侧 −3 dB 频率","高侧 −3 dB 频率","双边 −3 dB 带宽"]
        rows=replay([definition(m,unit="Hz") for m in metrics],[response])
        self.assertEqual([r[4] for r in rows],[2e6,4.5e6,2.5e6])
        phase=run(freq,[-80,-160,120,40,-40],unit="MHz")
        spec=definition(GROUP,unit="Hz",param=3e6,bounds=[1.8e6,4.2e6])
        self.assertAlmostEqual(replay([spec],[phase])[0][4],80/(360*1e6))


if __name__=="__main__":
    unittest.main()
