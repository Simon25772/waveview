"""Read timing and diagnostic reports from CustomSim and NanoSim."""
from __future__ import annotations

from dataclasses import dataclass
import math
from pathlib import Path
import re
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from text_wave_import import engineering_number


_SUFFIX = re.compile(r"\.err(?:[zt])?\d*", re.I)
_VIOLATION = re.compile(r"Violation\s*#\s*(\d+)\s*:\s*([^:]+):\s*(.*)", re.I)
_ASSIGNMENT = re.compile(r"([\w-]+)\s*=\s*([^\s,]+)")
_CODES = {
    1: "比较偏差", 2: "时序", 3: "总线争用", 4: "高阻状态", 5: "不确定状态",
    6: "时序容差", 7: "延迟表征", 8: "功耗诊断", 9: "多次翻转", 10: "多脉冲", 11: "电压越界",
}


@dataclass(frozen=True)
class Diagnostic:
    number: int
    category: str
    signal: str
    reference: str
    time: float | None
    reference_time: float | None
    detail: str
    time_unit: str


def is_error_report(path):
    return bool(_SUFFIX.fullmatch(Path(path).suffix))


def _time(text):
    if not text:
        return None
    try:
        value = engineering_number(text)
        return value if math.isfinite(value) else None
    except ValueError:
        return None


def _timing_record(number, category, lines):
    detail = " ".join(lines)
    fields = {key.casefold(): value for key, value in _ASSIGNMENT.findall(detail)}
    signal = fields.get("sig") or fields.get("node") or ""
    reference = fields.get("ref", "")
    event = next((fields[key] for key in ("tsig", "tstart", "time", "tref") if key in fields), None)
    return Diagnostic(number, category.strip(), signal, reference, _time(event), _time(fields.get("tref")),
                      detail, "s")


def read_error_report(path):
    """Return readable report records, preserving the simulator's original fields."""
    records = []
    active = None
    with open(path, encoding="utf-8-sig", errors="replace") as stream:
        for raw in stream:
            line = raw.strip()
            if not line or line.startswith(("*", "#", "-", ";")) and not re.match(r"-\d", line):
                if active:
                    records.append(_timing_record(*active))
                    active = None
                continue
            violation = _VIOLATION.fullmatch(line)
            if violation:
                if active:
                    records.append(_timing_record(*active))
                active = int(violation[1]), violation[2], [violation[3]]
                continue
            if active and _ASSIGNMENT.search(line):
                active[2].append(line)
                continue
            if active:
                records.append(_timing_record(*active))
                active = None

            words = line.split()
            if len(words) >= 4 and words[1].isdigit() and words[2].isdigit():
                time = _time(words[0])
                if time is not None:
                    code = int(words[1])
                    category = f"{_CODES.get(code, '诊断')} ({code}/{words[2]})"
                    records.append(Diagnostic(len(records) + 1, category, words[3], "", time, None, line, "原始单位"))
                    continue
            if re.match(r"(?i)(?:warning|error|violation|fatal)\b", line):
                records.append(Diagnostic(len(records) + 1, line.split()[0].rstrip(":"), "", "",
                                          None, None, line, ""))
    if active:
        records.append(_timing_record(*active))
    if not records:
        raise ValueError("报告中没有可识别的 CustomSim 或 NanoSim 诊断记录。")
    return records


def open_error_report(viewer, path=None, *, diagnostics=None):
    """Display a searchable diagnostic table; double-click a timing row to place cursor A."""
    from waveview import TIME_SCALE

    if path is None:
        path = filedialog.askopenfilename(parent=viewer.root, filetypes=[
            ("仿真诊断报告", ("*.err", "*.errz", "*.errt", "*.err*")), ("所有文件", "*")])
    if not path:
        return
    if diagnostics is None:
        try:
            diagnostics = read_error_report(path)
        except (OSError, ValueError) as error:
            messagebox.showerror("诊断报告", str(error), parent=viewer.root)
            return
    dialog = tk.Toplevel(viewer.root)
    dialog.title(f"仿真诊断 · {Path(path).name}")
    dialog.geometry("950x500")
    search = tk.StringVar(master=dialog)
    controls = ttk.Frame(dialog, padding=8)
    controls.pack(fill="x")
    ttk.Label(controls, text="筛选").pack(side="left")
    ttk.Entry(controls, textvariable=search).pack(side="left", fill="x", expand=True, padx=8)
    body = ttk.Frame(dialog, padding=(8, 0, 8, 8))
    body.pack(fill="both", expand=True)
    columns = ("id", "category", "signal", "reference", "time", "detail")
    table = ttk.Treeview(body, columns=columns, show="headings")
    for column, label, width in zip(columns, ("编号", "类型", "信号", "参考", "时间", "诊断详情"),
                                    (50, 110, 120, 100, 125, 360)):
        table.heading(column, text=label)
        table.column(column, width=width, stretch=column == "detail")
    vertical = ttk.Scrollbar(body, orient="vertical", command=table.yview)
    table.configure(yscrollcommand=vertical.set)
    vertical.pack(side="right", fill="y")
    table.pack(side="left", fill="both", expand=True)
    status = ttk.Label(dialog, padding=(8, 3))
    status.pack(fill="x")

    def refresh(*_):
        table.delete(*table.get_children())
        keyword = search.get().strip().casefold()
        visible = 0
        for index, item in enumerate(diagnostics):
            when = f"{item.time:.8g} {item.time_unit}" if item.time is not None else ""
            values = (item.number, item.category, item.signal, item.reference, when, item.detail)
            if keyword not in " ".join(map(str, values)).casefold():
                continue
            table.insert("", "end", iid=str(index), values=values)
            visible += 1
        status.configure(text=f"{visible} / {len(diagnostics)} 条诊断")

    def jump(event=None):
        selected = table.selection()
        if not selected:
            return
        item = diagnostics[int(selected[0])]
        factor = TIME_SCALE.get(viewer.data.unit)
        if item.time is None or item.time_unit != "s" or factor is None:
            return
        coordinate = item.time / factor
        if not viewer.data.start <= coordinate <= viewer.data.end:
            status.configure(text="诊断时间超出当前波形范围。")
            return
        viewer.cursors[0] = coordinate
        if not viewer.left <= coordinate <= viewer.right:
            span = viewer.right - viewer.left
            viewer.left, viewer.right = coordinate - span / 2, coordinate + span / 2
        viewer.draw()

    table.bind("<Double-1>", jump)
    search.trace_add("write", refresh)
    refresh()
    return dialog
