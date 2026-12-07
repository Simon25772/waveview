"""Native swept HB output, named multi-trace equations and RF circle sweeps."""
import math
from pathlib import Path
import subprocess
import sys
import unittest
import tempfile

ROOT=Path(__file__).resolve().parents[1]
RES=ROOT/"Waveform Studio.app/Contents/Resources"
REF=ROOT/"tests/reference"
sys.path.insert(0,str(RES))
from batch_tcl import Interpreter
from equation_builder import evaluate
from file_input import load_plots
from formula_rf import rf_wave
from rf_circles import circle_result


class HarmonicFamilies(unittest.TestCase):
    def test_native_curve_records(self):
        for name,n in (("harmonic_eq",52),("rf_families",14),("carrier_noise",4)):
            run=subprocess.run([sys.executable,"-B",str(RES/"waveview.py"),"-ace_no_gui",name+".tcl"],
                               cwd=REF,text=True,capture_output=True,timeout=30)
            self.assertEqual(run.returncode,0,run.stderr)
            expected=(REF/(name+".expected")).read_text().splitlines()
            self.assertEqual(len(expected),n)
            self.assertEqual(len(run.stdout.splitlines()),n)
            for ours,native in zip(run.stdout.splitlines(),expected):
                a,b=ours.split("\t"),native.split("\t")
                with self.subTest(item=b[1]):
                    self.assertEqual(a[:-1],b[:-1])
                    for x,y in zip(map(float,a[-1].split(",")),map(float,b[-1].split(",")),strict=True):
                        # The legacy circle generator uses a rounded value of pi.
                        floor=2e-7 if name=="rf_families" else 3e-11
                        self.assertTrue(math.isclose(x,y,rel_tol=1e-7,abs_tol=floor),(x,y))

    def test_import_genuine_hspice_sweeps(self):
        p=load_plots(REF/"hb_dbm.hb0")
        self.assertEqual(len(p),11)
        first,last=p[0][1],p[-1][1]
        self.assertEqual(first.sweep_parameters,{"pin_dbm":-30})
        self.assertEqual(last.sweep_parameters,{"pin_dbm":20})
        self.assertIs(first.sweep_family,last.sweep_family)
        thirds=evaluate("imProd(v(out),3meg)",first)
        self.assertEqual(thirds.axis_unit,"W")
        self.assertAlmostEqual(thirds.values[0],.22*.01**3/4,places=13)
        families=evaluate("real(signalAtFreq(v(out)))",first)
        self.assertEqual(len(families.family_members),11)
        self.assertEqual(families.family_members[0].time,[i*1e6 for i in range(6)])
        for e in ("dBCPVRICurves(v(out),99)","ipnhVRI(v(out),1,3,i(rload),0)",
                  "ipnhVRI(v(out),1,3,i(rload),50,2,2)","imProd(v(out),1meg,'missing')"):
            with self.subTest(expr=e),self.assertRaises(ValueError):evaluate(e,first)

    def test_carrier_magnitude_roundtrip(self):
        from workspace_io import read_session,write_session
        from column_session import write_columns
        d=load_plots(REF/"pn_scaled.pn0")[0][1]
        # hb_noise.pn0 is simulator output. pn_scaled.pn0 changes only its carrier header.
        self.assertEqual(d.carrier_magnitude,2.5)
        expr="dBc2V2(v2todBc(onoise()))"
        for v,source in zip(evaluate(expr,d).values,d.signals[0].values,strict=True):
            self.assertTrue(math.isclose(v,source,rel_tol=1e-13))
        with self.assertRaisesRegex(ValueError,"载波幅度"):
            evaluate("v2todBc(v(p))",load_plots(REF/"linear_real.raw")[0][1])
        with tempfile.TemporaryDirectory() as tmp:
            for writer in (write_session,write_columns):
                file=Path(tmp)/"phase.wvs"
                writer(file,[("noise",d,dict(left=d.start,right=d.end,selected=[0],cursors=[None,None]))],0,[])
                reopened=read_session(file)[0][0][1]
                self.assertEqual(reopened.carrier_magnitude,2.5)
                self.assertEqual(evaluate("v2todBc(onoise())",reopened).values,evaluate("v2todBc(onoise())",d).values)

    def test_family_ace_projection_extraction_and_lifetime(self):
        e=Interpreter()
        e.tk.call("sx_open_sim_file_read",str(REF/"rf.s2p"))
        group=e.tk.call("sx_equation","rf('ssb',1e9,3e9,1e9)")
        real=e.tk.call("sx_equation",f"real({group})")
        rows=e.tk.call("sx_wave_to_list",real,"-out","xy")
        self.assertEqual([len(row) for row in rows],[361]*3)
        second=e.tk.call("sx_extract_trace",real,"-trace",1)
        third=e.tk.call("sx_next_trace",second)
        self.assertEqual(e.tk.call("sx_wave_to_list",second,"-out","xy"),rows[1])
        self.assertEqual(e.tk.call("sx_wave_to_list",third,"-out","xy"),rows[2])
        e.close(e.waves[real][0])
        self.assertNotIn(real,e.family_handles)

    def test_network_families_against_native_checked_single_circle_geometry(self):
        d=load_plots(REF/"rf.s2p")[0][1]
        source=[rf_wave(d,"sp",[i,j]) for i,j in ((1,1),(1,2),(2,1),(2,2))]
        for op,single,params in (("ssb","stabc_in",[1e9,4e9,1e9]),("lsb","stabc_out",[1e9,4e9,1e9]),
                                 ("gpc_freq","opgc",[0,1e9,4e9,1e9]),("gac_freq","apgc",[0,1e9,4e9,1e9]),
                                 ("gpc_gain","opgc",[1e9,-2,0,1]),("gac_gain","apgc",[1e9,-2,0,1])):
            expr=f"rf('{op}',"+",".join(map(str,params))+")"
            fam=evaluate(expr,d)
            for j,curve in enumerate(fam.family_members):
                f=1e9 if op.endswith("_gain") else (j+1)*1e9
                target=[] if single.startswith("stabc") else [-2+j if op.endswith("_gain") else 0]
                reference=circle_result(d,single,[*source,*target,f])
                for k in (0,30,90,180,270,360):
                    self.assertAlmostEqual(abs(curve.values[k]-reference.values[(k+90)%360]),0,places=11)


if __name__=="__main__":unittest.main()
