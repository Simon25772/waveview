"""Read Keysight CITIfile measurement packages and parametric sweeps."""

import cmath
import itertools
import math


def _complex(text, form):
    real, other = (float(value) for value in text.replace(",", " ").split())
    if form == "RI":
        return complex(real, other)
    radius = 10.0 ** (real / 20.0) if form == "DBANGLE" else real
    return cmath.rect(radius, math.radians(other))


def _segment(text):
    command, left, right, count = text.split()
    if command.upper() != "SEG":
        raise ValueError(f"未知的 CITIfile 分段定义：{text}")
    left, right, count = float(left), float(right), int(count)
    if count < 1:
        raise ValueError("CITIfile 分段必须包含至少一个测量点。")
    return [left + (right - left) * index / max(1, count - 1) for index in range(count)]


def _make_plots(title, variables, traces, axes, arrays):
    if not variables or not traces or len(traces) != len(arrays):
        raise ValueError("CITIfile 缺少自变量或数据。")
    shape = [count for name, count in variables]
    if len(variables) != len(axes) or any(not axis or len(axis) != count for axis, count in zip(axes, shape)):
        raise ValueError("CITIfile 扫描轴长度与 VAR 定义不匹配。")
    if any(len(column) != math.prod(shape) for column in arrays):
        raise ValueError("CITIfile 数据长度与 VAR 定义不匹配。")
    if not all(math.isfinite(value) for axis in axes for value in axis):
        raise ValueError("CITIfile 自变量包含非有限坐标。")

    varying = next((index for index, (name, count) in enumerate(variables)
                    if name.upper() in ("FREQ", "FREQUENCY", "TIME")), len(axes) - 1)
    parameter_indices = [index for index in range(len(axes)) if index != varying]
    strides = [math.prod(shape[index + 1:]) for index in range(len(shape))]
    name = variables[varying][0]
    axis = axes[varying]
    order = sorted(range(len(axis)), key=axis.__getitem__)
    coordinate_axis = [axis[index] for index in order]
    for sweep in itertools.product(*(range(shape[index]) for index in parameter_indices)):
        first = sum(strides[index] * value for index, value in zip(parameter_indices, sweep))
        data_indices = [first + strides[varying] * index for index in order]
        parameters = {variables[index][0]: axes[index][choice]
                      for index, choice in zip(parameter_indices, sweep)}
        yield _plot(title, name, traces, coordinate_axis, arrays, data_indices, parameters)


def _plot(title, axis_name, traces, axis, arrays, data_indices, parameters):
    from waveview import Dataset, Signal

    signals = []
    for (trace_name, form), values in zip(traces, arrays):
        if form == "MAG":
            signals.append(Signal(trace_name, axis, [float(values[index]) for index in data_indices]))
            continue
        samples = [_complex(values[index], form) for index in data_indices]
        for suffix, transform in (
            ("Re", lambda value: value.real),
            ("Im", lambda value: value.imag),
            ("幅值", abs),
            ("相位 °", lambda value: math.degrees(cmath.phase(value))),
        ):
            signals.append(Signal(f"{trace_name} · {suffix}", axis, list(map(transform, samples))))
    unit = {"FREQ": "Hz", "FREQUENCY": "Hz", "TIME": "s"}.get(axis_name.upper(), axis_name)
    if parameters:
        title += " · " + ", ".join(f"{name}={value:g}" for name, value in parameters.items())
    return title, Dataset(signals, axis[0], axis[-1], unit, sweep_parameters=parameters)


def read_citi(path):
    """Return a named Dataset for each CITIfile package and parameter combination."""
    packages = []
    title = None
    mode = None
    with open(path, encoding="utf-8-sig", errors="replace") as stream:
        for raw in stream:
            line = raw.strip()
            if not line or line.startswith(("!", "#")):
                continue
            keyword, *arguments = line.split()
            keyword = keyword.upper()
            if mode is not None:
                end = {"array": "END", "var": "VAR_LIST_END", "segment": "SEG_LIST_END"}[mode]
                if keyword == end or (mode in ("var", "segment") and keyword == "END"):
                    mode = None
                elif mode == "array":
                    arrays[-1].append(line)
                elif mode == "var":
                    axes[-1].extend(map(float, line.split()))
                else:
                    axes[-1].extend(_segment(line))
            elif keyword == "CITIFILE":
                if title is not None:
                    packages.extend(_make_plots(title, variables, traces, axes, arrays))
                if not arguments or arguments[0] not in ("A.01.00", "A.01.01"):
                    raise ValueError("CITIfile 需要 A.01.00 或 A.01.01 格式。")
                title = "CITIfile"
                variables, traces, axes, arrays = [], [], [], []
            elif title is None:
                raise ValueError("未找到 CITIFILE 格式标记。")
            elif keyword == "NAME":
                title = " ".join(arguments) or "CITIfile"
            elif keyword == "VAR" and len(arguments) == 3:
                variables.append((arguments[0], int(arguments[2])))
            elif keyword == "DATA" and len(arguments) == 2:
                name, form = arguments[0], arguments[1].upper()
                if form not in ("RI", "DBANGLE", "MAGANGLE", "MA", "MAG"):
                    raise ValueError(f"未知的 CITIfile DATA 数字格式：{form}")
                traces.append((name, form))
            elif keyword == "VAR_LIST_BEGIN":
                axes.append([])
                mode = "var"
            elif keyword == "SEG_LIST_BEGIN":
                axes.append([])
                mode = "segment"
            elif keyword == "BEGIN":
                arrays.append([])
                mode = "array"
    if mode is not None or title is None:
        raise ValueError("CITIfile 数据块不完整。")
    packages.extend(_make_plots(title, variables, traces, axes, arrays))
    return packages
