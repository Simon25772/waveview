"""Read single-ended Touchstone 1.x and 2.0 network data and two-port noise."""

import cmath
import math
from pathlib import Path
import re


_FREQ_UNITS = {"hz": 1, "khz": 1e3, "mhz": 1e6, "ghz": 1e9}
_KEYWORD = re.compile(r"\[([^]]+)\]\s*(.*)")


def _option_line(line):
    factor, form, impedance, parameter = 1e9, "ma", 50.0, "s"
    options = iter(line[1:].lower().split())
    for token in options:
        if token in _FREQ_UNITS:
            factor = _FREQ_UNITS[token]
        elif token in ("ma", "db", "ri"):
            form = token
        elif token in ("s", "y", "z", "g", "h"):
            parameter = token
        elif token == "r":
            impedance = float(next(options, "nan"))
        else:
            raise ValueError(f"未知的 Touchstone 选项：{token}")
    if not math.isfinite(impedance) or impedance <= 0:
        raise ValueError("Touchstone 参考阻抗必须为正数。")
    return factor, form, impedance, parameter


def _pairs(ports, shape, order):
    if not 1 <= ports <= 32:
        raise ValueError("Touchstone 端口数必须在 1 到 32 之间。")
    if shape == "full" and ports == 2 and order == "21_12":
        return [(1, 1), (2, 1), (1, 2), (2, 2)]
    all_pairs = [(row, col) for row in range(1, ports + 1) for col in range(1, ports + 1)]
    if shape == "lower":
        return [(row, col) for row, col in all_pairs if row >= col]
    if shape == "upper":
        return [(row, col) for row, col in all_pairs if row <= col]
    return all_pairs


def _frequency(token, factor, series):
    value = token * factor
    if not math.isfinite(value) or value < 0 or (series and value <= series[-1]):
        raise ValueError("Touchstone 的频率在各数据块内必须有限且严格递增。")
    return value


def _complex(first, second, form):
    if form == "ri":
        return complex(first, second)
    radius = first if form == "ma" else 10 ** (first / 20)
    if radius < 0:
        raise ValueError("Touchstone 极坐标幅值不能为负。")
    return cmath.rect(radius, math.radians(second))


def _normalized_factor(parameter, pair, impedance):
    if parameter == "z" or parameter == "h" and pair == (1, 1) or parameter == "g" and pair == (2, 2):
        return impedance
    if parameter == "y" or parameter == "h" and pair == (2, 2) or parameter == "g" and pair == (1, 1):
        return 1 / impedance
    return 1


def _plots(ports, factor, form, parameter, references, pairs, mirrored, data, noise, legacy, impedance):
    from waveview import Dataset, Signal

    frequencies = []
    values = {pair: [] for pair in pairs}
    for frequency, *samples in data:
        frequencies.append(_frequency(frequency, factor, frequencies))
        for index, pair in enumerate(pairs):
            scale = _normalized_factor(parameter, pair, impedance) if legacy else 1
            values[pair].append(scale * _complex(*samples[2*index:2*index+2], form))
    if mirrored:
        for (first, second), samples in list(values.items()):
            values[(second, first)] = samples
    plots = []
    if frequencies:
        coefficients = []
        for (first, second), samples in values.items():
            prefix = f"{parameter.upper()}({first},{second})"
            for label, project in (
                ("dB", lambda value: 20 * math.log10(abs(value)) if value else -math.inf),
                ("相位 °", lambda value: math.degrees(cmath.phase(value))),
                ("Re", lambda value: value.real), ("Im", lambda value: value.imag),
            ):
                coefficients.append(Signal(f"{prefix} · {label}", frequencies, list(map(project, samples))))
        ohms = f"{references[0]:g}" if len(set(references)) == 1 else "/".join(f"{value:g}" for value in references)
        plots.append((f"{parameter.upper()} 参数 · {ohms} Ω",
                      Dataset(coefficients, frequencies[0], frequencies[-1], "Hz", port_impedances=tuple(references))))
    if noise:
        if ports != 2:
            raise ValueError("Touchstone 噪声数据要求两个端口。")
        frequencies = []
        minimum, magnitude, phase, resistance = [], [], [], []
        for frequency, min_noise, radius, angle, rn in noise:
            if radius < 0 or rn < 0:
                raise ValueError("Touchstone 噪声块的反射系数幅度和电阻须为非负数。")
            frequencies.append(_frequency(frequency, factor, frequencies))
            minimum.append(min_noise)
            magnitude.append(radius)
            phase.append(angle)
            resistance.append(rn * impedance if legacy else rn)
        columns = (("Fmin · dB", minimum), ("Γopt · 幅值", magnitude), ("Γopt · 相位 °", phase),
                   ("Rn · Ω", resistance))
        signals = [Signal(name, frequencies, samples) for name, samples in columns]
        plots.append(("噪声参数", Dataset(signals, frequencies[0], frequencies[-1], "Hz", port_impedances=tuple(references))))
    return plots


