from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

REF=Path(__file__).parent/'reference'
sys.path.insert(0,str(REF.parents[1]/'Waveform Studio.app/Contents/Resources'))
from sx_session import read_sx,write_sx


class SourceSessionTests(unittest.TestCase):
    def test_original_saved_layout(self):
        runs,active,_,warnings=read_sx(REF/'layout.sx')
        name,data,state=runs[active]
        self.assertEqual(name,'bench')
        self.assertEqual([s.name for s in data.signals],['v(in)','v(out)'])
        self.assertAlmostEqual(state['left'],.5e-9,places=19)
        self.assertAlmostEqual(state['right'],2.5e-9,places=19)
        self.assertEqual(state['cursors'],[1e-9,2e-9])
        self.assertTrue(warnings)
        panels=state['layouts']['tabs'][0]['panels']
        self.assertEqual([p['name'] for p in panels],['drive','response'])
        self.assertEqual(panels[1]['sx_attrs']['1']['alias'],'out')
        with TemporaryDirectory() as tmp:
            filename=Path(tmp)/'exported view.sx'
            write_sx(filename,runs[active])
            self.assertRegex(filename.read_text(),r"\bxmin=5e-10\b")
            self.assertNotIn('xmax="',filename.read_text())
            restored,other,_,_=read_sx(filename)
            self.assertEqual(restored[other],runs[active])
