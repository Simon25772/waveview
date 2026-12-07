"""Flatten an explicitly supported linear SPICE circuit without changing its connectivity."""

from dataclasses import dataclass
import hashlib
import math
from pathlib import Path
import re
import shlex

from design_rc import _env
from hspice_measure import scalar
from workspace_io import write_text_atomically


_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_SOURCE_SHAPE = re.compile(r"(PWL|PULSE|SIN|EXP|SFFM)\s*\(([^()]*)\)", re.I)
_PINS = {"R", "C", "L", "V", "I", "E", "G", "F", "H"}


@dataclass
class Flattened:
    statements: list
    notes: list
    omissions: list
    names: dict
    origins: dict

    def deck(self):
        header = ["* Waveform Studio flattened SPICE"]
        header.extend(f"* EXCLUDED: {note}" for note in self.notes)
        header.extend(f"* CONTROL OMITTED: {source} {text}" for source, text in self.omissions)
        header.extend(f"* NODE {flat}: {'/'.join(original)}" for original, flat in self.names.items()
                      if len(original) > 1 or original[0] != flat)
        header.extend(f"* DEVICE {name}: {origin} ({source})" for name, (origin, source) in self.origins.items())
        return "\n".join((*header, *self.statements, ".end", ""))


def _number(expression, env):
    value = scalar(expression.strip("{}"), env)
    if not math.isfinite(value):
        raise ValueError("参数值必须有限。")
    return format(value, ".17g")


def _alias(parts, assigned, prefix="n"):
    raw = parts[-1] if len(parts) == 1 else prefix + "__" + "__".join(parts)
    if raw == "0" and len(parts) == 1:
        return raw
    if not _NAME.fullmatch(raw) and not (raw.isascii() and raw.isdecimal()):
        safe = re.sub(r"[^A-Za-z0-9_]", "_", raw)
        raw = safe if _NAME.fullmatch(safe) else prefix + "_" + safe
    if len(raw) > 200 or raw.casefold() in assigned:
        raw = raw[:170] + "_" + hashlib.sha256(repr(parts).encode()).hexdigest()[:20]
    if raw.casefold() in assigned:
        raise ValueError(f"无法为 {'/'.join(parts)} 分配唯一标识。")
    assigned.add(raw.casefold())
    return raw


def environments(graph):
    result = {}
    for path, scope in graph.scopes.items():
        parent = result.get(path[:-1], {})
        overrides = graph.instances[path].parameters if path else {}
        inherited = dict(parent)
        resolved = _env(overrides, parent)
        for key in overrides:
            if key in resolved:
                inherited[key] = resolved[key]
            else:
                inherited.pop(key, None)
        result[path] = _env({key: value for key, value in scope.cell.parameters.items() if key not in overrides},
                            inherited)
    return result


def _value_tail(tail, environment, kind):
    positional = shlex.split(tail, posix=True)
    options = {"m"} if kind == "R" else {"m", "ic"}
    values = []
    seen = set()
    index = 0
    while index < len(positional):
        token = positional[index]
        index += 1
        key, separator, expression = token.partition("=")
        if not separator and index < len(positional) and positional[index].startswith("="):
            expression = positional[index][1:]
            separator = "="
            index += 1
        if separator and not expression and index < len(positional):
            expression = positional[index]
            index += 1
        if not separator:
            if values:
                raise ValueError("不支持的被动元件附加参数。")
            values.append(_number(token, environment))
        elif key.lower() == kind.lower() and not values:
            values.append(_number(expression, environment))
        elif key.lower() in options and values and key.lower() not in seen:
            seen.add(key.lower())
            values.append(f"{key.upper()}={_number(expression, environment)}")
        else:
            raise ValueError(f"不支持的被动元件参数 {key}。")
    if not values:
        raise ValueError("缺少元件值。")
    return " ".join(values)


def _source_tail(tail, environment):
    pieces = []
    seen = set()
    remaining = tail.strip()
    while remaining:
        shape = _SOURCE_SHAPE.match(remaining)
        if shape:
            if "shape" in seen:
                raise ValueError("一条独立源只能有一种已支持的时域形式。")
            kind = shape[1].upper()
            values = re.split(r"[,\s]+", shape[2].strip())
            if (kind == "PWL" and (len(values) < 2 or len(values) % 2)
                    or kind != "PWL" and len(values) < 2):
                raise ValueError(f"独立源 {kind} 的采样参数数量无效。")
            normalized = [_number(value, environment) for value in values]
            if kind == "PWL" and any(float(a) > float(b) for a, b in zip(normalized[::2], normalized[2::2])):
                raise ValueError("PWL 时间坐标倒序。")
            pieces.append(f"{kind}({' '.join(normalized)})")
            seen.add("shape")
            remaining = remaining[shape.end():].strip()
            continue
        words = shlex.split(remaining)
        tag = words[0].upper()
        if tag in ("DC", "AC"):
            if tag in seen or len(words) < 2:
                raise ValueError(f"重复或不完整的独立源 {tag}。")
            command = [tag, _number(words[1], environment)]
            if (tag == "AC" and len(words) > 2 and words[2].upper() not in ("DC", "AC", "PWL", "PULSE", "SIN", "EXP", "SFFM")
                    and "(" not in words[2]):
                command.append(_number(words[2], environment))
            pieces.extend(command)
            seen.add(tag)
            consumed = len(command)
        elif not pieces:
            pieces.append(_number(words[0], environment))
            seen.add("DC")
            consumed = 1
        else:
            raise ValueError(f"不支持的独立源参数 {words[0]}。")
        # Preserve quoting in remaining polynomial expressions.
        fragments = re.findall(r"""'[^']*'|"[^"]*"|\S+""", remaining)
        remaining = " ".join(fragments[consumed:])
    if not pieces:
        raise ValueError("缺少独立源参数。")
    return " ".join(pieces)


