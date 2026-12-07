"""Read HSPICE W-element characteristic impedance tables and matrix data."""
import math
import re

from text_wave_import import engineering_number


_IMPEDANCE = re.compile(r"\[(.+?)\]\s+Characteristic Impedance Matrix", re.I)
_MODEL = re.compile(r"^\.model\s+(\S+)\s+sp\b(.*)$", re.I)
_PARAMETERS = re.compile(r"\b([A-Z_]+)\s*=\s*([^\s,]+)", re.I)
_RLGC_FIELDS = ("Lo", "Co", "Ro", "Go", "Rs", "Gd")


def _coordinates(size):
    return [(row + 1, column + 1) for row in range(size) for column in range(row + 1)]


def _numbers(lines):
    return [engineering_number(word) for line in lines for word in line.split()]


def read_wzo(path):
    from waveview import Dataset, Signal

    title = "HSPICE W-element Z0"
    models = []
    words = []
    with open(path, encoding="utf-8-sig", errors="strict") as stream:
        for raw in stream:
            line = raw.strip()
            if not line:
                continue
            if line.startswith("*"):
                if match := _IMPEDANCE.search(line):
                    title = match[1]
            elif match := _MODEL.fullmatch(line):
                words = [match[2]]
                models.append((title, words))
            elif line.startswith("+") and models:
                words.append(line[1:].strip())
            else:
                raise ValueError("无法识别 HSPICE WZO 模型语句。")
    plots = []
    for title, words in models:
        pieces = re.split(r"\bDATA\s*=\s*(\d+)\b", " ".join(words), maxsplit=1, flags=re.I)
        if len(pieces) != 3:
            raise ValueError("HSPICE WZO 缺少数据点数量。")
        metadata = {param.upper(): value.upper() for param, value in _PARAMETERS.findall(pieces[0])}
        size = int(metadata.get("N", "0"))
        count = int(pieces[1])
        if not 1 <= size <= 256 or count < 1 or metadata.get("MATRIX") != "SYMMETRIC":
            raise ValueError("当前 WZO 读取支持对称阻抗矩阵。")
        ports = _coordinates(size)
        width = 2 * len(ports) + 1
        values = _numbers((pieces[2],))
        if len(values) != count * width:
            raise ValueError("WZO 频率点或端口矩阵列数不匹配。")
        rows = sorted((values[start:start + width] for start in range(0, len(values), width)), key=lambda row: row[0])
        axis = [row[0] for row in rows]
        if not all(v >= 0 and math.isfinite(v) for v in axis) or any(a >= b for a, b in zip(axis, axis[1:])):
            raise ValueError("WZO 频率坐标无效。")
        signals = []
        for index, (row, column) in enumerate(ports):
            name = f"Z0({row},{column})"
            real, imag = (index * 2 + 1, index * 2 + 2)
            pairs = [complex(values[real], values[imag]) for values in rows]
            for suffix, transform in (("Re", lambda value:value.real), ("Im", lambda value:value.imag),
                                      ("幅值", abs), ("相位 °", lambda value:math.degrees(math.atan2(value.imag, value.real)))):
                signal = Signal(f"{name} · {suffix}", axis, [transform(pair) for pair in pairs])
                signal.unit = "deg" if suffix == "相位 °" else "Ohm"
                signals.append(signal)
        plots.append((title, Dataset(signals, axis[0], axis[-1], "Hz")))
    if not plots:
        raise ValueError("文件中没有可读取的 WZO 模型。")
    return plots


def read_rlgc(path):
    from waveview import Dataset, Signal

    rows = []
    with open(path, encoding="utf-8-sig", errors="strict") as stream:
        for line in stream:
            line = line.partition("*")[0].strip()
            if line:
                rows.extend(re.sub(r"[,;()\[\]{}]", " ", line).split())
    if not rows or not rows[0].isdigit() or not 1 <= int(rows[0]) <= 256:
        raise ValueError("HSPICE RLGC 文本必须以导线数量开头。")
    coordinates = _coordinates(int(rows[0]))
    values = [float(word.replace("d", "e").replace("D", "E")) for word in rows[1:]]
    total = len(coordinates) * len(_RLGC_FIELDS)
    if len(values) % len(coordinates) or not 2 * len(coordinates) <= len(values) <= total:
        raise ValueError("RLGC 文本需要两至六个完整的下三角矩阵 Lo、Co、Ro、Go、Rs、Gd。")
    values.extend([0.] * (total - len(values)))
    units = ("H/m", "F/m", "Ohm/m", "S/m", "Ohm/(m·sqrt(Hz))", "S/(m·Hz)")
    signals = []
    index = 0
    for field, unit in zip(_RLGC_FIELDS, units):
        for row, col in coordinates:
            signal = Signal(f"{field}({row},{col})", [0.], [values[index]])
            signal.unit = unit
            signals.append(signal)
            index += 1
    return [("HSPICE RLGC", Dataset(signals, 0., 0., "sample"))]
