"""Threshold-based delay and clock jitter measurements on contiguous known samples."""
import bisect
import csv
from dataclasses import dataclass
import math
from itertools import groupby
import statistics
import tkinter as tk
from tkinter import filedialog, ttk

from analysis_tools import TIME_SCALE, clipped, numeric
from workspace_io import write_text_atomically


@dataclass
class EdgeRun:
    start: float
    end: float
    edges: list


def edge_runs(signal, bounds, rising, threshold=None):
    """Bounded runs of known data and their selected edge times, in native axis units."""
    if signal.kind not in ("analog", "digital"):
        raise ValueError("请选择模拟或单比特数字信号。")
    left, right = bounds
    if threshold is None:
        if signal.kind == "digital":
            threshold = .5
        else:
            _, values = clipped(signal, bounds)
            known = [v for v in values if math.isfinite(v)]
            if not known:
                raise ValueError("所选区间没有有效采样。")
            threshold = min(known)/2 + max(known)/2
    if not math.isfinite(threshold):
        raise ValueError("阈值必须是有限数值。")

    t = signal.time
    begin = max(0, bisect.bisect_left(t, left) - 1)
    stop = min(len(t), bisect.bisect_right(t, right) + 1)
    runs = []
    start = previous_x = previous_y = None
    edges = []

    def finish(end):
        if start is not None and max(left, start) <= min(end, right):
            runs.append(EdgeRun(max(left, start), min(end, right), edges))

    for i in range(begin, stop):
        x = t[i]
        if signal.kind == "digital" and i+1 < len(t) and x == t[i+1]:
            continue
        y = numeric(signal, i)
        if not math.isfinite(y):
            if start is not None:
                finish(math.nextafter(x, -math.inf) if signal.kind == "digital" else previous_x)
                start, edges = None, []
            continue
        if start is None:
            start = x
        elif (previous_y < threshold <= y if rising else y < threshold <= previous_y):
            if signal.kind == "digital" or x == previous_x:
                edge = x
            else:
                delta = y - previous_y
                if math.isfinite(delta):
                    fraction = (threshold - previous_y) / delta
                else:
                    fraction = (threshold/2 - previous_y/2) / (y/2 - previous_y/2)
                edge = previous_x + (x-previous_x) * fraction
            if left <= edge <= right and (not edges or edge != edges[-1]):
                edges.append(edge)
        previous_x, previous_y = x, y
    if start is not None:
        finish(right if signal.kind == "digital" else previous_x)
    return runs, threshold


def propagation_delay(source, target):
    """Pair first causal target before next source, strictly within shared known data."""
    result = []
    a = b = block = 0
    while a < len(source) and b < len(target):
        src, dst = source[a], target[b]
        left, right = max(src.start, dst.start), min(src.end, dst.end)
        if left <= right:
            block += 1
            j = bisect.bisect_left(dst.edges, left)
            for i in range(bisect.bisect_left(src.edges, left), bisect.bisect_right(src.edges, right)):
                x = src.edges[i]
                j = bisect.bisect_left(dst.edges, x, j)
                if j == len(dst.edges) or dst.edges[j] > right:
                    break
                if i + 1 < len(src.edges) and dst.edges[j] >= src.edges[i+1]:
                    continue
                result.append((block, x, dst.edges[j] - x))
                j += 1
        if src.end <= dst.end:
            a += 1
        if dst.end <= src.end:
            b += 1
    return result


