"""WaveView text tables, measured samples, and literal SPICE PWL sources."""

import cmath
import csv
import math
from pathlib import Path
import re
import shlex


_SCALE = {"t": 1e12, "g": 1e9, "meg": 1e6, "x": 1e6, "k": 1e3, "m": 1e-3,
          "u": 1e-6, "n": 1e-9, "p": 1e-12, "f": 1e-15, "a": 1e-18}
_NUMERIC = re.compile(r"([-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[ed][-+]?\d+)?)([a-z]*)", re.I)
_FORMATS = {"table", "complex-ri", "complex-ma", "complex-mp", "2dsweep",
            "2dsweep-ri", "2dsweep-ma", "2dsweep-mp"}
_PWL = re.compile(r"^([vi]\S*)\s+\S+\s+\S+\s+(?:DC\s+\S+\s+)?PWL\s*\(([^()]*)\)\s*$", re.I)
_PWL_HEAD = re.compile(r"^[vi]\S*\s+\S+\s+\S+\s+(?:DC\s+\S+\s+)?PWL\b", re.I)
_AXIS_UNIT = {"time": "s", "t": "s", "freq": "Hz", "frequency": "Hz", "hertz": "Hz",
              "hz": "Hz", "vgs": "V", "vds": "V", "voltage": "V", "current": "A", "sample": "sample"}


def engineering_number(word):
    word = word.replace("µ", "u").replace("μ", "u")
    if word.casefold() in ("nan", "inf", "+inf", "-inf"):
        return float(word)
    match = _NUMERIC.fullmatch(word)
    if match is None:
        raise ValueError(f"无效数字：{word}")
    digits, suffix = match.groups()
    number = float(digits.lower().replace("d", "e"))
    if not suffix or suffix == "A" or suffix.lower() in ("s", "hz", "v", "amp"):
        return number
    suffix = suffix.lower()
    scale = _SCALE.get("meg" if suffix.startswith("meg") else suffix[0])
    if scale is None:
        raise ValueError(f"未知的工程数值后缀：{suffix}")
    return number * scale


def _fields(line, delimiter):
    if delimiter == "comma" or (delimiter is None and "," in line and not re.search(r"\([^)]*,[^)]*\)", line)):
        return [field.strip() for field in next(csv.reader([line], skipinitialspace=True))]
    if delimiter == "tab":
        return [field.strip() for field in line.split("\t")]
    return shlex.split(line)


def looks_like_text_wave(path):
    path = Path(path)
    if path.suffix.lower() in (".pwl", ".tbl", ".table", ".prn"):
        return True
    if path.suffix.lower() not in (".dat", ".txt", ".sp", ".cir", ".net"):
        return False
    with path.open(encoding="utf-8-sig", errors="replace") as stream:
        head = stream.read(32768)
    if path.suffix.lower() in (".sp", ".cir", ".net"):
        return any(_PWL_HEAD.match(line.strip()) for line in head.splitlines())
    return True


def _read_pwl(lines):
    from waveview import Dataset, Signal

    cards = []
    for number, line in lines:
        if line.startswith(("*", "#", ".")):
            continue
        if line.startswith("+") and cards:
            line = cards.pop()[1] + " " + line[1:].strip()
        cards.append((number, line.partition("$")[0].strip()))
    traces = []
    for number, card in cards:
        if not _PWL_HEAD.match(card):
            continue
        match = _PWL.fullmatch(card)
        if match is None:
            raise ValueError(f"第 {number} 行的 SPICE PWL 需要字面量时间、幅值对。")
        name, block = match.groups()
        fields = re.split(r"[\s,]+", block.strip())
        try:
            if len(fields) < 2 or len(fields) % 2:
                raise ValueError()
            values = list(map(engineering_number, fields))
            timestamps, amplitudes = values[::2], values[1::2]
            if not all(map(math.isfinite, values)) or any(a > b for a, b in zip(timestamps, timestamps[1:])):
                raise ValueError()
        except ValueError as error:
            raise ValueError(f"第 {number} 行的 PWL 采样点无效。") from error
        traces.append(Signal(name, timestamps, amplitudes))
    if not traces:
        raise ValueError("没有找到字面量 SPICE 电压或电流 PWL 源。")
    return [("SPICE PWL", Dataset(traces, min(s.time[0] for s in traces), max(s.time[-1] for s in traces), "s"))]


def _unit(axis_label, unit):
    if unit:
        return unit
    explicit = re.search(r"[\[(]([^()\[\]]+)[\])]$", axis_label)
    if explicit:
        return explicit.group(1)
    return _AXIS_UNIT.get(axis_label.casefold(), axis_label)


def _components(first, second, form):
    if form == "ri":
        return complex(first, second)
    angle = math.radians(second) if form == "ma" else second
    return cmath.rect(first, angle)


