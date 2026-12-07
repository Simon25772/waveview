"""Adapt the bundled MIT-licensed psf-parser reader to Waveform Studio traces."""

import math
import sys
import struct
from pathlib import Path

# Keep the dependency in the application bundle. Its absolute imports require
# the wheel on sys.path while importing, but subsequent app imports do not.
_wheel = Path(__file__).parent / "vendor" / "psf_parser-0.2.1-py3-none-any.whl"
sys.path.insert(0, str(_wheel))
try:
    from psf_parser.binary.parser import PsfBinParser
    from psf_parser.binary.reader import BinaryReader
    from psf_parser.binary.chunk_id import ChunkId
finally:
    sys.path.remove(str(_wheel))


class GroupedPSFParser(PsfBinParser):
    """Read traditional PSF layout 768 with one sweep and singleton trace groups."""

    def parse(self):
        with open(self.path, "rb") as stream:
            self.reader = BinaryReader(stream)
            self.validate_signature()
            self.reader.seek(4)
            self.parse_header_section()
            self.parse_type_section()
            self.parse_sweep_section()
            self.parse_trace_section()
            ChunkId(self.reader.read_uint32()).expect(ChunkId.SECTION_VALUE)
            end = self.read_container_preamble(ChunkId.CONTAINER)
            if len(self.registry.sweeps) != 1 or not self.registry.traces:
                raise ValueError("This PSF layout requires one sweep and grouped traces.")
            sweep = self.registry.sweeps[0]
            seen = set()
            while self.reader.tell() < end:
                tag, identity = self.reader.read_uint32(), self.reader.read_uint32()
                decl = self.registry.get_by_id(identity)
                if tag == ChunkId.DECLARATION.value and decl is sweep:
                    if seen and len(seen) != len(self.registry.traces):
                        raise ValueError("Incomplete PSF sample.")
                    seen.clear()
                elif tag == ChunkId.GROUP_DECLARATION.value and sweep.data:
                    members = getattr(decl, "members", ())
                    if len(members) != 1 or members[0] in seen:
                        raise ValueError("Unsupported PSF value group.")
                    seen.add(members[0])
                    decl = self.registry.get_by_id(members[0])
                    if decl not in self.registry.traces:
                        raise ValueError("Invalid PSF trace group.")
                else:
                    raise ValueError("Invalid PSF sample record.")
                kind = self.registry.get_by_id(decl.type_id)
                if kind.datatype.name != "FLOAT64":
                    raise ValueError("Grouped PSF currently requires scalar double values.")
                decl.data.append(self.read_data(kind))
            if self.reader.tell() != end:
                raise ValueError("Invalid PSF sample boundary.")
        return self


def read_psf_binary(path):
    """Read simple and windowed one-dimensional float/complex PSF binary sweeps."""
    from waveview import Dataset, Signal

    path = Path(path)
    with path.open("rb") as stream:
        layout = int.from_bytes(stream.read(4), "big")
        if stream.seek(0, 2) < 16:
            raise ValueError("PSF 二进制文件不完整。")
        stream.seek(-12, 2)
        if stream.read(8) != b"Clarissa":
            raise ValueError("未识别为传统 PSF 二进制文件。PSFXL 请使用 Spectre 导出为 psfbin 或 psfascii。")
        if layout not in (512, 768, 1024):
            raise ValueError("此 PSF 二进制布局不含受支持的扫描波形。")
    try:
        parsed = (GroupedPSFParser if layout == 768 else PsfBinParser)(path).parse()
    except (ValueError, struct.error, SyntaxError, LookupError, AttributeError, TypeError, RuntimeError, EOFError) as exc:
        raise ValueError(f"PSF 二进制布局不受支持或文件不完整：{exc}") from exc
    registry = parsed.registry
    if len(registry.sweeps) != 1 or not registry.traces:
        raise ValueError("需要恰好一个扫描轴和至少一个 PSF 波形。")
    sweep = registry.sweeps[0]
    axis = sweep.data
    if not axis or not all(isinstance(x, float) and math.isfinite(x) for x in axis):
        raise ValueError("PSF 扫描轴必须包含有限的实数坐标。")
    descending = axis[0] > axis[-1]
    if descending:
        axis.reverse()
    if any(axis[i] < axis[i-1] for i in range(1, len(axis))):
        raise ValueError("仅支持单调 PSF 扫描轴。")
    signals = []
    for trace in registry.traces:
        values = trace.data
        kind = registry.get_by_id(trace.type_id).datatype.name
        if len(values) != len(axis) or kind not in ("FLOAT64", "COMPLEX"):
            raise ValueError(f"PSF 信号 {trace.name} 类型或长度不受支持。")
        if descending:
            values.reverse()
        if kind == "FLOAT64":
            signals.append(Signal(trace.name, axis, values))
        else:
            if layout != 512:
                raise ValueError("仅支持 simple 布局的 PSF 二进制复数值。")
            for suffix, transform in (("Re", lambda v: v.real), ("Im", lambda v: v.imag),
                                      ("幅值", abs), ("相位 °", lambda v: math.degrees(math.atan2(v.imag, v.real)))):
                signals.append(Signal(f"{trace.name} · {suffix}", axis, list(map(transform, values))))
    title = parsed.header.get("analysis name") or path.name
    unit = sweep.properties.get("units") or sweep.name
    data = Dataset(signals, axis[0], axis[-1], unit)
    data.simulator_name = parsed.header.get("simulator") or ""
    return [(title, data)]
