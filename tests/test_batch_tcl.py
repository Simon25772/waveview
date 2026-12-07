"""Run the same authored Tcl script used to capture the S-2021.09 reference output."""
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

APP = Path(__file__).resolve().parents[1] / 'Waveform Studio.app/Contents/Resources'
REF = Path(__file__).resolve().parent/'reference'


class TclCompatibilityTests(unittest.TestCase):
    def test_reference_transient(self):
        for fixture in ("ramp","scans","equations","calculator","export","complex","complex_creation"):
            with self.subTest(fixture=fixture), tempfile.TemporaryDirectory() as cwd:
                result = subprocess.run([sys.executable, '-B', str(APP/'waveview.py'), '-ace_no_gui',
                    str(REF/(fixture+'.tcl')), '-ace_cmd_arg', str(REF/'ramp.raw')], cwd=cwd,capture_output=True,text=True)
                self.assertEqual(result.returncode,0,result.stderr)
                self.assertEqual(result.stdout.splitlines(),(REF/(fixture+'.expected')).read_text().splitlines())

    def test_native_multibit_pwl_export(self):
        with tempfile.TemporaryDirectory() as tmp:
            run=subprocess.run([sys.executable,'-B',str(APP/'waveview.py'),'-ace_no_gui',str(REF/'bus_export.tcl'),
                '-ace_cmd_arg',str(REF/'bus.vcd')],cwd=tmp,capture_output=True,text=True)
            self.assertEqual(run.returncode,0,run.stderr)
            self.assertEqual(run.stdout.splitlines(),(REF/'bus_export.expected').read_text().splitlines())

    def test_original_swept_hspice_equations(self):
        run=subprocess.run([sys.executable,'-B',str(APP/'waveview.py'),'-ace_no_gui',str(REF/'sweep_eq.tcl'),
                            '-ace_cmd_arg',str(REF.parent/'fixtures/sweep_divider.sw0')],capture_output=True,text=True)
        self.assertEqual(run.returncode,0,run.stderr)
        self.assertEqual(run.stdout.splitlines(),(REF/'sweep_eq.expected').read_text().splitlines())

    def test_curve_equations_against_native(self):
        for name in ("curves","seek","relative_scan"):
            run=subprocess.run([sys.executable,'-B',str(APP/'waveview.py'),'-ace_no_gui',str(REF/(name+'.tcl'))],
                               cwd=REF,capture_output=True,text=True,timeout=30)
            self.assertEqual(run.returncode,0,run.stderr)
            self.assertEqual(run.stdout.splitlines(),(REF/(name+'.expected')).read_text().splitlines())

    def test_script_exit_and_errors(self):
        with tempfile.TemporaryDirectory() as tmp:
            script=Path(tmp)/'exit.tcl'
            for body,status in [('exit 7',7),('no_such_command',1)]:
                script.write_text(body)
                run=subprocess.run([sys.executable,'-B',str(APP/'waveview.py'),'-ace_no_gui',str(script)],
                                   capture_output=True,text=True)
                self.assertEqual(run.returncode,status,run.stderr)


if __name__ == '__main__':
    unittest.main()
