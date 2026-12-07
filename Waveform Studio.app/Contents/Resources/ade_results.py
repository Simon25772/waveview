"""Corner result tables for imported ADE and SPICE analyses."""
import csv
import math
import statistics
import tkinter as tk
from dataclasses import dataclass
from tkinter import filedialog, messagebox, ttk

from analysis_tools import numeric, sample
from text_wave_import import engineering_number


OPERATIONS = ("末点", "指定横坐标", "最大值", "最小值", "样本平均值")


@dataclass(frozen=True)
class Result:
    corner: str
    value: float | None
    delta: float | None
    percent: float | None
    status: str


def sources(dataset):
    family = getattr(dataset, "sweep_family", [dataset])
    if len(family) > 1 or dataset.sweep_parameters:
        return [(part, None, ", ".join(f"{name}={value}" for name, value in
                 part.sweep_parameters.items()) or str(index))
                for index, part in enumerate(family, 1)]
    if dataset.unit in {"alter", "index", "run"} and dataset.signals:
        return [(dataset, index, f"{dataset.unit}={x:g}") for index, x in
                enumerate(dataset.signals[0].time)]
    return [(dataset, None, "当前分析")]


def results(corners, name, operation=OPERATIONS[0], *, coordinate=None,
            lower=None, upper=None, baseline=0):
    if operation not in OPERATIONS:
        raise ValueError("请选择测量方式。")
    if operation == OPERATIONS[1] and coordinate is None:
        raise ValueError("请输入横坐标。")
    if any(x is not None and not math.isfinite(x) for x in (coordinate, lower, upper)):
        raise ValueError("横坐标和限值必须为有限数值。")
    if lower is not None and upper is not None and lower > upper:
        raise ValueError("下限必须小于或等于上限。")

    selected = {}
    for dataset, _, _ in corners:
        key = id(dataset)
        if key not in selected:
            matches = [trace for trace in dataset.signals if trace.name == name and trace.kind in
                       {"analog", "digital"}]
            selected[key] = matches[0] if len(matches) == 1 else None

    def evaluate(dataset, index):
        signal = selected[id(dataset)]
        if signal is None or len(signal.time) == 0:
            return None
        if index is not None:
            if index >= len(signal.time):
                return None
            val = numeric(signal, index)
        elif operation == OPERATIONS[0]:
            val = numeric(signal, len(signal.time) - 1)
        elif operation == OPERATIONS[1]:
            if not signal.time[0] <= coordinate <= dataset.end:
                return None
            val = sample(signal, coordinate)
        else:
            values = (numeric(signal, i) for i in range(len(signal.time)))
            reducer = {OPERATIONS[2]: max, OPERATIONS[3]: min,
                       OPERATIONS[4]: statistics.fmean}[operation]
            try:
                val = reducer(val for val in values if math.isfinite(val))
            except (ValueError, statistics.StatisticsError):
                return None
        return val if math.isfinite(val) else None

    values = [evaluate(dataset, index) for dataset, index, _ in corners]
    origin = values[baseline] if 0 <= baseline < len(values) else None
    rows = []
    for (_, _, label), val in zip(corners, values):
        if val is None:
            rows.append(Result(label, None, None, None, "无数据"))
            continue
        delta = val - origin if origin is not None else None
        percent = delta / abs(origin) * 100 if origin else None
        if (lower is not None and val < lower) or (upper is not None and val > upper):
            state = "超限"
        else:
            state = "通过" if lower is not None or upper is not None else "未设置限值"
        rows.append(Result(label, val, delta, percent, state))
    return rows


