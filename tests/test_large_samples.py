"""Regression coverage for mapped RAW columns, compact VCD and large sessions."""
import csv
import json
import math
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Waveform Studio.app/Contents/Resources"))
from sample_storage import BusLabels, FloatColumn, LogicBytes, snapshot
from spice_import import read_raw
from waveview import read_vcd
from workspace_io import export_samples, read_session, write_session


def raw_plot(rows, flags, formats, utf16=False):
    width = len(formats)
    header = ("Title: sample\nPlotname: Transient Analysis\nCommand: " + ("LTspice" if utf16 else "ngspice") +
              f"\nFlags: {flags}\nNo. Variables: {width}\nNo. Points: {len(rows)}\nVariables:\n0 time time\n" +
              "".join(f"{i} V({i}) voltage\n" for i in range(1,width)) + "Binary:\n")
    if "fastaccess" in flags.lower():
        body = b"".join(struct.pack("<"+fmt, val) for i,fmt in enumerate(formats) for val in (r[i] for r in rows))
    else:
        body = b"".join(struct.pack("<"+"".join(formats),*row) for row in rows)
    return header.encode("utf-16-le" if utf16 else "utf-8") + body


class LargeSamplesTests(unittest.TestCase):
    def test_mixed_widths_fastaccess_and_reversed_stepped_slices_match_eager(self):
        # Mixed d/f/f/f records give a 20-byte stride, including unaligned doubles.
        rows = [(2.,23.,24.,25.),(1.,13.,14.,15.),(0.,3.,4.,5.),
                (2.,33.,34.,35.),(1.,43.,44.,45.)]
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/"sample.raw"
            for fast in (False,True):
                flags="real stepped"+(" fastaccess" if fast else "")
                path.write_bytes(raw_plot(rows,flags,"dfff",utf16=True))
                plain=read_raw(path)
                with patch("spice_import.LARGE_FILE",0):
                    mapped=read_raw(path)
                self.assertEqual([n for n,_ in plain],[n for n,_ in mapped])
                for (_,a),(_,b) in zip(plain,mapped):
                    for old,new in zip(a.signals,b.signals):
                        self.assertIsInstance(new.values,FloatColumn)
                        self.assertEqual(old.time,list(new.time))
                        self.assertEqual(old.values,new.values[:])
                        self.assertEqual(old.values[::-1],new.values[::-1])
                        self.assertEqual(old.values[-1],new.values[-1])

    def test_snapshot_source_replacement_export_and_standalone_session(self):
        state=dict(left=0,right=2,cursors=[1,None],selected=[1,0])
        first=raw_plot([(0.,1.,-1.),(1.,4.,math.nan),(2.,9.,-3.)],"real double","ddd")
        second=raw_plot([(0.,2.),(1.,3.)],"real double","dd")
        with tempfile.TemporaryDirectory() as folder:
            folder=Path(folder); path=folder/"test.raw"
            path.write_bytes(first+second)
            with patch("spice_import.LARGE_FILE",0):
                source=read_raw(path)
            data=source[0][1]
            self.assertEqual(len(source),2)
            self.assertIs(data.signals[0].time,data.signals[1].time)
            path.write_bytes(b"replaced")
            path.unlink()
            self.assertEqual(list(data.signals[0].values),[1.,4.,9.])
            csvfile=folder/"out.csv"
            export_samples(csvfile,data,data.signals[:1])
            with csvfile.open(encoding="utf-8-sig") as stream:
                self.assertEqual([float(row["value"]) for row in csv.DictReader(stream)],[1.,4.,9.])
            session=folder/"large.wvs"
            write_session(session,[("sample",data,state)],0,[(0,1)])
            restored,active,basket=read_session(session)
            session.unlink()
            signals=restored[active][1].signals
            self.assertIsInstance(signals[0].values,FloatColumn)
            self.assertIs(signals[0].time,signals[1].time)
            self.assertTrue(math.isnan(signals[1].values[1]))
            self.assertEqual(basket,[(0,1)])
            self.assertEqual(signals[0].values[2],9.)

    def test_compact_aliases_preserve_duplicate_times_and_bus_widths(self):
        source = """$scope module t $end
$var wire 1 ! clk $end
$var wire 1 ! alias $end
$var wire 4 + bus $end
$var real 64 ? analog $end
$upscope $end
$enddefinitions $end
#0
0!
bx +
r1.5 ?
#8
1!
0!
b10 +
r2.75 ?
"""
        state=dict(left=0,right=8,cursors=[None,None],selected=[0])
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/"code.vcd"
            path.write_text(source)
            with patch("waveview.LARGE_FILE",0):
                dataset=read_vcd(path)
            a,alias,bus,analog=dataset.signals
            self.assertIsInstance(a.values,LogicBytes)
            self.assertIsInstance(bus.values,BusLabels)
            self.assertIs(alias.values,a.values)
            self.assertEqual(a.values[:],["0","1","0"])
            self.assertEqual(list(a.time),[0.,8.,8.])
            self.assertEqual(bus.values[:],["xxxx","0010"])
            self.assertEqual(list(analog.values),[1.5,2.75])
            workspace=Path(folder)/"trace.wvs"
            write_session(workspace,[("digital",dataset,state)],0)
            again=read_session(workspace)[0][0][1]
            a,alias,bus,analog=again.signals
            self.assertIs(a.values,alias.values)
            self.assertIs(a.time,alias.time)
            self.assertEqual(bus.values[1:],[bus.values[-1]])
            self.assertEqual(bus.values[-1],"0010")
            self.assertEqual(analog.values[0],1.5)

    def test_reject_in_place_mutation_during_private_copy(self):
        import shutil
        original_copy=shutil.copyfileobj
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/"changing.raw"
            path.write_bytes(b"original bytes")

            def change(src,dst,length):
                original_copy(src,dst,length)
                path.write_bytes(b"new data with another length")

            with path.open("rb") as source, patch("sample_storage.shutil.copyfileobj",change):
                with self.assertRaisesRegex(ValueError,"读取期间"):
                    snapshot(source)

    def test_corrupt_column_reference_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/"broken.wvs"
            with ZipFile(path,"w") as out:
                out.writestr("workspace.json",json.dumps(dict(version=2,columns=[],
                    runs=[dict(traces=[["a","analog",0,1]])], active=0)))
            with self.assertRaises(ValueError):
                read_session(path)


if __name__ == "__main__":
    unittest.main()
