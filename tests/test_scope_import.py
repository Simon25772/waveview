"""Oscilloscope waveform import regressions."""
from pathlib import Path
import struct
import sys
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Waveform Studio.app/Contents/Resources"))
from file_input import load_plots


def keysight_capture():
    def buffer(code, width, payload):
        return struct.pack("<IHHI", 12, code, width, len(payload)) + payload

    def waveform(label, kind, segment, records):
        wave_header = struct.pack("<5If3d2I16s16s24s16sdI", 140, kind, len(records), 3, 1, 5.,
                                  0., 1e-9, -1e-9, 2, 1, b"22 JAN 2020", b"12:12:12", b"EXR", label,
                                  0., segment)
        return wave_header + b"".join(records)

    analog = waveform(b"CH1", 2, 1, [buffer(3, 4, struct.pack("<3f", -.5, .25, 1.)),
                                     buffer(2, 4, struct.pack("<3f", .5, 1.25, 2.))])
    digital = waveform(b"D7-D0", 6, 2, [buffer(6, 1, bytes((0, 1, 255)))])
    return struct.pack("<2s2sII", b"AG", b"10", 0, 2) + analog + digital


def tektronix_header(order, data_end, *, storage=0, extra_frames=0):
    header = bytearray(838)
    header[:10] = (b"\xf0\xf0" if order == ">" else b"\x0f\x0f") + b":WFM#003"
    header[15] = 2
    struct.pack_into(order + "I", header, 16, 838 + 54 * extra_frames)
    struct.pack_into(order + "I", header, 72, extra_frames)
    struct.pack_into(order + "I", header, 78, bool(extra_frames))
    struct.pack_into(order + "IIIi", header, 110, 1, 1, 1, 2)
    struct.pack_into(order + "ddI20s4d7i", header, 168, .5, -2., 0, b"V", *([0] * 5), storage, *([0] * 5))
    struct.pack_into(order + "ddI20s", header, 488, 2e-9, -1e-9, 3, b"s")
    struct.pack_into(order + "Iih5I", header, 808, 0, 0, 0, 0, 0, data_end, data_end, data_end)
    return header


class ScopeImportTests(unittest.TestCase):
    def test_lecroy_sequence_uses_independent_trigger_offsets(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "sequence.trc"
            header = bytearray(346)
            header[:8] = b"WAVEDESC"
            header[16:26] = b"LECROY_2_3"
            header[244:245] = b"S"
            struct.pack_into("<hh10i", header, 32, 1, 1, 346, 0, 0, 32, 0, 0, 8, 0, 0, 0)
            struct.pack_into("<8i", header, 116, 4, 4, 0, 3, 0, 1, 0, 2)
            struct.pack_into("<2f", header, 156, .5, .5)
            struct.pack_into("<fd", header, 176, 1e-9, 0.)
            path.write_bytes(header + struct.pack("<4d4h", 0, -1e-9, .01, -5e-9, 0, 2, 4, 8))
            (_, first), (_, second) = load_plots(path)
            self.assertEqual(second.sweep_parameters, {"segment": 2., "trigger_s": .01})
            self.assertEqual(first.signals[0].values, [-.5, .5])
            self.assertAlmostEqual(second.signals[0].time[0], -5e-9)
            self.assertAlmostEqual(second.signals[0].time[1], -4e-9)
            self.assertEqual(second.signals[0].values, [1.5, 3.5])

    def test_keysight_peak_and_digital_segments_preserve_samples(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "scope.bin"
            binary = keysight_capture()
            path.write_bytes(binary)
            (_, analog), (_, digital) = load_plots(path)
            self.assertEqual(analog.unit, "s")
            self.assertEqual(list(analog.signals[0].values), [-.5, .25, 1.])
            self.assertEqual(list(analog.signals[1].values), [.5, 1.25, 2.])
            self.assertEqual(digital.signals[0].values, ["00000000", "00000001", "11111111"])
            path.write_bytes(binary[:-1])
            with self.assertRaises(ValueError):
                load_plots(path)

    def test_tektronix_big_endian_curve_scaling_skips_interpolation_samples(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "trigger.wfm"
            header = tektronix_header(">", 10)
            struct.pack_into(">Iih5I", header, 808, 0, 0, 0, 0, 2, 8, 10, 10)
            path.write_bytes(header + struct.pack(">5h", 9, 2, 3, 4, 8))
            (_, waveform), = load_plots(path)
            signal, = waveform.signals
            self.assertEqual(signal.time, [-1e-9, 1e-9, 3.0000000000000004e-9])
            self.assertEqual(signal.values, [-1, -.5, 0])

    def test_tektronix_frames_and_iq_samples(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "segmented.wfm"
            header = tektronix_header("<", 4, extra_frames=1)
            extra = struct.pack("<IddiIih5I", 0, 0., .00025, 0, 0, 0, 0, 0, 0, 4, 4, 4)
            path.write_bytes(header + extra + struct.pack("<4h", 9, 10, 11, 12))
            (_, a), (_, b) = load_plots(path)
            self.assertEqual(a.signals[0].values, [2.5, 3.])
            self.assertEqual(b.signals[0].values, [3.5, 4.])
            self.assertEqual(b.result_properties["relative_trigger_time_s"], .00025)
            path.write_bytes(tektronix_header("<", 8, storage=1) + struct.pack("<4h", 9, 10, 11, 12)
                             + b"tekmeta!IQ_centerFrequency")
            (_, iq), = load_plots(path)
            self.assertEqual(iq.signals[0].values, [2.5 + 3j, 3.5 + 4j])
