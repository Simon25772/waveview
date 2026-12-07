"""Check the bounded 206-name inventory and its retained elementary numerical oracle."""
import csv
from pathlib import Path
import subprocess
import sys
import unittest

ROOT=Path(__file__).resolve().parents[1]
REF=ROOT/'tests/reference'
RES=ROOT/'Waveform Studio.app/Contents/Resources'


class CalculatorValidation(unittest.TestCase):
    def test_audited_names_and_evidence(self):
        names=(REF/'calculator_functions.txt').read_text().split()
        with (ROOT/'tests/calculator_validation.tsv').open(newline='') as f:
            table=list(csv.DictReader(f,delimiter='\t'))
        self.assertEqual(len(names),206)
        self.assertEqual(names,[row['name'] for row in table])
        self.assertEqual(len(set(names)),206)
        for row in table:
            with self.subTest(name=row['name']):
                self.assertIn(row['status'],{'native','independent','partial','missing'})
                self.assertTrue(row['entry'] and row['scope'])
                for token in row['evidence'].split('; '):
                    path,_,qualname=token.partition('::')
                    self.assertTrue((ROOT/path).is_file(),path)
                    if qualname:self.assertIn('def '+qualname+'(',(ROOT/path).read_text())
                    if row['status']=='native' and path.endswith('.tcl'):
                        self.assertTrue((ROOT/path).with_suffix('.expected').is_file(),path)

    def test_scalar_and_trace_math_through_ace(self):
        run=subprocess.run([sys.executable,'-B',str(RES/'waveview.py'),'-ace_no_gui','elementary.tcl'],
                           cwd=REF,capture_output=True,text=True,timeout=30)
        self.assertEqual(run.returncode,0,run.stderr)
        oracle=(REF/'elementary.expected').read_text().splitlines()
        self.assertEqual(len(oracle),41)
        self.assertEqual(run.stdout.splitlines(),oracle)


if __name__=='__main__':unittest.main()