def jitter(runs, nominal=None):
    periods = [(b-a) for run in runs for a,b in zip(run.edges, run.edges[1:])]
    if not periods:
        raise ValueError("同一段有效数据内至少需要两个同极性边沿。")
    nominal = statistics.fmean(periods) if nominal is None else nominal
    if not math.isfinite(nominal) or nominal <= 0:
        raise ValueError("参考周期必须是正的有限数值。")
    period_error, cycle_error, tie = [], [], []
    for block, run in enumerate(runs, 1):
        if len(run.edges) < 2:
            continue
        previous_duration = None
        for i, x in enumerate(run.edges):
            tie.append((block, x, (x-run.edges[0]) - i*nominal))
            if i:
                duration = x - run.edges[i-1]
                period_error.append((block, x, duration - nominal))
                if previous_duration is not None:
                    cycle_error.append((block, x, duration - previous_duration))
                previous_duration = duration
    return {"周期误差": period_error, "相邻周期差": cycle_error, "时间间隔误差 TIE": tie}, nominal


def describe(points):
    values = [v for _, _, v in points]
    if not values:
        return (0, None, None, None, None, None)
    scale = max(map(abs, values)) or 1.
    rms = scale * math.sqrt(statistics.fmean((v/scale)**2 for v in values))
    return len(values), statistics.fmean(values), rms, max(values)-min(values), min(values), max(values)


