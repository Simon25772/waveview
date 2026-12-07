"""Read one-dimensional Spectre PSF ASCII waveform sweeps."""

import math
import re
from pathlib import Path


_QUOTED = r'"(?:[^"\\]|\\.)*"'
_TOKEN = re.compile(_QUOTED + r'|[()]|[^\s()"]+')
_SECTIONS = {"HEADER", "TYPE", "SWEEP", "TRACE", "VALUE", "END"}


def _name(token):
    if not token.startswith('"') or not token.endswith('"'):
        raise ValueError("PSF 信号名称应使用引号。")
    return re.sub(r"\\(.)", r"\1", token[1:-1])


def _lines(stream):
    for line_number, raw in enumerate(stream, 1):
        if b"\0" in raw:
            raise ValueError("此文件是二进制 PSF 或 PSFXL。请使用 Spectre 的 psfascii 输出。")
        try:
            line = raw.decode("utf-8-sig").strip()
        except UnicodeDecodeError as exc:
            raise ValueError(f"PSF 第 {line_number} 行无法解码。请提供 PSF ASCII 文本。") from exc
        if line:
            yield line_number, line


def _declarations(lines):
    section, axis, unit, title, simulator = "", None, "", "", ""
    types, traces, groups = {}, {}, {}
    pending = []
    group_count = 0
    depth = 0
    for number, line in lines:
        if not section and line != "HEADER":
            raise ValueError("文件缺少 PSF ASCII HEADER，请检查是否为二进制 PSF 或 PSFXL。")
        if depth == 0 and line in _SECTIONS:
            section = line
            if section == "VALUE":
                break
            continue
        tokens = _TOKEN.findall(line)
        if depth:
            if section == "SWEEP" and len(tokens) >= 2 and tokens[0] == '"units"':
                unit = _name(tokens[1])
            depth += tokens.count("(") - tokens.count(")")
            continue
        if len(tokens) < 2:
            raise ValueError(f"无法解析 PSF 第 {number} 行的声明。")
        key, target = _name(tokens[0]), tokens[1]
        if section == "HEADER" and key == "analysis name":
            title = _name(target)
        elif section == "HEADER" and key == "simulator":
            simulator = _name(target)
        elif section == "TYPE":
            types[key] = target
        elif section == "SWEEP":
            if axis is not None:
                raise ValueError("当前支持单轴 PSF 扫描。")
            axis = key
        elif section == "TRACE":
            if target == "GROUP":
                if group_count or key in groups or len(tokens) < 3:
                    raise ValueError(f"PSF 信号组声明无效（第 {number} 行）。")
                group_count = int(tokens[2])
                if group_count <= 0:
                    raise ValueError(f"PSF 信号组为空（第 {number} 行）。")
                pending = groups[key] = []
            else:
                if key in traces or key in groups or key == axis:
                    raise ValueError(f"PSF 信号名称重复：{key}")
                kind = types.get(_name(target))
                if kind not in ("FLOAT", "COMPLEX", "INT", "LONG", "BYTE"):
                    raise ValueError(f"暂不支持 PSF 信号 {key} 的类型 {target}。")
                traces[key] = kind
                if group_count:
                    pending.append(key)
                    group_count -= 1
                else:
                    groups[key] = [key]
        depth = tokens.count("(") - tokens.count(")")
        if depth < 0:
            raise ValueError(f"PSF 第 {number} 行的括号不匹配。")
    if not axis or not traces or section != "VALUE" or group_count:
        raise ValueError("需要具有一个 SWEEP 轴、TRACE 声明和 VALUE 数据的完整 PSF ASCII 波形。")
    return axis, unit or axis, title, simulator, traces, groups


def _tokens(lines):
    for _, line in lines:
        yield from _TOKEN.findall(line)


def _value(tokens, kind):
    word = next(tokens)
    if kind != "COMPLEX":
        return float(word)
    if word != "(":
        raise ValueError("PSF 复数值缺少左括号。")
    real, imag = float(next(tokens)), float(next(tokens))
    if next(tokens) != ")":
        raise ValueError("PSF 复数值缺少右括号。")
    return complex(real, imag)


def read_psf(path):
    """Return [(analysis name, Dataset)] for a single-axis ASCII or classic binary PSF sweep."""
    from waveview import Dataset, Signal

    with open(path, "rb") as stream:
        prefix = stream.read(128).lstrip(b"\xef\xbb\xbf \t\r\n")
        if not prefix.startswith(b"HEADER") or b"\0" in prefix:
            from psf_binary import read_psf_binary
            return read_psf_binary(path)
        stream.seek(0)
        lines = iter(_lines(stream))
        axis_name, unit, title, simulator, traces, groups = _declarations(lines)
        values = {key: [] for key in traces}
        axis = []
        recorded = set()
        tokens = iter(_tokens(lines))
        try:
            for token in tokens:
                if token == "END":
                    break
                name = _name(token)
                if name == axis_name:
                    if axis and len(recorded) != len(traces):
                        raise ValueError("PSF 扫描点缺少一个或多个信号值。")
                    coordinate = float(next(tokens))
                    if not math.isfinite(coordinate):
                        raise ValueError("PSF 扫描轴包含非有限坐标。")
                    axis.append(coordinate)
                    recorded.clear()
                else:
                    if name not in groups or not axis:
                        raise ValueError(f"PSF 数据中出现未预期的信号或组 {name}。")
                    for key in groups[name]:
                        if key in recorded:
                            raise ValueError(f"PSF 同一扫描点重复记录了 {key}。")
                        values[key].append(_value(tokens, traces[key]))
                        recorded.add(key)
            else:
                raise ValueError("PSF 数据缺少 END。")
        except StopIteration as exc:
            raise ValueError("PSF 文件在扫描点记录中途结束。") from exc
        if not axis or len(recorded) != len(traces) or next(tokens, None) is not None:
            raise ValueError("PSF 最后一组扫描数据不完整，或 END 后存在额外数据。")

    if axis[0] > axis[-1]:
        axis.reverse()
        for samples in values.values():
            samples.reverse()
    if any(a > b for a, b in zip(axis, axis[1:])):
        raise ValueError("当前支持单调的 PSF 扫描轴。请分别导出参数扫描结果。")
    signals = []
    for key, samples in values.items():
        if traces[key] == "COMPLEX":
            for suffix, component in (("Re", lambda v: v.real), ("Im", lambda v: v.imag),
                                      ("幅值", abs), ("相位 °", lambda v: math.degrees(math.atan2(v.imag, v.real)))):
                signals.append(Signal(f"{key} · {suffix}", axis, list(map(component, samples))))
        else:
            signals.append(Signal(key, axis, samples))
    data = Dataset(signals, axis[0], axis[-1], unit)
    data.simulator_name = simulator
    return [(title or Path(path).stem, data)]
