"""Cadence WSF 2.00 ASCII as emitted by PrimeSim HSPICE CDS=2."""
from pathlib import Path
import math

from psf_import import _TOKEN, _name
from text_wave_import import engineering_number


_UNITS = {"#seconds": "s", "#herz": "Hz", "#hertz": "Hz", "#volts": "V", "#amps": "A"}


def is_wsf(path):
    with open(path, "rb") as stream:
        signature = stream.read(224).lstrip(b"\xef\xbb\xbf \t\r\n").lower()
    return signature.startswith(b"header") and b'"wsfversion"' in signature


def read_wsf(path):
    from waveview import Dataset, Signal

    header = {}
    state = ""
    type_units = [""]
    axis_name = unit = ""
    declarations = []
    group_remaining = 0
    axis, values = [], []

    def type_unit(token):
        index = int(token)
        if not 0 < index < len(type_units):
            raise ValueError(f"WSF 未知的数据类型：{token}")
        return type_units[index]

    with open(path, encoding="utf-8-sig", errors="strict") as stream:
        for number, raw in enumerate(stream, 1):
            line = raw.strip()
            if not line:
                continue
            directive = line.casefold()
            if directive == "end":
                state = "end"
                break
            if directive in ("header", "type", "sweep", "variable", "value"):
                state = directive
                if state == "value":
                    if not axis_name or not declarations or group_remaining:
                        raise ValueError("WSF 缺少完整的扫描轴或信号声明。")
                    values = [[] for _ in declarations]
                continue
            words = _TOKEN.findall(line)
            if state == "header" and len(words) == 2:
                header[_name(words[0]).casefold()] = _name(words[1]).strip()
            elif state == "type" and len(words) >= 2 and words[1].casefold() == "float":
                typedef = _name(words[0]).casefold()
                type_units.append(_UNITS.get(typedef, typedef.lstrip("#")))
            elif state == "sweep" and not axis_name and len(words) >= 2:
                axis_name = _name(words[0])
                unit = type_unit(words[1])
            elif state == "variable" and len(words) >= 2:
                if words[1].casefold() == "group" and len(words) == 3 and group_remaining == 0:
                    group_remaining = int(words[2])
                else:
                    declarations.append((_name(words[0]), type_unit(words[1])))
                    group_remaining = max(0, group_remaining - 1)
            elif state == "value" and line.upper().startswith("TRAILER "):
                continue
            elif state == "value" and len(words) == 2 + 2 * len(declarations):
                if words[0] != "1" or any(marker != "2" for marker in words[2::2]):
                    raise ValueError(f"WSF 第 {number} 行的数据记录标签不支持。")
                coordinate = engineering_number(words[1])
                if not math.isfinite(coordinate):
                    raise ValueError(f"WSF 第 {number} 行包含非有限扫描坐标。")
                axis.append(coordinate)
                for column, word in zip(values, words[3::2]):
                    column.append(engineering_number(word))
            else:
                raise ValueError(f"WSF 第 {number} 行无法识别，或有不受支持的多轴记录。")
    if not axis or state != "end" or header.get("wsfversion") != "2.00" or header.get("#sweeps") != "1":
        raise ValueError("需要单扫描轴的 WSF 2.00 ASCII 文件。")
    if any(x > y for x, y in zip(axis, axis[1:])):
        order = sorted(range(len(axis)), key=axis.__getitem__)
        axis = [axis[i] for i in order]
        values = [[column[i] for i in order] for column in values]
    signals = []
    for (name, yunit), column in zip(declarations, values):
        signal = Signal(name, axis, column)
        signal.unit = yunit
        signals.append(signal)
    dataset = Dataset(signals, axis[0], axis[-1], unit or axis_name)
    dataset.simulator_name = header.get("simulator", "")
    return [(header.get("runtype") or Path(path).stem, dataset)]