def add_timing_tab(book, viewer, data, context):
    tab = ttk.Frame(book, padding=10)
    book.add(tab, text="时序与抖动")
    controls = ttk.Frame(tab)
    controls.pack(fill="x")
    mode = ttk.Combobox(controls, state="readonly", values=("传播延时 A → B", "时钟抖动 A"), width=18)
    mode.current(0)
    mode.grid(row=0, column=0, columnspan=2, sticky="w", pady=3)
    directions, levels = [], []
    for i, label in enumerate(("A", "B")):
        ttk.Label(controls, text=f"信号 {label}").grid(row=i+1, column=0, sticky="w")
        direction = ttk.Combobox(controls, state="readonly", values=("上升沿", "下降沿"), width=8)
        direction.current(0)
        direction.grid(row=i+1, column=1, sticky="w")
        ttk.Label(controls, text="阈值（留空自动）").grid(row=i+1, column=2, padx=6)
        level = ttk.Entry(controls, width=12)
        level.grid(row=i+1, column=3)
        directions.append(direction)
        levels.append(level)
    ttk.Label(controls, text=f"参考周期 ({data.unit})").grid(row=3, column=0, columnspan=2, sticky="w", pady=5)
    period = ttk.Entry(controls, width=13)
    period.grid(row=3, column=2)
    ttk.Label(controls, text="留空取平均周期").grid(row=3, column=3)
    tip = tk.StringVar(tab)
    info = tk.StringVar(tab)
    ttk.Label(tab, textvariable=tip, wraplength=540).pack(anchor="w", pady=(4, 6))
    table = ttk.Treeview(tab, columns=("name","count","avg","rms","pp","min","max"),
                         show="headings", height=3, selectmode="browse")
    for col, title, width in zip(table["columns"], ("测量项","样本数","均值","RMS","峰峰值","最小","最大"),
                                 (125,55,75,75,75,75,75)):
        table.heading(col, text=title)
        table.column(col, width=width, minwidth=42, anchor="w")
    table.pack(fill="x")
    ttk.Label(tab, textvariable=info, wraplength=550).pack(anchor="w", pady=6)

    def mode_changed(event=None):
        is_delay = mode.current() == 0
        directions[1].configure(state="readonly" if is_delay else "disabled")
        levels[1].configure(state="normal" if is_delay else "disabled")
        period.configure(state="disabled" if is_delay else "normal")
        tip.set("每个 A 边沿与下一个 A 边沿之前的首个 B 边沿配对。" if is_delay else
                "以每段连续有效数据的首个 A 边沿对齐理想时钟，分别计算周期误差、相邻周期差和 TIE。")
        table.delete(*table.get_children())
        info.set("")
    mode.bind("<<ComboboxSelected>>", mode_changed)
    mode_changed()

    def number(entry):
        raw = entry.get().strip()
        try:
            return float(raw) if raw else None
        except ValueError as exc:
            raise ValueError("阈值和参考周期须填写数值或留空。") from exc

    def calculate():
        selected = table.selection()
        table.delete(*table.get_children())
        try:
            if data.unit not in TIME_SCALE and data.unit != "ticks":
                raise ValueError("时序分析需要时域数据。")
            (a, b), bounds = context()
            a_runs, threshold_a = edge_runs(a, bounds, directions[0].current() == 0, number(levels[0]))
            note = f"A {a.name}（{directions[0].get()}，阈值 {threshold_a:.7g}）"
            if mode.current() == 0:
                b_runs, threshold_b = edge_runs(b, bounds, directions[1].current() == 0, number(levels[1]))
                points = propagation_delay(a_runs, b_runs)
                count = sum(len(run.edges) for run in a_runs)
                rows = {"传播延时": points}
                note += f" → B {b.name}（{directions[1].get()}，阈值 {threshold_b:.7g}）"
                note += f"；{len(points)} 个配对，{count-len(points)} 个 A 边沿未配对"
            else:
                rows, nominal = jitter(a_runs, number(period))
                note += f"；参考周期 {nominal:.9g} {data.unit}"
            info.set(f"{note}。横轴及结果单位为 {data.unit}。")
            for name, values in rows.items():
                table.insert("", "end", iid=name, values=(name, *(
                    "—" if v is None else f"{v:.7g}" for v in describe(values))))
            table.selection_set(selected[0] if selected and selected[0] in rows else next(iter(rows)))
            return rows, note
        except (ValueError, ArithmeticError) as exc:
            info.set(str(exc))
            return {}, ""

    def export():
        rows, note = calculate()
        if not any(rows.values()):
            return
        path = filedialog.asksaveasfilename(parent=tab, defaultextension=".csv",
                    filetypes=[("CSV", "*.csv")])
        if path:
            try:
                with write_text_atomically(path, encoding="utf-8-sig") as stream:
                    writer = csv.writer(stream)
                    writer.writerow(["测量项", "连续段", "边沿位置", "测量值", "单位", "设置"])
                    for label, values in rows.items():
                        writer.writerows((label, segment, time, value, data.unit, note)
                                         for segment, time, value in values)
            except OSError as exc:
                info.set(str(exc))

    def trend():
        from waveview import Dataset, Signal
        rows, note = calculate()
        if not rows:
            return
        label = table.selection()[0]
        values = rows[label]
        if not values:
            info.set("该测量项没有可显示的边沿。")
            return
        signals = []
        for block, items in groupby(values, key=lambda v: v[0]):
            pairs = list(items)
            signals.append(Signal(f"{label} ({data.unit}) · 段 {block}",
                                  [t for _,t,_ in pairs], [v for _,_,v in pairs]))
        viewer.load(Dataset(signals, values[0][1], values[-1][1], data.unit), f"{label} · {note}")

    def distribution():
        from special_plots import histogram
        from waveview import Dataset, Signal
        rows, note = calculate()
        if not rows:
            return
        label = table.selection()[0]
        values = [v for _, _, v in rows[label]]
        if not values:
            info.set("该测量项没有可显示的样本。")
            return
        signal = Signal(label, range(len(values)), values)
        bins = min(100, math.ceil(math.sqrt(len(values))))
        bars = histogram(signal, 0, len(values)-1, bins)
        x, count = [], []
        for low, high, hits in bars:
            x.extend((low, high))
            count.extend((hits, hits))
        viewer.load(Dataset([Signal("样本数", x, count)], x[0], x[-1], data.unit),
                    f"{label} 分布 ({data.unit}) · {note}")

    actions = ttk.Frame(tab)
    actions.pack(anchor="w", pady=4)
    for title, command in (("计算", calculate), ("打开选中趋势", trend), ("打开选中直方图", distribution), ("导出逐边沿 CSV…", export)):
        ttk.Button(actions, text=title, command=command).pack(side="left", padx=(0, 6))
