"""Import HSIMplus CircuitCheck SOA time-window reports."""
from dataclasses import dataclass
import csv
import re

from analysis_tools import TIME_SCALE
from workspace_io import write_text_atomically


@dataclass(frozen=True)
class Violation:
    rule: str
    instance: str
    model: str
    circuit: str
    constraint: str
    window: int
    start: float
    stop: float
    low: float | None
    high: float | None


_NUMBER = r"[+\-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+\-]?\d+)?"
_RULE = re.compile(r"^\*{3,}-+\s+(\S.*?)\s+-+\*{3}\s*$")
_DEVICE = re.compile(r"^Element\s*:\s*\((.+?)\)\s*of model\s*:\s*'([^']*)'\s*in sub\s*:\s*'([^']*)'", re.I)
_CONSTRAINT = re.compile(r"^violates constraint\s*:\s*'(.+)'", re.I)
_WINDOW = re.compile(rf"^\s*Time Window\s*#(\d+)\s*:\s*\(({_NUMBER}),\s*({_NUMBER})\)"
                     rf"\s*-->\s*time span\s*=\s*{_NUMBER}\s*([a-zµ]+)\s*$", re.I)
_PEAKS = re.compile(rf"^\s*Peak constraint values\s*:\s*low\s*@\(({_NUMBER})\),\s*high\s*@\(({_NUMBER})\)", re.I)


def parse_soa(lines):
    """Yield one structured violation per window in an actual SOA report."""
    rule = ""
    instance = model = circuit = constraint = ""
    pending = None
    for line in lines:
        if match := _PEAKS.match(line):
            if pending is not None:
                yield Violation(*pending, float(match[1]), float(match[2]))
                pending = None
            continue
        heading, device, window = (_RULE.match(line), _DEVICE.match(line), _WINDOW.match(line))
        if line.strip() == "}" or device or window or heading:
            if pending is not None:
                yield Violation(*pending, None, None)
                pending = None
            if heading:
                rule = heading[1]
            elif device:
                instance, model, circuit = device.groups()
                constraint = ""
            elif window:
                if not instance:
                    continue
                unit = window[4].casefold().replace("µ", "u")
                if unit not in TIME_SCALE:
                    raise ValueError(f"CircuitCheck 时窗单位无法识别：{window[4]}")
                start, stop = (float(window[index]) * TIME_SCALE[unit] for index in (2, 3))
                pending = (rule, instance, model, circuit, constraint, int(window[1]), start, stop)
        elif match := _CONSTRAINT.match(line):
            constraint = match[1]
    if pending is not None:
        yield Violation(*pending, None, None)


def read_soa(path):
    with open(path, encoding="utf-8-sig", errors="replace") as stream:
        return tuple(parse_soa(stream))


def export_soa(path, rows):
    with write_text_atomically(path) as stream:
        writer = csv.writer(stream)
        writer.writerow(("rule", "instance", "model", "subckt", "constraint", "window", "start_s", "stop_s", "low", "high"))
        writer.writerows((row.rule, row.instance, row.model, row.circuit, row.constraint, row.window,
                          row.start, row.stop, row.low, row.high) for row in rows)


def open_circuit_check(viewer):
    from tkinter import filedialog, messagebox

    path = filedialog.askopenfilename(parent=viewer.root, filetypes=[
        ("HSIMplus CircuitCheck SOA", ("*.ccksoa", "*.ccksoa.*")), ("所有文件", "*")])
    if not path:
        return
    try:
        rows = read_soa(path)
        if not rows:
            raise ValueError("文件中没有受支持的 HSIMplus SOA 时窗记录。")
    except (OSError, ValueError) as error:
        messagebox.showerror("CircuitCheck", str(error), parent=viewer.root)
        return
    return show_violations(viewer, rows)


def show_violations(viewer, rows):
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk

    window = tk.Toplevel(viewer.root)
    window.title("CircuitCheck SOA 违规")
    window.geometry("990x580")
    controls = ttk.Frame(window, padding=8)
    controls.pack(fill="x")
    rule = ttk.Combobox(controls, state="readonly", values=("全部规则", *sorted({row.rule for row in rows})))
    rule.current(0)
    rule.pack(side="left")
    detail = tk.StringVar(window)
    ttk.Label(window, textvariable=detail, padding=8, wraplength=880).pack(side="bottom", fill="x")
    body = ttk.Frame(window, padding=(8, 0, 8, 8))
    body.pack(fill="both", expand=True)
    columns = ("rule", "device", "model", "index", "from", "to", "min", "max")
    table = ttk.Treeview(body, columns=columns, show="headings")
    for key, title, width in zip(columns, ("规则", "器件", "模型", "窗", "起点 (s)", "终点 (s)", "最低值", "最高值"),
                                 (130, 235, 100, 65, 115, 115, 95, 95)):
        table.heading(key, text=title)
        table.column(key, width=width)
    scrollbar = ttk.Scrollbar(body, command=table.yview)
    table.configure(yscrollcommand=scrollbar.set)
    scrollbar.pack(side="right", fill="y")
    table.pack(fill="both", expand=True)

    def refresh(event=None):
        table.delete(*table.get_children())
        for index, row in enumerate(rows):
            if rule.get() != "全部规则" and rule.get() != row.rule:
                continue
            table.insert("", "end", iid=str(index), values=(row.rule, row.instance, row.model, row.window,
                         f"{row.start:.9g}", f"{row.stop:.9g}", row.low if row.low is not None else "",
                         row.high if row.high is not None else ""))

    def select(jump=False):
        if not table.selection():
            return
        row = rows[int(table.selection()[0])]
        detail.set(f"{row.instance} · {row.constraint}")
        if jump:
            scale = TIME_SCALE.get(viewer.data.unit)
            if scale is None:
                messagebox.showinfo("CircuitCheck", "须先打开相同仿真的时域波形。", parent=window)
                return
            left, right = row.start / scale, row.stop / scale
            if left < viewer.data.start or right > viewer.data.end:
                messagebox.showinfo("CircuitCheck", "该违规时窗超出当前波形的取值范围。", parent=window)
                return
            viewer.cursors[:] = [left, right]
            viewer.draw()

    def save():
        target = filedialog.asksaveasfilename(parent=window, defaultextension=".csv", filetypes=[("CSV", "*.csv")])
        if target:
            try:
                export_soa(target, (rows[int(index)] for index in table.get_children()))
            except OSError as error:
                messagebox.showerror("CircuitCheck", str(error), parent=window)

    ttk.Button(controls, text="将游标移动到违规时窗", command=lambda:select(True)).pack(side="left", padx=4)
    ttk.Button(controls, text="导出显示项…", command=save).pack(side="left")
    table.bind("<<TreeviewSelect>>", lambda event: select())
    table.bind("<Double-Button-1>", lambda event: select(True))
    rule.bind("<<ComboboxSelected>>", refresh)
    refresh()
    return window
