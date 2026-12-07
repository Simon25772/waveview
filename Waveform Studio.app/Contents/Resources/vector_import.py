"""Read HSIM/HSPICE ASCII digital vector tables and their recorded logic states."""
from pathlib import Path
import math
import re

from analysis_tools import TIME_SCALE
from text_wave_import import engineering_number


_RANGE = re.compile(r"^.+(?:\[(\d+)[:-](\d+)\]|<(\d+)[:-](\d+)>)$")
_IGNORE = {"io", "mask", "delay", "tdelay", "slope", "rise", "fall", "trise", "tfall", "vih", "vil", "voh", "vol",
           "logichv", "logiclv", "vhth", "vlth", "resistance", "check_window", "outz", "simtype"}
_VAL = set("0123456789abcdefxzu")


def _records(path):
    pending = ""
    with open(path, encoding="utf-8-sig", errors="strict") as stream:
        for raw in stream:
            line = raw.partition(";")[0].strip()
            if not line or line.startswith("*"):
                continue
            if line.startswith("+"):
                pending = pending.rstrip("\\") + " " + line[1:].strip()
            elif pending.endswith("\\"):
                pending = pending[:-1] + " " + line
            else:
                if pending:
                    yield pending.split()
                pending = line
        if pending:
            yield pending.split()


def _time(word, default):
    if re.fullmatch(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eEdD][-+]?\d+)?", word):
        return engineering_number(word) * default
    suffix = re.search(r"(?:[a-zA-Z]+)$", word)
    if suffix and suffix[0].casefold() in TIME_SCALE:
        return engineering_number(word[:suffix.start()]) * TIME_SCALE[suffix[0].casefold()]
    return engineering_number(word)


def _bus_width(name):
    if match := _RANGE.fullmatch(name):
        a, b = map(int, [index for index in match.groups() if index is not None])
        return abs(a - b) + 1
    return 1


def read_vector(path):
    from waveview import Dataset, Signal

    radix = []
    names = []
    widths = []
    unit = 1e-9
    period_word = None
    period = None
    tskip = False
    axis = []
    columns = []
    for words in _records(path):
        key, fields = words[0].casefold(), words[1:]
        if not axis and key in ("signal", "vname"):
            names.extend(fields)
            continue
        if not axis and key == "radix":
            digits = "".join(fields)
            if any(char not in "1234" for char in digits):
                raise ValueError("向量 RADIX 列宽须为 1 至 4。")
            radix.extend(map(int, digits))
            continue
        if not axis and key == "tunit" and len(fields) == 1:
            token = fields[0].casefold()
            unit = TIME_SCALE[token] if token in TIME_SCALE else _time(token, 1.)
            continue
        if not axis and key == "period" and len(fields) == 1:
            period_word = fields[0]
            continue
        if not axis and key == "tskip":
            tskip = True
            continue
        if not axis and key in _IGNORE:
            continue
        if not axis:
            if not names or not radix or not math.isfinite(unit) or unit <= 0:
                raise ValueError("向量数据前需要 VNAME/SIGNAL、RADIX 和有效时间单位。")
            widths = list(map(_bus_width, names))
            if sum(widths) != sum(radix) and len(widths) == len(radix) and all(a in (1, b) for a, b in zip(widths, radix)):
                widths = radix.copy()
            if sum(widths) != sum(radix) or len({name.casefold() for name in names}) != len(names):
                raise ValueError("向量名称数量、总线宽度或 RADIX 布局不匹配。")
            columns = [[] for _ in widths]
            if period_word is not None:
                period = _time(period_word, unit)
                if not math.isfinite(period) or period <= 0:
                    raise ValueError("向量周期须为正数。")
        if period is None:
            if key == "#" and fields:
                timestamp = (axis[-1] if axis else 0.) + _time(fields.pop(0), unit)
            elif key.startswith("#"):
                timestamp = (axis[-1] if axis else 0.) + _time(key[1:], unit)
            else:
                timestamp = _time(words[0], unit)
            pattern = "".join(fields).casefold()
        else:
            timestamp = len(axis) * period
            pattern = "".join(fields if tskip else words).casefold()
        if not math.isfinite(timestamp) or (axis and timestamp < axis[-1]) or len(pattern) != len(radix):
            raise ValueError("向量时间未递增，或逻辑数据与 RADIX 列数不符。")
        bits = []
        for value, size in zip(pattern, radix, strict=True):
            if value not in _VAL:
                raise ValueError(f"向量逻辑值无效：{value}")
            if value in "xzu":
                bits.append((value if value != "u" else "x") * size)
            else:
                integer = int(value, 16)
                if integer >= 1 << size:
                    raise ValueError(f"向量值 {value} 超过 {size} 位。")
                bits.append(format(integer, f"0{size}b"))
        axis.append(timestamp)
        expanded = "".join(bits)
        start = 0
        for width, column in zip(widths, columns, strict=True):
            column.append(expanded[start:start + width])
            start += width
    if not axis:
        raise ValueError("没有可显示的数字向量数据。")
    signals = [Signal(name, axis, column, "digital" if width == 1 else "bus")
               for name, width, column in zip(names, widths, columns, strict=True)]
    return [(f"Vector · {Path(path).stem}", Dataset(signals, axis[0], axis[-1], "s"))]
