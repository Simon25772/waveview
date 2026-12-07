"""Portable streamed numeric/logic columns for large .wvs archives."""

from array import array
import json
import mmap
import re
import tempfile
from zipfile import ZipFile, ZIP_DEFLATED

from sample_storage import BusLabels, FloatColumn, LogicBytes, double_chunks


SAMPLE_THRESHOLD = 1_000_000
BLOCK = 1024 * 1024


def needs_columns(runs):
    total = 0
    for _, data, _ in runs:
        for trace in data.signals:
            if isinstance(trace.time, (array, FloatColumn)) or isinstance(trace.values, (FloatColumn, LogicBytes, BusLabels)):
                return True
            total += len(trace.values)
            if total >= SAMPLE_THRESHOLD:
                return True
    return False


def _chunks(data, kind):
    if kind == "double":
        yield from double_chunks(data)
    elif isinstance(data, (LogicBytes, BusLabels)):
        view = memoryview(data.data)
        for start in range(0, len(view), BLOCK):
            yield view[start:start+BLOCK]
    else:
        buffer = bytearray()
        for value in data:
            buffer.extend(value.encode("ascii"))
            if kind == "bus":
                buffer.append(10)
            if len(buffer) >= BLOCK:
                yield buffer
                buffer = bytearray()
        if buffer:
            yield buffer


def write_columns(path, runs, active, basket):
    metadata = []
    ids = {}
    summaries = []
    with ZipFile(path, "w", compression=ZIP_DEFLATED, compresslevel=1, allowZip64=True) as archive:
        def store(values, kind):
            key = (id(values),kind)
            if key not in ids:
                i = len(metadata)
                with archive.open(f"columns/{i}", "w", force_zip64=True) as out:
                    for block in _chunks(values,kind):
                        out.write(block)
                ids[key] = i
                metadata.append([kind,len(values)])
            return ids[key]

        for name, data, view in runs:
            traces = [[s.name, s.kind, store(s.time,"double"),
                       store(s.values, "double" if s.kind == "analog" else s.kind)] for s in data.signals]
            summaries.append(dict(name=name, start=data.start, end=data.end, unit=data.unit,
                                  traces=traces, view=view, sweep_parameters=data.sweep_parameters,
                                  port_impedances=data.port_impedances, carrier_magnitude=data.carrier_magnitude))
        manifest = dict(version=2, columns=metadata, runs=summaries, active=active, basket=basket)
        archive.writestr("workspace.json", json.dumps(manifest,ensure_ascii=False,allow_nan=False))


def read_columns(path):
    """Unpack into one private backing store. Alias IDs share the same sequence."""
    with ZipFile(path) as archive, tempfile.TemporaryFile() as private:
        manifest = json.loads(archive.read("workspace.json"))
        if manifest["version"] != 2 or not isinstance(manifest["columns"], list):
            raise ValueError("不支持此版本的分列会话。")
        descriptors = []
        for i, (kind, count) in enumerate(manifest["columns"]):
            if type(count) is not int or count < 0 or kind not in ("double", "digital", "bus"):
                raise ValueError("分列会话包含无效的样本类型或长度。")
            start = private.tell()
            info = archive.getinfo(f"columns/{i}")
            if kind != "bus" and info.file_size != count * (8 if kind == "double" else 1):
                raise ValueError("会话样本列的长度不匹配。")
            with archive.open(info) as stream:
                while block := stream.read(BLOCK):
                    if kind == "digital" and re.search(b"[^01xz]", block):
                        raise ValueError("会话包含无效的逻辑状态。")
                    if kind == "bus" and re.search(b"[^01xz\n]", block):
                        raise ValueError("会话包含无效的总线状态。")
                    private.write(block)
            descriptors.append((kind, start, count, private.tell()-start))
        private.flush()
        backing = mmap.mmap(private.fileno(), 0, access=mmap.ACCESS_READ) if private.tell() else b""
    columns = []
    for kind, start, count, size in descriptors:
        if kind == "double":
            values = FloatColumn(backing, start, 8, count, "d")
        elif kind == "digital":
            values = LogicBytes(memoryview(backing)[start:start+size])
        else:
            offsets = array("Q", [0])
            pos = start
            while pos < start+size:
                end = backing.find(b"\n", pos, start+size)
                if end <= pos:
                    raise ValueError("会话包含无效的总线记录。")
                pos = end+1
                offsets.append(pos-start)
            if len(offsets) != count+1:
                raise ValueError("总线记录数量不匹配。")
            values = BusLabels(memoryview(backing)[start:start+size], offsets)
        columns.append(values)
    for run in manifest["runs"]:
        axes, local_ids = [], {}
        for trace in run["traces"]:
            _, kind, axis_id, values_id = trace
            expected = "double" if kind == "analog" else kind
            for index, dtype in ((axis_id,"double"),(values_id,expected)):
                if type(index) is not int or not 0 <= index < len(columns) or descriptors[index][0] != dtype:
                    raise ValueError("无效的信号列引用。")
            if axis_id not in local_ids:
                local_ids[axis_id] = len(axes)
                axes.append(columns[axis_id])
            trace[2:] = [local_ids[axis_id], columns[values_id]]
        run["axes"] = axes
    return manifest
