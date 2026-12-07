"""Read standard Liberty NLDM timing tables for inspection as one-dimensional traces."""
from collections import defaultdict
from dataclasses import dataclass, field
import math
from pathlib import Path
import re

_LEXER = re.compile(r'(/\*.*?\*/|//[^\n]*|"(?:[^"\\]|\\.)*"|[{}():;,]|[^\s{}():;,"/]+|/)', re.S)
_TIMING_TABLES = {"cell_rise", "cell_fall", "rise_transition", "fall_transition",
                  "rise_constraint", "fall_constraint"}
_FACTORS = {"s": 1., "ms": 1e-3, "us": 1e-6, "ns": 1e-9, "ps": 1e-12, "fs": 1e-15,
            "f": 1., "mf": 1e-3, "uf": 1e-6, "nf": 1e-9, "pf": 1e-12, "ff": 1e-15,
            "v": 1., "mv": 1e-3}


@dataclass
class Block:
    name: str
    args: tuple
    properties: dict = field(default_factory=dict)
    calls: dict = field(default_factory=dict)
    blocks: list = field(default_factory=list)


class Liberty:
    def __init__(self, text):
        text = text.replace("\\\n", "").replace("\\\r\n", "")
        self.words = (match[0] for match in _LEXER.finditer(text) if not match[0].startswith(("/*", "//")))
        self.next = next(self.words, "")

    def pop(self):
        token = self.next
        if not token:
            raise ValueError("Liberty 库文件意外结束。")
        self.next = next(self.words, "")
        return token

    def until(self, closing):
        values = []
        while self.next != closing:
            word = self.pop()
            if word != ",":
                values.append(word[1:-1] if word.startswith('"') else word)
        self.pop()
        return tuple(values)

    def parse(self, block, depth=0):
        if depth > 64:
            raise ValueError("Liberty 库文件嵌套超过 64 层。")
        while self.next and self.next != "}":
            name = self.pop()
            operator = self.pop()
            if operator == ":":
                block.properties[name] = " ".join(self.until(";"))
            elif operator == "(":
                args = self.until(")")
                delimiter = self.pop()
                if delimiter == "{":
                    child = Block(name, args)
                    self.parse(child, depth + 1)
                    block.blocks.append(child)
                elif delimiter == ";":
                    block.calls[name] = args
                else:
                    raise ValueError(f"Liberty 的 {name} 参数缺少分号或左大括号。")
            elif operator != ";":
                raise ValueError(f"Liberty 的 {name} 后出现无效结构 {operator}。")
        if depth and self.pop() != "}":
            raise ValueError("Liberty 的群组缺少右大括号。")
        if not depth and self.next:
            raise ValueError("Liberty 库文件存在多余的右大括号。")


def is_liberty(path):
    with open(path, "rb") as stream:
        prefix = stream.read(128 * 1024).decode("utf-8-sig", errors="replace")
    for match in _LEXER.finditer(prefix):
        token = match[0]
        if not token.startswith(("/*", "//")):
            return token == "library"
    return False


def _values(words):
    return [float(field.strip().replace("D", "e").replace("d", "e"))
            for word in words for field in word.split(",") if field.strip()]


def _factor(text):
    match = re.fullmatch(r"(\d+(?:\.\d*)?)\s*([A-Za-z]+)", text.strip())
    if not match or match[2].casefold() not in _FACTORS:
        raise ValueError(f"Liberty 未知单位：{text}")
    return float(match[1]) * _FACTORS[match[2].casefold()]


def _axis(variable, time, cap, voltage):
    if "transition" in variable or "time" in variable:
        return "s", time
    if "capacitance" in variable:
        return "F", cap
    if "voltage" in variable:
        return "V", voltage
    return variable, 1.


def _pin_tables(cell, location=()):
    for block in cell.blocks:
        if block.name in ("pin", "bus", "bundle"):
            yield from _pin_tables(block, (*location, *block.args))
        elif block.name == "timing" and location:
            for table in block.blocks:
                if table.name in _TIMING_TABLES:
                    yield "/".join(location), block.properties, table


def read_liberty(path):
    from waveview import Dataset, Signal

    root = Block("", ())
    Liberty(Path(path).read_text(encoding="utf-8-sig", errors="strict")).parse(root)
    plots = []
    for library in root.blocks:
        if library.name != "library":
            continue
        time = _factor(library.properties.get("time_unit", "1ns"))
        cap = _factor("".join(library.calls.get("capacitive_load_unit", ("1", "pf"))))
        voltage = _factor(library.properties.get("voltage_unit", "1V"))
        templates = {block.args[0]: block for block in library.blocks
                     if block.name == "lu_table_template" and block.args}
        for cell in library.blocks:
            if cell.name != "cell" or not cell.args:
                continue
            displays = defaultdict(list)
            for pin, timing, table in _pin_tables(cell):
                template_name = table.args[0] if table.args else "scalar"
                template = templates.get(template_name)
                if template_name != "scalar" and template is None:
                    continue
                values = _values(table.calls.get("values", ()))
                if not values:
                    continue
                related = timing.get("related_pin", "")
                trigger = timing.get("timing_type", "")
                condition = timing.get("when", "")
                name = f"{related} → {pin} · {table.name}" if related else f"{pin} · {table.name}"
                name += "".join(f" · {context}" for context in (trigger, condition) if context)
                axes = []
                for index in (1, 2, 3):
                    key = f"index_{index}"
                    coordinates = table.calls.get(key, template.calls.get(key, ()) if template else ())
                    if not coordinates:
                        break
                    var = template.properties.get(f"variable_{index}", key) if template else key
                    unit, factor = _axis(var, time, cap, voltage)
                    values_x = [value * factor for value in _values(coordinates)]
                    if not values_x or not all(math.isfinite(value) for value in values_x) or any(a >= b for a, b in zip(values_x, values_x[1:])):
                        raise ValueError(f"Liberty 坐标不严格递增：{name}")
                    axes.append((var, unit, values_x))
                if len(axes) > 2:
                    continue
                fast = axes[-1][2] if axes else [0.]
                unit = axes[-1][1] if axes else "sample"
                groups = axes[0][2] if len(axes) == 2 else [None]
                if len(groups) * len(fast) != len(values):
                    raise ValueError(f"Liberty 矩阵尺寸与坐标不符：{name}")
                for run, setting in enumerate(groups):
                    suffix = f" · {axes[0][0]}={setting:g} {axes[0][1]}" if setting is not None else ""
                    row = values[run * len(fast):(run + 1) * len(fast)]
                    signal = Signal(name + suffix, fast, [value * time for value in row])
                    signal.unit = "s"
                    displays[unit].append(signal)
            for unit, group in displays.items():
                title = f"{cell.args[0]} · {unit}"
                data = Dataset(group, min(signal.time[0] for signal in group), max(signal.time[-1] for signal in group), unit)
                data.result_properties = {"library": library.args[0] if library.args else ""}
                plots.append((title, data))
    if not plots:
        raise ValueError("Liberty 文件没有可读取的一维或二维 NLDM 时序查找表。")
    return plots
