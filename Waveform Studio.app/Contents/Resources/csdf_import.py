"""Read Common Simulation Data Format files from HSPICE and PSpice."""

import math
import re
import shlex


_METADATA = re.compile(r"([A-Z][A-Z0-9_]*)\s*=\s*(?:'([^']*)'|\"([^\"]*)\")", re.IGNORECASE)
_AXIS = {"TIME": "s", "HERTZ": "Hz", "FREQUENCY": "Hz", "FREQ": "Hz",
         "VOLTS": "V", "AMPS": "A", "VOLTAGE": "V", "CURRENT": "A"}
_ANALYSIS = {"TR": "Transient Analysis", "AC": "AC Analysis", "DC": "DC Sweep",
             "SW": "DC Sweep", "NOISE": "Noise Analysis"}


def _value(word):
    fields = word.split("/")
    components = [float(x.replace("D", "E").replace("d", "e")) for x in fields]
    if len(components) == 1:
        return components[0]
    if len(components) == 2:
        return complex(*components)
    raise ValueError("无效的 CSDF 数值。")


def _records(path):
    marker, fragments = None, []
    with open(path, encoding="utf-8-sig", errors="replace") as stream:
        for raw in stream:
            line = raw.strip()
            if not line:
                continue
            if line.startswith("#"):
                if marker is not None:
                    yield marker, " ".join(fragments)
                marker = line[1:2].upper()
                fragments = [line[2:].strip()]
            elif marker is not None:
                fragments.append(line)
    if marker is not None:
        yield marker, " ".join(fragments)


def _point(content, width, indexed_radix):
    parts = re.sub(r"\s*([/:])\s*", r"\1", content).split()
    if len(parts) < 2:
        raise ValueError("CSDF 缺少采样坐标或数据列数。")
    x = float(parts[0].replace("D", "E").replace("d", "e"))
    count = int(parts[1])
    if not math.isfinite(x) or count != len(parts) - 2 or count > width:
        raise ValueError("CSDF 数据列数或采样坐标无效。")
    if count == width and all(":" not in value for value in parts[2:]):
        return x, [(index, _value(value)) for index, value in enumerate(parts[2:])]
    changes = {}
    for token in parts[2:]:
        value, separator, index = token.rpartition(":")
        if not separator or not re.fullmatch("[0-9A-Fa-f]+", index):
            raise ValueError("不支持的 CSDF 稀疏节点记录。")
        index = int(index, indexed_radix) - 1
        if not 0 <= index < width:
            raise ValueError("CSDF 节点编号超出范围。")
        if index in changes:
            raise ValueError("CSDF 数据点重复记录同一节点。")
        changes[index] = _value(value)
    return x, list(changes.items())


def _plot(metadata, names, columns, bounds):
    from waveview import Dataset, Signal

    analysis = metadata.get("ANALYSIS", "")
    title = _ANALYSIS.get(analysis.upper(), analysis or "CSDF")
    axis_name = metadata.get("SWEEPVAR") or ("TIME" if "TRAN" in analysis.upper() else "HERTZ" if analysis == "AC" else "sweep")
    signals = []
    for name, entries in zip(names, columns):
        if not entries:
            continue
        entries.sort(key=lambda pair: pair[0])
        times, values = map(list, zip(*entries))
        if any(isinstance(value, complex) for value in values):
            for suffix, transform in (
                ("Re", lambda value: value.real),
                ("Im", lambda value: value.imag),
                ("幅值", abs),
                ("相位 °", lambda value: math.degrees(math.atan2(value.imag, value.real))),
            ):
                signals.append(Signal(f"{name} · {suffix}", times, list(map(transform, values))))
        else:
            signals.append(Signal(name, times, values))
    if not signals or bounds is None:
        raise ValueError("CSDF 数据中没有波形。")
    return title, Dataset(signals, *bounds, _AXIS.get(axis_name.upper(), axis_name))


def read_csdf(path):
    """Return named datasets from CSDF header/name/change records."""
    result = []
    metadata, names, columns, bounds = None, [], [], None
    for marker, content in _records(path):
        if marker == "H":
            if bounds is not None:
                result.append(_plot(metadata, names, columns, bounds))
            names, columns, bounds = [], [], None
            metadata = {key.upper(): single if single else double
                        for key, single, double in _METADATA.findall(content)}
        elif marker == "N" and metadata is not None:
            lexer = shlex.shlex(content, posix=True, punctuation_chars=";")
            lexer.whitespace_split = True
            names = [name for name in lexer if name.strip(";")]
            if not names or ("NODES" in metadata and int(metadata["NODES"]) != len(names)):
                raise ValueError("CSDF 节点名称数量与文件头不符。")
            columns = [[] for _ in names]
        elif marker == "C" and names:
            is_pspice = "pspice" in metadata.get("SOURCE", "").lower()
            x, changes = _point(content, len(names), 16 if is_pspice else 10)
            bounds = (min(bounds[0], x), max(bounds[1], x)) if bounds is not None else (x, x)
            for index, value in changes:
                columns[index].append((x, value))
        elif marker == ";" and bounds is not None:
            result.append(_plot(metadata, names, columns, bounds))
            bounds, names = None, []
    if bounds is not None:
        result.append(_plot(metadata, names, columns, bounds))
    if not result:
        raise ValueError("没有找到 CSDF 波形记录。")
    return result