def open_results(viewer):
    corners = sources(viewer.data)
    parts = {id(part): part for part, _, _ in corners}
    names = sorted({signal.name for part in parts.values() for signal in part.signals
                    if signal.kind in {"analog", "digital"}}, key=str.casefold)
    if not names:
        messagebox.showinfo("ADE 结果汇总", "请打开包含模拟量或单比特信号的仿真结果。", parent=viewer.root)
        return
    top = tk.Toplevel(viewer.root)
    top.title("ADE 结果汇总与寿命角点")
    top.geometry("820x420")
    top.columnconfigure(0, weight=1)
    top.rowconfigure(2, weight=1)
    options = ttk.Frame(top, padding=8)
    options.grid(row=0, column=0, sticky="ew")
    choices = [ttk.Combobox(options, values=values, state="readonly", width=width)
               for values, width in ((names, 26), (OPERATIONS, 15),
                                     ([label for _, _, label in corners], 24))]
    selected, operation, reference = choices
    for column, (label, widget) in enumerate(zip(("信号", "测量", "基准角点"), choices)):
        ttk.Label(options, text=label).grid(row=0, column=column, sticky="w", padx=3)
        widget.grid(row=1, column=column, sticky="ew", padx=3)
        widget.current(0)
    for index in viewer.selected_indices():
        name = viewer.data.signals[index].name
        if name in names:
            selected.set(name)
            break
    fields = []
    for column, label in enumerate((f"横坐标 ({viewer.data.unit})", "下限", "上限")):
        ttk.Label(options, text=label).grid(row=2, column=column, sticky="w", padx=3, pady=(8, 0))
        field = ttk.Entry(options)
        field.grid(row=3, column=column, sticky="ew", padx=3)
        fields.append(field)
    columns = ("角点", "数值", "相对基准差值", "相对基准变化 (%)", "检查")
    body = ttk.Frame(top)
    body.grid(row=2, column=0, sticky="nsew", padx=8, pady=8)
    tree = ttk.Treeview(body, columns=columns, show="headings")
    tree.pack(side="left", fill="both", expand=True)
    scroll = ttk.Scrollbar(body, orient="vertical", command=tree.yview)
    scroll.pack(side="right", fill="y")
    tree.configure(yscrollcommand=scroll.set)
    for column, width in zip(columns, (195, 125, 125, 135, 95)):
        tree.heading(column, text=column)
        tree.column(column, width=width)
    summary = tk.StringVar(top)
    ttk.Label(top, textvariable=summary).grid(row=1, column=0, sticky="w", padx=10)

    def refresh():
        coordinate, lower, upper = [engineering_number(field.get()) if field.get().strip()
                                    else None for field in fields]
        rows = results(corners, selected.get(), operation.get(), coordinate=coordinate,
                       lower=lower, upper=upper, baseline=reference.current())
        tree.delete(*tree.get_children())
        for row in rows:
            values = [f"{value:.10g}" if value is not None else "" for value in
                      (row.value, row.delta, row.percent)]
            tree.insert("", "end", values=(row.corner, *values, row.status))
        failed = sum(row.status == "超限" for row in rows)
        missing = sum(row.value is None for row in rows)
        summary.set(f"{len(rows)} 个角点 · {failed} 超限 · {missing} 无数据")
        return rows

    def update(_event=None):
        try:
            refresh()
        except ValueError as exc:
            summary.set(str(exc))
            tree.delete(*tree.get_children())

    def export():
        try:
            rows = refresh()
            path = filedialog.asksaveasfilename(parent=top, defaultextension=".csv",
                                                 filetypes=[("CSV", "*.csv")])
            if path:
                with open(path, "w", encoding="utf-8-sig", newline="") as stream:
                    writer = csv.writer(stream)
                    writer.writerow(("信号", "测量", "横坐标", "下限", "上限", "基准角点", *columns))
                    for row in rows:
                        writer.writerow((selected.get(), operation.get(), *(field.get() for field in fields),
                                         reference.get(), row.corner, row.value, row.delta,
                                         row.percent, row.status))
        except (ValueError, OSError) as exc:
            messagebox.showerror("导出结果失败", str(exc), parent=top)

    for box in choices:
        box.bind("<<ComboboxSelected>>", update)
    for field in fields:
        field.bind("<Return>", update)
    ttk.Button(options, text="计算", command=update).grid(row=3, column=3, padx=3)
    ttk.Button(options, text="导出 CSV…", command=export).grid(row=3, column=4, padx=3)
    if all(index is not None for _, index, _ in corners):
        operation.configure(state="disabled")
        fields[0].configure(state="disabled")
    update()
    return top
