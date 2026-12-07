"""Read Tektronix reference WFM and Keysight Infiniium binary waveform records."""
from array import array
import math
from pathlib import Path
import struct
import sys


_AG_FILE = struct.Struct("<2s2sII")
_AG_WAVE = struct.Struct("<5IfdddII16s16s24s16s")
_AG_BUFFER = struct.Struct("<IHHI")
_CAPTURE_UNITS = {0:"", 1:"V", 2:"s", 3:"sample", 4:"A", 5:"dB", 6:"Hz"}
_TEK_SAMPLE = {0:"h", 1:"i", 2:"I", 3:"Q", 4:"f", 5:"d", 6:"B", 7:"b"}


def _read(stream, count):
    if count < 0 or count > stream.size - stream.tell():
        raise ValueError("示波器文件的声明数据长度超出文件大小。")
    data = stream.read(count)
    if len(data) != count:
        raise ValueError("示波器波形文件不完整。")
    return data


def _text(raw):
    return raw.partition(b"\0")[0].decode("ascii", errors="replace").strip()


def _numeric(raw, code, byte_order):
    values = array(code)
    values.frombytes(raw)
    if sys.byteorder != byte_order and values.itemsize > 1:
        values.byteswap()
    return values


def _coordinates(origin, increment, count):
    if not math.isfinite(origin) or not math.isfinite(increment) or increment <= 0 or count < 1:
        raise ValueError("示波器波形的采样坐标无效。")
    return [origin + index * increment for index in range(count)]