def _decode_plot(rows, header, form, x_column, start, step, unit, parameters):
    from waveview import Dataset, Signal

    if not rows:
        raise ValueError("文本波形中没有样本。")
    complex_data = form is not None
    width = len(rows[0][1])
    if x_column is None:
        x_column = 0 if width > 1 and (complex_data and width % 2 == 1 or not complex_data) else False
    if x_column is not False and (isinstance(x_column, bool) or not isinstance(x_column, int)
                                  or not 0 <= x_column < width):
        raise ValueError("文本波形横轴列号无效。")
    if complex_data and x_column is not False and x_column != 0:
        raise ValueError("已声明的复数波形格式要求横轴在首列。")
    value_columns = [index for index in range(width) if x_column is False or index != x_column]
    step_width = 2 if complex_data else 1
    if not value_columns or len(value_columns) % step_width:
        raise ValueError("文本波形的复数分量或数值列不完整。")
    expected = len(value_columns) // step_width

    if header:
        header_has_axis = len(header) == expected + 1 and x_column is not False
        if not header_has_axis and len(header) != expected:
            raise ValueError("文本波形的信号表头与数据列数不符。")
        header_index = min(x_column, len(header) - 1) if header_has_axis else None
        axis_label = header[header_index] if header_has_axis else "TIME" if x_column is not False else "sample"
        names = [name for index, name in enumerate(header) if index != header_index]
    else:
        axis_label = "TIME" if x_column is not False else "sample"
        names = [f"列 {index + 1}" for index in range(expected)]

    resolved_unit = _unit(axis_label, unit)
    timeline = []
    data = [[] for _ in names]
    for index, (number, fields) in enumerate(rows):
        if len(fields) != width:
            raise ValueError(f"文本波形第 {number} 行的列数不符。")
        values = list(map(engineering_number, fields))
        coordinate = start + index * step if x_column is False else values[x_column]
        if not math.isfinite(coordinate) or (timeline and coordinate < timeline[-1]):
            raise ValueError(f"文本波形第 {number} 行的横轴值无效或倒序。")
        timeline.append(coordinate)
        for value_index, signal in enumerate(data):
            column = value_columns[value_index * step_width]
            if complex_data:
                other = value_columns[value_index * step_width + 1]
                signal.append(_components(values[column], values[other], form))
            else:
                signal.append(values[column])

    signals = []
    for name, values in zip(names, data):
        if complex_data:
            for suffix, transform in (
                ("Re", lambda value: value.real), ("Im", lambda value: value.imag), ("幅值", abs),
                ("相位 °", lambda value: math.degrees(cmath.phase(value))),
            ):
                signals.append(Signal(f"{name} · {suffix}", timeline, list(map(transform, values))))
        else:
            signals.append(Signal(name, timeline, values))
    caption = "波形表"
    if parameters:
        caption += " · " + ", ".join(f"{name}={value:g}" for name, value in parameters.items())
    return caption, Dataset(signals, timeline[0], timeline[-1], resolved_unit, sweep_parameters=parameters)


def read_text_wave(path, *, x_column=None, start=0.0, step=1.0, unit=None, delimiter=None):
    """Import a WaveView table, unmarked measurements, or a literal PWL netlist.

    x_column is a zero-based index, False to generate an axis, or None for the
    conventional first column when at least two numerical columns are present.
    """
    if not math.isfinite(start) or not math.isfinite(step) or step <= 0:
        raise ValueError("生成横轴需要有限起点及正的采样间隔。")
    if delimiter not in (None, "comma", "tab", "space"):
        raise ValueError("未知的文本列分隔符。")
    with open(path, encoding="utf-8-sig") as stream:
        lines = [(number, line.strip()) for number, line in enumerate(stream, 1) if line.strip()]
    if lines and lines[0][1].lower().startswith("#format stimulus"):
        from design_stimuli import read_stimulus
        return read_stimulus(lines)
    if any(_PWL_HEAD.match(line) for _, line in lines):
        return _read_pwl(lines)

    plots = []
    form = None
    sweep_name = None
    sweep_value = None
    format_seen = False
    comment_names = False
    header = None
    comment = None
    rows = []
    saw_samples = False
    for number, line in lines:
        identifier, *rest = line.split(maxsplit=1)
        args = rest[0] if rest else ""
        key = identifier.lower()
        if key == "#format":
            words = args.split()
            if format_seen or saw_samples or not words or words[0].lower() not in _FORMATS:
                raise ValueError(f"第 {number} 行包含无效或重复的 #format。")
            word = words[0].lower()
            format_seen = True
            form = word.partition("-")[2] or None
            if word.startswith("2dsweep"):
                if len(words) < 2 or words[1].startswith("#"):
                    raise ValueError("双轴扫描格式缺少外层参数名称。")
                sweep_name = words[1]
            modifiers = {value.lower() for value in words[1:]}
            if "#dataonly" in modifiers and x_column is None:
                x_column = False
            comment_names = "#cmt_name" in modifiers
        elif key == "#sweep":
            if sweep_name is None:
                raise ValueError(f"第 {number} 行的 #sweep 缺少 2dsweep 格式声明。")
            if rows:
                plots.append(_decode_plot(rows, header, form, x_column, start, step, unit,
                                          {sweep_name: sweep_value}))
                rows, comment = [], None
            sweep_value = engineering_number(args.strip())
            if not math.isfinite(sweep_value):
                raise ValueError("外层扫描值必须是有限数。")
        elif line.startswith("#"):
            comment = line[1:].strip()
        elif not line.startswith(("*", "!", ";")):
            fields = _fields(line, delimiter)
            if not fields:
                continue
            try:
                engineering_number(fields[0])
            except ValueError:
                if rows:
                    raise ValueError(f"第 {number} 行无法解析为样本。") from None
                header = fields
            else:
                if not saw_samples and comment_names and comment:
                    header = _fields(comment, delimiter)
                if sweep_name is not None and sweep_value is None:
                    raise ValueError(f"第 {number} 行的双轴扫描数据缺少 #sweep 值。")
                rows.append((number, fields))
                saw_samples = True
    params = {} if sweep_name is None else {sweep_name: sweep_value}
    if sweep_name is not None and sweep_value is None:
        raise ValueError("双轴扫描数据缺少 #sweep 值。")
    plots.append(_decode_plot(rows, header, form, x_column, start, step, unit, params))
    return plots