def read_network(path):
    """Return a network dataset and the optional independent two-port noise dataset."""
    match = re.fullmatch(r"\.s(\d+)p", Path(path).suffix, re.I)
    ports = int(match[1]) if match else 0
    factor, form, impedance, parameter = 1e9, "ma", 50.0, "s"
    version = "1.0"
    shape, order = "full", "21_12"
    mode = "legacy"
    reference = []
    declared_data = declared_noise = None
    declared_ports = False
    saw_order = False
    pairs = None
    data, noise = [], []
    pending = []
    with open(path, encoding="utf-8-sig") as stream:
        for number, line in enumerate(stream, 1):
            line = line.partition("!")[0].strip()
            if not line:
                continue
            if mode == "information":
                if line.casefold() == "[end information]":
                    mode = "header"
                continue
            if mode == "end":
                raise ValueError("Touchstone 在 [End] 后还有额外数据。")
            if line.startswith("#"):
                if data or noise or pending:
                    raise ValueError("Touchstone 数据区不能重新定义选项。")
                # HSPICE .LIN writes per-port reference impedances after R on a legacy S option line.
                words=line[1:].lower().split()
                if version=="1.0" and "s" in words and "r" in words:
                    pivot=words.index("r")+1
                    values=[]
                    for word in words[pivot:]:
                        try:values.append(float(word))
                        except ValueError:break
                    if len(values)>1:
                        reference=values
                        if len(reference)!=ports:
                            raise ValueError("HSPICE 的 S 参数标题需要每端口一个参考阻抗。")
                        line="# "+" ".join(words[:pivot+1]+words[pivot+len(values):])
                factor, form, impedance, parameter = _option_line(line)
                continue
            section = _KEYWORD.fullmatch(line)
            if section:
                name, args = section[1].casefold(), section[2].casefold()
                if pending:
                    raise ValueError("Touchstone 块在一个数据点中途结束。")
                if pairs is not None and name not in ("noise data", "end"):
                    raise ValueError("Touchstone 在网络数据区后包含错误的关键字。")
                if name == "version":
                    if data or args not in ("1.0", "2.0"):
                        raise ValueError(f"不支持的 Touchstone 版本：{args}")
                    version = args
                    if version == "2.0":
                        mode = "header"
                        order = "12_21"
                elif version != "2.0":
                    raise ValueError("Touchstone 1.x 文件不能包含 2.0 关键字。")
                elif name == "number of ports":
                    ports = int(args)
                    declared_ports = True
                elif name == "number of frequencies":
                    declared_data = int(args)
                elif name == "number of noise frequencies":
                    declared_noise = int(args)
                elif name == "matrix format":
                    if args not in ("full", "lower", "upper"):
                        raise ValueError("Touchstone 矩阵格式必须为 Full、Lower 或 Upper。")
                    shape = args
                elif name == "two-port data order":
                    if args not in ("12_21", "21_12"):
                        raise ValueError("Touchstone 的双端口顺序无效。")
                    order, saw_order = args, True
                elif name == "reference":
                    reference = list(map(float, args.split()))
                    mode = "reference"
                elif name == "begin information":
                    mode = "information"
                elif name == "network data":
                    mode = "network"
                elif name == "noise data":
                    if mode != "network" or not data:
                        raise ValueError("Touchstone 噪声数据必须紧随网络数据。")
                    mode = "noise"
                elif name == "end":
                    mode = "end"
                else:
                    raise ValueError(f"不支持的 Touchstone 2.0 关键字：[{name}]")
                continue
            fields = list(map(float, line.split()))
            if not all(map(math.isfinite, fields)):
                raise ValueError(f"Touchstone 第 {number} 行包含非有限数据。")
            if mode == "reference":
                reference.extend(fields)
                continue
            if mode == "header" and declared_ports and declared_data is not None:
                mode = "network"
            if mode not in ("legacy", "network", "noise"):
                raise ValueError(f"Touchstone 第 {number} 行没有对应的数据区块。")
            if pairs is None:
                pairs = _pairs(ports, shape, order)
            if (mode == "legacy" and ports == 2 and data and not pending
                    and len(fields) == 5 and fields[0] <= data[-1][0]):
                mode = "noise"
            pending.extend(fields)
            width = 5 if mode == "noise" else 1 + 2 * len(pairs)
            if len(pending) > width:
                raise ValueError(f"Touchstone 第 {number} 行包含多余数值。")
            if len(pending) == width:
                (noise if mode == "noise" else data).append(pending)
                pending = []
    if pending or not data:
        raise ValueError("Touchstone 缺少完整的网络采样数据。")
    if version == "2.0" and (mode not in ("end", "network", "noise") or not declared_ports or declared_data != len(data)
            or (ports == 2 and not saw_order) or (noise and declared_noise is None)
            or (declared_noise is not None and declared_noise != len(noise))):
        raise ValueError("Touchstone 2.0 的记录数或必需标题不完整。")
    reference = reference or [impedance] * ports
    if len(reference) != ports or any(not math.isfinite(value) or value <= 0 for value in reference):
        raise ValueError("Touchstone [Reference] 需要每端口一个正阻抗。")
    return _plots(ports, factor, form, parameter, reference, pairs, shape != "full",
                  data, noise, version != "2.0", impedance)
