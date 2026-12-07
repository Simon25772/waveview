"""Reference timing and bus equations, physical timescales and four-state semantics."""
import math
from pathlib import Path
import subprocess
import sys
import unittest

ROOT=Path(__file__).resolve().parents[1]
RES=ROOT/"Waveform Studio.app/Contents/Resources"
REF=ROOT/"tests/reference"
sys.path.insert(0,str(RES))
from equation_builder import evaluate
from waveview import Dataset,Signal,read_vcd
from spice_import import read_raw


class TimingAndBusTests(unittest.TestCase):
    def test_native_batch_records(self):
        for fixture,n in (("edge_formulas",54),("equation_bus",10),("step_metrics",28)):
            run=subprocess.run([sys.executable,"-B",str(RES/"waveview.py"),"-ace_no_gui",fixture+".tcl"],
                               cwd=REF,text=True,capture_output=True,timeout=30)
            self.assertEqual(run.returncode,0,run.stderr)
            expected=(REF/(fixture+".expected")).read_text().splitlines()
            self.assertEqual(len(expected),n)
            self.assertEqual(len(run.stdout.splitlines()),n)
            for ours,native in zip(run.stdout.splitlines(),expected):
                typ,name,line=ours.split("\t")
                original,formula,points=native.split("\t")
                with self.subTest(expression=name):
                    self.assertEqual((typ,name),(original,formula))
                    a,b=[list(map(float,s.split(","))) for s in (line,points)]
                    self.assertEqual(len(a),len(b))
                    for v,w in zip(a,b):
                        self.assertTrue(math.isclose(v,w,abs_tol=2e-22,rel_tol=5e-10),(v,w))

    def test_percent_thresholds_and_time_units(self):
        data=read_raw(REF/"timing.raw")[0][1]
        tr=[Signal(s.name,[x*1e9 for x in s.time],[2+4*y for y in s.values]) for s in data.signals]
        ns=Dataset(tr,0,24,"ns")
        expr="jvst_refsig(v(d),trigger,v(c),50,50,rise,same,50,50,1,0,1n,0,1)"
        jitter=evaluate(expr,ns)
        self.assertEqual(jitter.axis_unit,"ns")
        for actual,target in zip(jitter.time,[1,5,9,13,17,21],strict=True):
            self.assertAlmostEqual(actual,target)
        for actual,target in zip(jitter.values,[-.3,.3,-.4,.1,.2,-.2],strict=True):
            self.assertAlmostEqual(actual*1e9,target)
        for name in ("hold_times2","setup_times2"):
            result=evaluate(f"{name}(v(d),v(c),4n,50,50,both,both,2n,19n,1)",ns)
            seconds=evaluate(f"{name}(v(d),v(c),4n,.5,.5,both,both,2n,19n)",data)
            self.assertTrue(all(2<=v<=19 for v in result.time))
            for v,w in zip(result.values,seconds.values,strict=True):self.assertAlmostEqual(v*1e9,w*1e9)

    def test_timing_validation(self):
        d=read_raw(REF/"timing.raw")[0][1]
        d.signals.append(Signal("bad",[0.,1e-9],[0.,math.nan]))
        for expr in ("jvst_freq(v(d),trigger,0,.5,.5)",
                     "jvst_ideal(v(d),width,0,1n,2n,.5,.5)",
                     "jvst_freq(v(d),ncycle,250meg,.5,.5,rise,same,1)",
                     "jvst_freq(v(d),trigger,250meg,.5,.5,rise,same,1,0,-1n)",
                     "jvst_refsig(bad,width,v(c),.5,.5)",
                     "setup_times(v(d),v(c),4n,.5,both,rise,2n,1n)",
                     "setup_times(v(d),v(c),0,6,both,both)",
                     "slewratevst(v(d),.5,.5)"):
            with self.subTest(expr=expr),self.assertRaises(ValueError):evaluate(expr,d)

    def test_full_bus_logic_and_validation(self):
        d=read_vcd(REF/"bus.vcd")
        bus=evaluate("create_bus(word,'top/lane[2:0]','top/b')",d)
        self.assertEqual((bus.name,bus.kind,bus.axis_unit),("word","bus","ns"))
        self.assertEqual(bus.values,["1011","x011","0100","z000"])
        assigned=evaluate("other=create_bus('word',top.a,top.b)",d)
        self.assertEqual(assigned.name,"other")
        self.assertEqual(assigned.values,["01","11","10","00"])
        d.signals.append(Signal("other.a",[0,2],["1","0"],"digital"))
        d.signals.append(Signal("analog",[0,3],[.3,.5]))
        for expr in ("create_bus(w,'a','b')","create_bus(w,top.a)","create_bus(w,'missing',top.a)",
                     "create_bus(w,top.a,analog)","create_bus(w,"+",".join(["top.a"]*32)+")"):
            with self.subTest(expr=expr),self.assertRaises(ValueError):evaluate(expr,d)


if __name__=="__main__":unittest.main()
