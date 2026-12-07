"""RF equation oracle, general network inversion, and port-reference metadata."""
import gzip
import json
import math
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
RES=ROOT/"Waveform Studio.app/Contents/Resources"
sys.path.insert(0,str(RES))
from equation_builder import evaluate
from formula_rf import convert_matrix, converted_dataset
from rf_circles import circle_points,geometry
from touchstone_import import read_network
from workspace_io import read_session, write_session


class NetworkTests(unittest.TestCase):
    def setUp(self):
        self.ref=ROOT/"tests/reference"
        self.data=read_network(self.ref/"rf.s2p")[0][1]

    def test_native_rf_formulas_and_tcl(self):
        expected=(self.ref/"rf.expected").read_text().splitlines()
        run=subprocess.run([sys.executable,"-B",str(RES/"waveview.py"),"-ace_no_gui",str(self.ref/"rf.tcl")],
                           cwd=self.ref,capture_output=True,text=True,timeout=30)
        self.assertEqual(run.returncode,0,run.stderr)
        self.assertEqual(len(run.stdout.splitlines()),len(expected))
        self.assertEqual(len(expected),50)
        for line,local in zip(expected,run.stdout.splitlines()):
            _,expr,values=line.split("\t")
            with self.subTest(expr=expr):
                result=evaluate(expr,self.data)
                ref=list(map(float,values.split(",")))
                self.assertEqual(result.time,ref[::2])
                self.assertEqual(result.axis_unit,"Hz")
                actual=list(map(float,local.split("\t")[2].split(",")))
                self.assertEqual(len(actual),len(ref))
                for a,b in zip(result.values,ref[1::2]):
                    self.assertTrue(math.isclose(a,b,rel_tol=1e-10,abs_tol=1e-13),(a,b))
                for a,b in zip(actual,ref):
                    self.assertTrue(math.isclose(a,b,rel_tol=1e-10,abs_tol=1e-13),(a,b))

    def test_native_circle_coordinates_and_touchstone_noise(self):
        for name,count in (("circles",24),("noise",6)):
            run=subprocess.run([sys.executable,"-B",str(RES/"waveview.py"),"-ace_no_gui",str(self.ref/(name+".tcl"))],
                               cwd=self.ref,capture_output=True,text=True,timeout=30)
            self.assertEqual(run.returncode,0,run.stderr)
            expected=(self.ref/(name+".expected")).read_text().splitlines()
            self.assertEqual(len(expected),count)
            self.assertEqual(len(expected),len(run.stdout.splitlines()))
            for actual,reference in zip(run.stdout.splitlines(),expected):
                a,b=actual.split("\t"),reference.split("\t")
                with self.subTest(label=a[1]):
                    self.assertEqual(a[:3],b[:3])
                    x=list(map(float,a[3].split(",")))
                    y=list(map(float,b[3].split(",")))
                    self.assertEqual(len(x),len(y))
                    self.assertEqual(x[::2],y[::2])
                    # Native draws a circle with a rounded pi; our 360° point closes it exactly.
                    tol=2e-7*max(1,max(map(abs,y[1::2]))) if a[2]=="361" else 1e-12
                    for v,w in zip(x[1::2],y[1::2]):
                        self.assertTrue(math.isclose(v,w,rel_tol=1e-10,abs_tol=tol),(v,w))

    def test_stability_boundaries(self):
        a,b,c,d=.68+.25j,.4-.25j,2.1+.15j,.75+.18j
        for op in ("stabc_in","stabc_out"):
            center,r=geometry(op,(a,b,c,d))
            for gamma in circle_points(center,r)[::30]:
                reflected=(d+b*c*gamma/(1-a*gamma) if op=="stabc_in" else a+b*c*gamma/(1-d*gamma))
                self.assertAlmostEqual(abs(reflected),1)

    def test_matrix_equivalences_and_unequal_refs(self):
        # Series resistor between ports. It has no finite Z or Y inverse,
        # but its admittance exists and its S matrix can be renormalized.
        g=1/30
        y=((g,-g),(-g,g))
        for refs in ((50,50),(25,100)):
            s=convert_matrix(y,"Y","S",refs)
            r1,r2=refs
            total=r1+r2+30
            expected=(((r2+30-r1)/total,2*math.sqrt(r1*r2)/total),
                      (2*math.sqrt(r1*r2)/total,(r1+30-r2)/total))
            for a,b in zip(sum(s,()),sum(expected,())):
                self.assertAlmostEqual(a,b)
        matrix=((.1+.2j,.07-.13j),(1.3-.21j,.16-.05j))
        for kind in "ZYHG":
            transformed=convert_matrix(matrix,"S",kind,(25,100))
            restored=convert_matrix(transformed,kind,"S",(25,100))
            for a,b in zip(sum(restored,()),sum(matrix,())):
                self.assertAlmostEqual(abs(a-b),0,places=13)
        with self.assertRaisesRegex(ValueError,"奇异"):
            convert_matrix(y,"Y","Z")
        with self.assertRaises(ValueError):
            converted_dataset(self.data,"S",(50,-1))

    def test_reference_impedance_survives_workspace(self):
        self.assertEqual(self.data.port_impedances,(75,75))
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/"rf.wvs"
            run=[("rf",self.data,dict(left=1e9,right=4e9,selected=[0],cursors=[None,None]))]
            for columnar in (True,False):
                with patch("workspace_io.needs_columns",return_value=columnar):
                    write_session(p,run,0)
                restored=read_session(p)[0][0][1]
                self.assertEqual(restored.port_impedances,(75,75))
                x=evaluate("real(rf('zp',1,1))",restored)
                self.assertAlmostEqual(x.values[0],125.90446613782)
            with gzip.open(p,"rt") as stream: legacy=json.load(stream)
            del legacy["runs"][0]["port_impedances"]
            with gzip.open(p,"wt") as stream: json.dump(legacy,stream)
            restored=read_session(p)[0][0][1]
            self.assertEqual(restored.port_impedances,())
            self.assertAlmostEqual(evaluate("real(rf('zp',1,1))",restored).values[0],83.936310758544)


if __name__=="__main__": unittest.main()
