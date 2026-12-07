"""Portable, compressed waveform sessions and sample-table export."""
import csv
from contextlib import contextmanager
import gzip
import json
import math
import os
from itertools import pairwise
from zipfile import BadZipFile
from zlib import error as CompressionError

from column_session import needs_columns, read_columns, write_columns
from sample_storage import FloatColumn, LogicBytes, BusLabels
from pathlib import Path
from tempfile import NamedTemporaryFile


def _number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def finite(value):
    return _number(value) and math.isfinite(value)


def _write_json(path, runs, active, basket):
    packed = []
    for name, data, view in runs:
        axis_ids = {}
        axes = []
        traces = []
        for signal in data.signals:
            key = id(signal.time)
            if key not in axis_ids:
                axis_ids[key] = len(axes)
                axes.append(signal.time)
            values = ([v if math.isfinite(v) else str(v) for v in signal.values]
                      if signal.kind == "analog" else signal.values)
            traces.append([signal.name, signal.kind, axis_ids[key], values])
        packed.append(dict(name=name, start=data.start, end=data.end, unit=data.unit,
                           axes=axes, traces=traces, view=view, sweep_parameters=data.sweep_parameters,
                                  port_impedances=data.port_impedances, carrier_magnitude=data.carrier_magnitude))
    with gzip.open(path, "wt", encoding="utf-8") as stream:
        json.dump(dict(version=1, runs=packed, active=active, basket=basket), stream, ensure_ascii=False,
                  allow_nan=False, separators=(",", ":"))


def write_session(path, runs, active, basket=()):
    path = Path(path)
    with NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        pending = Path(tmp.name)
    try:
        writer = write_columns if needs_columns(runs) else _write_json
        writer(pending, runs, active, basket)
        os.replace(pending, path)
    finally:
        pending.unlink(missing_ok=True)


def read_session(path):
    from waveview import Dataset, Signal
    with open(path, "rb") as stream:
        columnar = stream.read(4) == b"PK\x03\x04"
    try:
        if columnar:
            doc = read_columns(path)
        else:
            with gzip.open(path, "rt", encoding="utf-8") as stream:
                doc = json.load(stream)
            if doc["version"] != 1:
                raise ValueError("不支持此版本的会话。")
        runs = []
        for run in doc["runs"]:
            axes = run["axes"]
            start, end = run["start"], run["end"]
            if not finite(start) or not finite(end) or end < start:
                raise ValueError()
            for axis in axes:
                if (not isinstance(axis, (list, FloatColumn)) or not all(map(math.isfinite if columnar else finite, axis)) or
                    any(a > b for a, b in pairwise(axis)) or
                    (axis and not start <= axis[0] <= axis[-1] <= end)):
                    raise ValueError()
            signals = []
            for name, kind, index, values in run["traces"]:
                if (not isinstance(name, str) or kind not in ("analog", "digital", "bus")
                    or type(index) is not int or not 0 <= index < len(axes)
                    or not isinstance(values, (FloatColumn, LogicBytes, BusLabels) if columnar else list)
                    or len(values) != len(axes[index])):
                    raise ValueError()
                if not columnar and kind == "analog":
                    if any(v not in (None, 'nan', 'inf', '-inf') and not finite(v) for v in values):
                        raise ValueError()
                    values = [math.nan if v is None else float(v) for v in values]
                elif not columnar and not all(isinstance(v, str) and v and all(c in "01xz" for c in v)
                             for v in values):
                    raise ValueError()
                signals.append(Signal(name, axes[index], values, kind))
            view = run["view"]
            if (not signals or not isinstance(run["name"], str) or not isinstance(run["unit"], str)
                or not finite(view["left"]) or not finite(view["right"]) or view["left"] >= view["right"]
                or len(view["cursors"]) != 2 or not all(t is None or finite(t) for t in view["cursors"])
                or not all(type(i) is int and 0 <= i < len(signals) for i in view["selected"])):
                raise ValueError()
            if "navigation_link" in view:
                from navigation_links import valid_settings
                if not valid_settings(view["navigation_link"]):
                    raise ValueError("无效的联动组")
            if "drawings" in view:
                from plot_notes import valid_notes
                if not isinstance(view["drawings"],dict) or not all(
                    isinstance(idx,str) and idx.isdecimal() and 0<=int(idx)<len(signals) and valid_notes(notes)
                    for idx,notes in view["drawings"].items()):
                    raise ValueError("无效的图表标注")
            if "yscales" in view:
                from amplitude_axis import valid_axes
                if not valid_axes(view["yscales"], signals):
                    raise ValueError("无效的纵轴设置。")
            if "monitors" in view:
                from monitors import valid_settings
                if not valid_settings(view["monitors"], signals):
                    raise ValueError("无效的游标或监测器。")
            if "layouts" in view:
                from panel_layouts import validate_layouts
                validate_layouts(view["layouts"], len(signals))
            params = run.get("sweep_parameters", {})
            if not isinstance(params, dict) or not all(isinstance(k, str) and k and finite(v) for k, v in params.items()):
                raise ValueError("无效的扫描参数。")
            refs=run.get("port_impedances",[])
            if not isinstance(refs,list) or len(refs)>32 or any(not finite(z) or z<=0 for z in refs):
                raise ValueError("无效的端口参考阻抗。")
            carrier=run.get("carrier_magnitude")
            if carrier is not None and (not finite(carrier) or carrier<=0):
                raise ValueError("无效的载波幅度。")
            runs.append([run["name"], Dataset(signals,start,end,run["unit"],params,tuple(refs),carrier),view])
        active = doc["active"]
        if type(active) is not int or not 0 <= active < len(runs):
            raise ValueError()
        basket = []
        for r, i in doc.get("basket", []):
            if type(r) != int or type(i) != int or not 0 <= r < len(runs) or not 0 <= i < len(runs[r][1].signals):
                raise ValueError()
            basket.append((r, i))
        from formula_sweeps import bind_groups
        groups={}
        for title,data,view in runs:
            if data.sweep_parameters and view.get("source_path"):
                groups.setdefault(view["source_path"],[]).append((view.get("source_plot") or title,data))
        for plots in groups.values():bind_groups(plots)
        return runs, active, basket
    except (BadZipFile, CompressionError, RuntimeError, IndexError, KeyError, TypeError, OverflowError, ValueError) as exc:
        raise ValueError("会话格式有误或版本不受支持。") from exc


@contextmanager
def write_text_atomically(path, encoding="utf-8"):
    with NamedTemporaryFile(dir=Path(path).parent, delete=False, mode="w",
                            newline="", encoding=encoding) as stream:
        pending = Path(stream.name)
        try:
            yield stream
            stream.close()
            os.replace(pending, path)
        finally:
            pending.unlink(missing_ok=True)


def export_samples(path, data, signals):
    """Write native sample times and exact logic states without resampling."""
    with write_text_atomically(path, encoding="utf-8-sig") as stream:
        writer = csv.writer(stream)
        writer.writerow(["id", "signal", "kind", "axis", "unit", "value", "start", "end"])
        for i, signal in enumerate(signals):
            samples = zip(signal.time, signal.values) if signal.time else [("", "")]
            writer.writerows((i, signal.name, signal.kind, x, data.unit, y, data.start, data.end)
                             for x, y in samples)
