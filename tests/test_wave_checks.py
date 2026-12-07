import io
from pathlib import Path
import sys
import tempfile
import unittest

HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE.parent/'Waveform Studio.app/Contents/Resources'))
from wave_checks import compare, read_rules, run_file
from waveview import Dataset,Signal


class CheckTests(unittest.TestCase):
    def test_reference_rule_classification(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder=Path(tmp)
            reference=(HERE/'reference/ramp.raw').read_text()
            (folder/'ref.raw').write_text(reference)
            (folder/'shifted.raw').write_text(reference.replace('\n 0.5\n','\n 0.9\n'))
            rule=folder/'compare.rule'
            rule.write_text("rule rc begin\nmaster ref.raw\nuse_sim_steps\nv_abstol 0.05\nv_reltol 0\n"
                "show_diff\nshow_maxmin\nend\ncheck begin\ntarget shifted.raw\nsignal *\nrule rc\nend\n")
            out=io.StringIO()
            self.assertFalse(run_file(rule,out))
            # S-2021.09 reported four checked points in each waveform and one violation at 2 ns.
            self.assertIn('v(in),PASS,4,0',out.getvalue())
            self.assertIn('v(out),FAIL,4,1,0.4,2e-09',out.getvalue())

    def test_unknown_intervals_and_coverage(self):
        a=Signal('s',[0,1,2],[0,2,0])
        b=Signal('s',[1,2],[2,0])
        self.assertEqual(compare(a,b,'ns','ns',2,2,{}).status,'INCOMPLETE')
        b=Signal('s',[0,.001,.002],[0,2,0])
        self.assertEqual(compare(a,b,'ns','us',2,.002,{}).status,'PASS')


class SingleFileChecks(unittest.TestCase):
    def test_reference_bounds_envelope_and_logic_pattern(self):
        from waveview import Dataset
        from wave_checks import check_target
        axis=[0.,1.,2.,3.]
        data=Dataset([Signal("v(in)",axis,[0,1,2,-1]),Signal("v(out)",axis,[0,.25,.65,.75])],0.,3.,"ns")
        ref=Dataset([Signal("v(in)",axis,[0,1,2,3]),Signal("v(out)",axis,[0,.25,.5,.75])],0.,3.,"ns")
        result=check_target(data,{"upper_bound":"1.2","lower_bound":".1"})
        self.assertEqual([r.violations for r in result],[3,1])
        result=check_target(data,{"bound_sig1":"v(in)","bound_sig2":"v(out)","signal":["v(in)"]},ref)
        self.assertEqual(result[0].violations,1)
        self.assertAlmostEqual(result[0].first,3e-9,places=18)
        logic=Dataset([Signal("clk",[0,2,4,6,8,10],list("010101"),"digital")],0,10,"ns")
        row=check_target(logic,{"pattern_check":"101"})[0]
        self.assertEqual(row.status,"PASS")
        self.assertEqual(row.first,2e-9)

    def test_global_mapping_and_inherited_options(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)
            (p/"map file.txt").write_text("mref target\nclk\n")
            (p/"job.rule").write_text('v_abstol 0.02\nrule run begin\nmapfile "map file.txt"\ni_abstol 1n\n'
                'master a.raw\nend\ncheck begin\ntarget b.raw\nsignal *\nrule run\nend\n')
            _,opts=read_rules(p/"job.rule")[0]
            self.assertEqual(opts["map"],{"mref":"target","clk":"clk"})
            self.assertEqual(opts["v_abstol"],"0.02")


class NativeDifferenceIntervals(unittest.TestCase):
    def test_threshold_durations_and_dumpall(self):
        from wave_checks import difference_intervals
        x=list(range(9))
        a=Signal("source",x,[0]*9)
        b=Signal("check",x,[0,0,3,3,0,0,4,0,2])
        rows=difference_intervals(a,b,1,1,1,True)
        # S-2021.09 reported these three positive durations, plus five matched knots.
        expected=[(0,0),(1,0),(4/3,7/3),(4,0),(5,0),(5.25,1.5),(7,0),(7.5,.5)]
        self.assertEqual(len(rows),len(expected))
        for (x,y),(a,b) in zip(rows,expected):
            self.assertAlmostEqual(x,a)
            self.assertAlmostEqual(y,b)


class SamplingControls(unittest.TestCase):
    def test_control_grid_and_glitch_duration(self):
        from wave_checks import compare_runs
        make=lambda y:Dataset([Signal('v(out)',[0,1,2,3],y),Signal('v(in)',[0,1,2,3],[0,1,2,3])],0,3,'ns')
        a,b=make([0,.25,.5,.75]),make([0,.25,.9,.75])
        cases=[({'x_values':['0','1n','3n']},(3,0)),({'x_values':['1.5n','2n','2.5n']},(3,3)),
               ({'t_tol':'.1n'},(4,0)),({'ref_clock':['v(in)','rise'],'ref_threshold':'2'},(1,1)),
               ({'use_a2d_always':True,'a2d_threshold':['.65']},(4,1)),({'when':'v(in) == 2'},(1,1))]
        for flags,expected in cases:
            with self.subTest(flags=flags):
                r=compare_runs(a,b,dict(signal=['v(out)'],v_reltol='0',v_abstol='.05',**flags))[0]
                self.assertEqual((r.points,r.violations),expected)
