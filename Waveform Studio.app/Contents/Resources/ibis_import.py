"""Extract IBIS buffer characteristics and recorded voltage-time waveforms."""
from collections import Counter
import math
from pathlib import Path
import re

from text_wave_import import engineering_number


_KEYWORD = re.compile(r"^\[([^]]+)\]\s*(.*)$")
_COMMENT = re.compile(r"^\[comment char\]\s+(.)(?:_char)?\s*$", re.I)
_SECTIONS = {"pullup": ("V", "A"), "pulldown": ("V", "A"),
             "gnd clamp": ("V", "A"), "power clamp": ("V", "A"),
             "isso pu": ("V", "A"), "isso pd": ("V", "A"),
             "rising waveform": ("s", "V"), "falling waveform": ("s", "V"),
             "composite current": ("s", "A")}
_FIXTURE = re.compile(r"^((?:[RLCV]_fixture|[RLC]_dut)(?:_min|_max)?)\s*(?:=\s*)?(\S+)", re.I)


def read_ibis(path):
    from waveview import Dataset, Signal

    version = None
    model = ""
    active = None
    tables = []
    counts = Counter()
    comment = "|"
    with open(path, encoding="utf-8-sig", errors="replace") as stream:
        for number, raw in enumerate(stream, 1):
            if match := _COMMENT.match(raw.strip()):
                comment = match[1]
                continue
            line = raw.partition(comment)[0].strip()
            if not line:
                continue
            if match := _KEYWORD.match(line):
                key = " ".join(match[1].replace("_", " ").casefold().split())
                text = match[2].strip()
                active = None
                if key == "ibis ver":
                    version = text
                elif key in ("model", "submodel"):
                    model = text.split()[0] if text else ""
                elif key in ("component", "end"):
                    model = ""
                elif key in _SECTIONS and model:
                    counts[model, key] += 1
                    active = (model, key, counts[model, key], [], {})
                    tables.append(active)
                continue
            if active:
                rows, fixture = active[-2:]
                if match := _FIXTURE.match(line):
                    fixture[match[1]] = match[2]
                    continue
                words = line.split()
                if len(words) != 4:
                    raise ValueError(f"IBIS 第 {number} 行需要横轴和 typ/min/max 四列。")
                try:
                    values = [math.nan if word.upper() == "NA" else engineering_number(word) for word in words]
                except ValueError as error:
                    raise ValueError(f"IBIS 第 {number} 行数值无效。") from error
                if not math.isfinite(values[0]):
                    raise ValueError(f"IBIS 第 {number} 行横轴无效。")
                rows.append(values)
    plots = []
    for model, key, index, rows, fixture in tables:
        if not rows:
            continue
        rows.sort(key=lambda row: row[0])
        axis = [row[0] for row in rows]
        axis_unit, sample_unit = _SECTIONS[key]
        title = f"{model} / {key}"
        if counts[model, key] > 1:
            title += f" #{index}"
        signals = []
        for index, corner in enumerate(("typ", "min", "max"), 1):
            values = [row[index] for row in rows]
            if any(math.isfinite(number) for number in values):
                signal = Signal(f"{key} · {corner}", axis, values)
                signal.unit = sample_unit
                signals.append(signal)
        if signals:
            dataset = Dataset(signals, axis[0], axis[-1], axis_unit)
            dataset.result_properties = {"model": model, "IBIS revision": version, **fixture}
            plots.append((title, dataset))
    if version is None or not plots:
        raise ValueError(f"未找到带 I/V 或 V/T 表格的 IBIS 模型：{Path(path).name}")
    return plots