def read_tektronix(path):
    from waveview import Dataset, Signal

    with open(path, "rb") as stream:
        stream.size = Path(path).stat().st_size
        marker = _read(stream, 2)
        order = {b"\x0f\x0f": "<", b"\xf0\xf0": ">"}.get(marker)
        version = {b":WFM#001": 1, b":WFM#002": 2, b":WFM#003": 3}.get(_read(stream, 8))
        if order is None or version is None:
            raise ValueError("文件不是支持的 Tektronix WFM 参考波形。")
        fixed_size = 838 - (16 if version < 3 else 0) - (2 if version == 1 else 0)
        stream.seek(0)
        header = _read(stream, fixed_size)
        curve_offset, = struct.unpack_from(order + "I", header, 16)
        label = _text(header[40:72]) or Path(path).stem
        frames, = struct.unpack_from(order + "I", header, 72)
        wave_type, = struct.unpack_from(order + "I", header, 78)
        _, implicit_dimensions, explicit_dimensions, data_type = struct.unpack_from(order + "IIIi", header, 110)
        if implicit_dimensions != 1 or explicit_dimensions != 1 or wave_type == 3:
            raise ValueError("此 WFM 使用未支持的多维记录。")
        explicit = 168 - (2 if version == 1 else 0)
        yscale, yoffset, _, yunit, *details = struct.unpack_from(order + "ddI20s4d7i", header, explicit)
        fmt, storage = details[4:6]
        interleaved = data_type == 2 and storage == 1 and frames == 0
        if (fmt not in _TEK_SAMPLE or (version < 3 and fmt >= 6) or data_type not in (2, 6)
                or storage != 0 and not interleaved):
            raise ValueError("此 WFM 使用未支持的采样格式。")
        size = array(_TEK_SAMPLE[fmt]).itemsize
        if header[15] != size:
            raise ValueError("Tektronix WFM 的单点宽度不一致。")
        dims = 488 - (8 if version < 3 else 0) - (2 if version == 1 else 0)
        xscale, xoffset, _, xunit = struct.unpack_from(order + "ddI20s", header, dims)
        if data_type == 6 and size != 1:
            raise ValueError("Tektronix 数字 WFM 需要 8 位样本。")
        stamp = struct.Struct(order + "Iddi")
        offsets = struct.Struct(order + "Iih5I")
        if curve_offset < fixed_size + frames * (stamp.size + offsets.size):
            raise ValueError("Tektronix WFM 帧元数据重叠。")
        timing = [stamp.unpack_from(header, fixed_size - offsets.size - stamp.size)]
        timing.extend(stamp.iter_unpack(_read(stream, frames * stamp.size)))
        bounds = [offsets.unpack_from(header, fixed_size - offsets.size)]
        bounds.extend(offsets.iter_unpack(_read(stream, frames * offsets.size)))
        plots = []
        for index, (frame, curve) in enumerate(zip(timing, bounds, strict=True)):
            _, _, _, precharge, start, stop, final, end = curve
            if not (0 <= precharge <= start < stop <= final <= end
                    and all(value % size == 0 for value in (start, stop)) and curve_offset + end <= stream.size):
                raise ValueError("Tektronix WFM 采样区间无效。")
            stream.seek(curve_offset + start)
            samples = _numeric(_read(stream, stop - start), _TEK_SAMPLE[fmt], "little" if order == "<" else "big")
            curve_offset += end
            if interleaved:
                stream.seek(curve_offset)
                metadata = stream.read(64 * 1024).partition(b"tekmeta!")[2]
                if b"IQ_centerFrequency" not in metadata or len(samples) % 2:
                    raise ValueError("WFM 交织数据需要可识别的 I/Q 元数据。")
            axis = _coordinates(xoffset, xscale, len(samples) // (2 if interleaved else 1))
            if data_type == 6:
                signal = Signal(label, axis, [format(value & 255, "08b") for value in samples], "bus")
            elif interleaved:
                values = [complex(samples[i] * yscale + yoffset, samples[i + 1] * yscale + yoffset)
                          for i in range(0, len(samples), 2)]
                signal = Signal(label, axis, values, "complex")
                signal.unit = _text(yunit)
            else:
                signal = Signal(label, axis, [value * yscale + yoffset for value in samples])
                signal.unit = _text(yunit)
            title = f"Tektronix WFM · #{index + 1}" if frames else "Tektronix WFM"
            sweep = {"frame": float(index + 1)} if frames else {}
            dataset = Dataset([signal], axis[0], axis[-1], _text(xunit) or "sample", sweep)
            if frames:
                _, trigger_phase, fraction, seconds = frame
                dataset.result_properties = {"trigger_offset_s": trigger_phase,
                                             "relative_trigger_time_s": (seconds - timing[0][3]) + (fraction - timing[0][2])}
            plots.append((title, dataset))
        return plots


def read_keysight(path):
    from waveview import Dataset, Signal

    groups = {}
    with open(path, "rb") as stream:
        stream.size = Path(path).stat().st_size
        tag, _, filesize, count = _AG_FILE.unpack(_read(stream, _AG_FILE.size))
        if tag != b"AG" or count < 1 or filesize not in (0, stream.size, stream.size - _AG_FILE.size):
            raise ValueError("文件不是支持的 Keysight 示波器 BIN 波形。")
        for index in range(count):
            start = stream.tell()
            (header_length, wave_kind, n_buffers, points, _, _, _, step, origin, xunit, yunit,
             _, _, _, label) = _AG_WAVE.unpack(_read(stream, _AG_WAVE.size))
            if wave_kind not in (1, 2, 3, 6) or not 1 <= n_buffers <= 3 or not 1 <= points <= stream.size:
                raise ValueError("此 Keysight BIN 使用未支持的波形或缓冲区类型。")
            remaining = header_length - (stream.tell() - start)
            tail = _read(stream, remaining)
            segment, = struct.unpack_from("<I", tail, 8) if len(tail) >= 12 else (0,)
            name = _text(label) or f"CH{index + 1}"
            axis = _coordinates(origin, step, points)
            unit = _CAPTURE_UNITS.get(xunit, "sample") or "sample"
            group = groups.setdefault((segment, unit), [])
            for _ in range(n_buffers):
                size, buffer_type, width, buffer_size = _AG_BUFFER.unpack(_read(stream, _AG_BUFFER.size))
                _read(stream, size - _AG_BUFFER.size)
                if buffer_type not in (1, 2, 3, 6) or width != (1 if buffer_type == 6 else 4) or points * width != buffer_size:
                    raise ValueError("Keysight BIN 采样缓冲区大小或格式无效。")
                payload = _read(stream, buffer_size)
                suffix = {2:" · max", 3:" · min"}.get(buffer_type, "")
                signal = (Signal(name + suffix, axis, [format(value, "08b") for value in payload], "bus")
                          if buffer_type == 6 else Signal(name + suffix, axis, _numeric(payload, "f", "little")))
                signal.unit = _CAPTURE_UNITS.get(yunit, "")
                group.append(signal)
    return [(f"Keysight BIN · {segment}" if segment else "Keysight BIN",
             Dataset(signals, min(signal.time[0] for signal in signals),
                     max(signal.time[-1] for signal in signals), unit))
            for (segment, unit), signals in groups.items()]


def read_lecroy(path):
    from waveview import Dataset, Signal

    with open(path, "rb") as stream:
        stream.size = Path(path).stat().st_size
        marker = stream.read(64).find(b"WAVEDESC")
        if marker < 0:
            raise ValueError("文件没有 LeCroy WAVEDESC 标头。")
        stream.seek(marker)
        header = _read(stream, 346)
        endian = {b"\0\0": ">", b"\1\0": "<"}.get(header[34:36])
        if endian is None or _text(header[16:32]) != "LECROY_2_3":
            raise ValueError("LeCroy TRC 描述符的字节序或版本无法识别。")
        code, = struct.unpack_from(endian + "h", header, 32)
        lengths = struct.unpack_from(endian + "10i", header, 36)
        header_size, text_size, reserved, triggers, ris_size, auxiliary, size, second, _, _ = lengths
        count, _, first, last, _, _, segment_index, segments = struct.unpack_from(endian + "8i", header, 116)
        gain, offset = struct.unpack_from(endian + "2f", header, 156)
        interval, offset_x = struct.unpack_from(endian + "fd", header, 176)
        kind, = struct.unpack_from(endian + "h", header, 316)
        segments = max(segments, 1)
        if (code not in (0, 1) or any(length < 0 for length in lengths) or header_size < len(header)
                or not 0 <= first <= last < count or count % segments
                or size != count * (code + 1)):
            raise ValueError("LeCroy TRC 数据长度或采样计数无效。")
        if ris_size or second or kind not in (0, 1, 7):
            raise ValueError("此 LeCroy TRC 使用 RIS、多数组或其他复杂波形。")
        label = _text(header[96:112]) or Path(path).stem
        xunit = _text(header[244:292])
        xunit = {"S":"s", "HZ":"Hz"}.get(xunit.upper(), xunit) or "sample"
        yunit = _text(header[196:244])
        stream.seek(marker + header_size + text_size + reserved)
        trigger_data = _read(stream, triggers)
        if segments > 1 and triggers != 16 * segments:
            raise ValueError("LeCroy TRC 时窗和分段触发数不一致。")
        timing = list(struct.iter_unpack(endian + "dd", trigger_data)) if triggers == 16 * segments else []
        stream.seek(marker + sum(lengths[:6]))
        raw = _numeric(_read(stream, size), "h" if code == 1 else "b", "little" if endian == "<" else "big")
    points_per_segment = count // segments
    plots = []
    for index in range(segments):
        origin = index * points_per_segment
        start, stop = max(first, origin), min(last + 1, origin + points_per_segment)
        if stop <= start:
            continue
        trigger, phase = timing[index] if timing else (0., offset_x)
        axis = _coordinates(phase + (start - origin) * interval, interval, stop - start)
        signal = Signal(label, axis, [value * gain - offset for value in raw[start:stop]])
        signal.unit = yunit
        number = index + max(segment_index, 1)
        caption = f"LeCroy TRC · #{number}" if segments > 1 else "LeCroy TRC"
        sweep = {"segment": float(number), "trigger_s": trigger} if segments > 1 else {}
        plots.append((caption, Dataset([signal], axis[0], axis[-1], xunit, sweep)))
    return plots