def _statement(instance, path, scope, nodes, devices, environment):
    kind = instance.master
    if kind not in _PINS:
        raise ValueError(f"未展开 {kind} 元件模型或器件类型")
    raw = instance.statement.split(maxsplit=len(instance.nodes) + 1)
    if len(raw) != len(instance.nodes) + 2 or tuple(x.casefold() for x in raw[1:-1]) != tuple(
            x.casefold() for x in instance.nodes):
        raise ValueError("元件引脚语法未经支持")
    endings = raw[-1]
    if kind in ("R", "C", "L"):
        tail = _value_tail(endings, environment, kind)
    elif kind in ("V", "I"):
        tail = _source_tail(endings, environment)
    elif kind in ("F", "H"):
        reference, *gain = shlex.split(endings)
        controlled = devices.get((path, reference.casefold()))
        if len(gain) != 1 or controlled is None or not controlled.lower().startswith("v"):
            raise ValueError("受控源需要同作用域的独立电压源和常数增益")
        tail = f"{controlled} {_number(gain[0], environment)}"
    else:
        value = shlex.split(endings)
        if len(value) != 1:
            raise ValueError("受控源只支持常数线性增益")
        tail = _number(value[0], environment)
    connections = [nodes[scope.nets[node.casefold()][1]] for node in instance.nodes]
    name = devices[path, instance.name.casefold()]
    return " ".join((name, *connections, tail))


def flatten(graph):
    notes = list(dict.fromkeys(graph.notes))
    names = {}
    node_names = {"0"}
    for physical in graph.nets:
        names[physical] = _alias(physical, node_names)
    devices = {}
    assigned = set()
    for path, scope in graph.scopes.items():
        for item in scope.cell.devices:
            if item.pins:
                key = path, item.name.casefold()
                if key in devices:
                    notes.append(f"{item.source} 重复元件 {'/'.join((*path, item.name))}")
                elif not path:
                    devices[key] = _alias((item.name,), assigned, item.master)
        for item in scope.cell.devices:
            key = path, item.name.casefold()
            if item.pins and key not in devices:
                devices[key] = _alias((item.master, *path, item.name), assigned, item.master)
                if devices[key][0].upper() != item.master:
                    raise ValueError("扁平元件名称必须保留元件类型。")
    parameters = environments(graph)
    data = []
    emitted = set()
    origins = {}
    for path, scope in graph.scopes.items():
        for instance in scope.cell.devices:
            if not instance.pins:
                continue
            try:
                statement = _statement(instance, path, scope, names, devices, parameters[path])
                name = statement.split(maxsplit=1)[0]
                if name in emitted:
                    continue
                emitted.add(name)
                origins[name] = ("/".join((*path, instance.name)), instance.source)
                data.append(statement)
            except (ValueError, ArithmeticError) as error:
                notes.append(f"{instance.source} {'/'.join((*path, instance.name))} · {error}")
    kept = []
    for statement in data:
        fields = statement.split()
        if fields[0][0].upper() in ("F", "H") and fields[3] not in emitted:
            notes.append(f"{fields[0]} 缺少已导出的感测电压源 {fields[3]}")
            del origins[fields[0]]
        else:
            kept.append(statement)
    return Flattened(kept, list(dict.fromkeys(notes)), graph.omitted_controls, names, origins)


def write_flat_spice(path, graph, *, partial=False):
    output = Path(path).resolve()
    if any(output == Path(source) for files in graph.source_files.values() for source in files):
        raise ValueError("扁平网表输出路径与输入网表或包含文件重名。")
    result = flatten(graph)
    if not result.statements:
        raise ValueError("没有可以导出的已支持元件。")
    if result.notes and not partial:
        raise ValueError("无法无损展开网表：" + "；".join(result.notes[:5]))
    with write_text_atomically(path) as stream:
        stream.write(result.deck())
    return result


def open_flat_tools(explorer):
    from tkinter import filedialog, messagebox

    try:
        result = flatten(explorer.graph)
        if result.notes:
            messagebox.showinfo("网表诊断", "；\n".join(result.notes[:25]), parent=explorer.win)
            return
        path = filedialog.asksaveasfilename(parent=explorer.win, defaultextension=".sp",
                                            filetypes=[("SPICE 网表", "*.sp")])
        if path:
            write_flat_spice(path, explorer.graph)
            explorer.message.set(f"已导出 {len(result.statements)} 个元件；保留控制卡片原文作为注释。")
    except (OSError, ValueError) as error:
        messagebox.showerror("扁平网表导出", str(error), parent=explorer.win)


def open_lint(explorer):
    import tkinter as tk
    from tkinter import ttk

    result = flatten(explorer.graph)
    window = tk.Toplevel(explorer.win)
    window.title("扁平网表诊断")
    window.geometry("760x440")
    summary = f"{len(result.statements)} 个可导出元件 · {len(result.notes)} 条不能展开 · {len(result.omissions)} 张控制卡仅供参考"
    ttk.Label(window, text=summary, padding=8).pack(fill="x")
    body = ttk.Frame(window, padding=8)
    body.pack(fill="both", expand=True)
    report = tk.Text(body, wrap="word")
    scrollbar = ttk.Scrollbar(body, command=report.yview)
    scrollbar.pack(fill="y", side="right")
    report.configure(yscrollcommand=scrollbar.set)
    report.pack(fill="both", expand=True)
    details = [*result.notes, *(f"{source}  {card}" for source, card in result.omissions)]
    report.insert("1.0", "\n".join(details) if details else "该网表可以展开。")
    report.configure(state="disabled")
    return window
