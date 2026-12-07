"""Interactive measurements, expression calculator and single-sided amplitude spectra."""

import ast
import bisect
import cmath
import csv
import math
import operator
import tkinter as tk
from tkinter import filedialog, messagebox, ttk


TIME_SCALE = {"s": 1., "ms": 1e-3, "us": 1e-6, "µs": 1e-6, "μs": 1e-6,
              "ns": 1e-9, "ps": 1e-12, "fs": 1e-15}


def numeric(signal, index):
    value = signal.values[index]
    if signal.kind == "analog":
        return value if math.isfinite(value) else math.nan
    if signal.kind == "digital":
        return {"0": 0., "1": 1.}.get(value, math.nan)
    raise ValueError("请选择模拟量或单比特信号。")


def sample(signal, x, left_limit=False):
    if left_limit:
        i = bisect.bisect_left(signal.time, x)
        if i < len(signal.time) and signal.time[i] == x:
            return numeric(signal, i)
    i = bisect.bisect_right(signal.time, x) - 1
    if i < 0:
        return math.nan
    y = numeric(signal, i)
    if signal.time[i] == x or signal.kind == "digital":
        return y
    if i + 1 >= len(signal.time):
        return math.nan
    weight = (x - signal.time[i]) / (signal.time[i + 1] - signal.time[i])
    return (1 - weight) * y + weight * numeric(signal, i + 1)


def clipped(signal, bounds):
    """Include both sides of vertical segments within the selected bounds."""
    if not signal.time:
        raise ValueError("信号没有采样点。")
    left, right = max(bounds[0], signal.time[0]), bounds[1]
    if signal.kind == "analog":
        right = min(right, signal.time[-1])
    if left > right:
        raise ValueError("所选区间与信号没有交集。")
    times, values = [left], [sample(signal, left)]
    begin = bisect.bisect_right(signal.time, left)
    end = bisect.bisect_right(signal.time, right)
    times.extend(signal.time[begin:end])
    values.extend(numeric(signal, i) for i in range(begin, end))
    if right > times[-1]:
        times.append(right)
        values.append(sample(signal, right))
    return times, values


def measure(signal, bounds, unit, threshold=None):
    times, values = clipped(signal, bounds)
    finite = [y for y in values if math.isfinite(y)]
    if not finite:
        raise ValueError("区间内没有已知数值。")
    lo, hi = min(finite), max(finite)
    level = threshold if threshold is not None else (
        .5 if signal.kind == "digital" else lo / 2 + hi / 2)
    if not math.isfinite(level):
        raise ValueError("阈值必须是有限数值。")
    low, high = .9 * lo + .1 * hi, .1 * lo + .9 * hi
    scale = max(abs(lo), abs(hi)) or 1.
    duration = area = square = high_time = 0.
    rises, falls, periods, rise_widths, fall_widths = [], [], [], [], []
    last_rise = rise_start = fall_start = None
    step = signal.kind == "digital"

    for i in range(1, len(times)):
        x, end = times[i - 1:i + 1]
        a, b = values[i - 1:i + 1]
        dt = end - x
        if not math.isfinite(a) or (not step and not math.isfinite(b)):
            last_rise = rise_start = fall_start = None
            continue
        duration += dt
        # Analog segments are linear, digital segments retain their left value.
        area += dt * (a if step else a / 2 + b / 2)
        ua, ub = a / scale, b / scale
        square += dt * (ua * ua if step else (ua*ua + ua*ub + ub*ub) / 3)
        if step or (a >= level) == (b >= level):
            high_time += dt if a >= level else 0.
        else:
            ratio = (level - a) / (b - a)
            high_time += dt * (ratio if a >= level else 1 - ratio)
        if not math.isfinite(b):
            last_rise = rise_start = fall_start = None
            continue

        def crossing(v):
            return end if step else x + dt * ((v - a) / (b - a))

        if a < level <= b:
            t = crossing(level)
            rises.append(t)
            if last_rise is not None:
                periods.append(t - last_rise)
            last_rise = t
        elif b < level <= a:
            falls.append(crossing(level))
        if low < high:
            if a < low <= b:
                rise_start = crossing(low)
                fall_start = None
            if a < high <= b and rise_start is not None:
                rise_widths.append(crossing(high) - rise_start)
                rise_start = None
            if b < high <= a:
                fall_start = crossing(high)
                rise_start = None
            if b < low <= a and fall_start is not None:
                fall_widths.append(crossing(low) - fall_start)
                fall_start = None

    def average(items):
        return sum(items) / len(items) if items else None

    period = average(periods)
    rows = [("区间起点", times[0], unit), ("区间终点", times[-1], unit),
            ("有效区间长度", duration, unit), ("最小值", lo, ""), ("最大值", hi, ""),
            ("峰峰值", hi - lo, ""), ("加权平均值", area / duration if duration else None, ""),
            ("有效值 RMS", scale * math.sqrt(square / duration) if duration else None, ""),
            ("积分", area if duration else None, f"幅值·{unit}"), ("判定阈值", level, ""),
            ("上升穿越次数", len(rises), ""), ("下降穿越次数", len(falls), ""),
            ("首次上升穿越位置", rises[0] if rises else None, unit),
            ("首次下降穿越位置", falls[0] if falls else None, unit)]
    if unit in TIME_SCALE or unit == "ticks":
        rows.extend([("平均周期", period, unit),
                     ("占空比（区间内）", 100 * high_time / duration if duration else None, "%"),
                     ("平均上升时间 10–90%", average(rise_widths), unit),
                     ("平均下降时间 90–10%", average(fall_widths), unit)])
        if unit in TIME_SCALE:
            rows.append(("频率", 1 / (period * TIME_SCALE[unit]) if period else None, "Hz"))
    return rows


OPERATORS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
             ast.Div: operator.truediv, ast.Pow: math.pow}
FUNCTIONS = {"abs": abs, "sqrt": math.sqrt, "log10": math.log10, "ln": math.log,
             "exp": math.exp, "sin": math.sin, "cos": math.cos,
             "dB": lambda x: 20 * math.log10(abs(x))}


def expression(formula):
    """Build a scalar evaluator using the documented arithmetic grammar."""
    if len(formula) > 250:
        raise ValueError("表达式过长。")
    try:
        tree = ast.parse(formula.strip(), mode="eval")
    except SyntaxError as exc:
        raise ValueError("表达式语法有误。") from exc
    names = set()

    def visit(node):
        if isinstance(node, ast.Constant) and type(node.value) in (int, float):
            value = float(node.value)
            if math.isfinite(value):
                return lambda a, b: value
        if isinstance(node, ast.Name) and node.id in ("A", "B"):
            names.add(node.id)
            return (lambda a, b: a) if node.id == "A" else (lambda a, b: b)
        if isinstance(node, ast.BinOp) and type(node.op) in OPERATORS:
            left, right = visit(node.left), visit(node.right)
            op = OPERATORS[type(node.op)]
            return lambda a, b: op(left(a, b), right(a, b))
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
            operand = visit(node.operand)
            return (lambda a, b: -operand(a, b)) if isinstance(node.op, ast.USub) else operand
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and
                node.func.id in FUNCTIONS and len(node.args) == 1 and not node.keywords):
            operand, function = visit(node.args[0]), FUNCTIONS[node.func.id]
            return lambda a, b: function(operand(a, b))
        raise ValueError("仅支持 A、B、数值和列出的运算。")

    evaluator = visit(tree.body)
    if not names:
        raise ValueError("表达式须包含 A 或 B。")
    return evaluator, names


def calculate(a, b, bounds, mode, formula, name, unit):
    from waveview import Signal

    if mode == "表达式":
        evaluator, names = expression(formula)
        sources = [s for s, alias in ((a, "A"), (b, "B")) if alias in names]
    else:
        sources = [a]
    if any(s.kind != "analog" or not s.time for s in sources):
        raise ValueError("波形计算需要有采样点的模拟信号。")
    bounds = (max(bounds[0], *(s.time[0] for s in sources)),
              min(bounds[1], *(s.time[-1] for s in sources)))
    if mode == "表达式":
        knots, jumps = set(), set()
        for signal in sources:
            grid, _ = clipped(signal, bounds)
            knots.update(grid)
            jumps.update(x for x, previous in zip(grid[1:], grid) if x == previous)
        times, values = [], []
        for x in sorted(knots):
            for left_limit in ((True, False) if x in jumps else (False,)):
                try:
                    value = evaluator(sample(a, x, left_limit) if "A" in names else 0.,
                                      sample(b, x, left_limit) if "B" in names else 0.)
                except (ArithmeticError, ValueError):
                    value = math.nan
                times.append(x)
                values.append(value if math.isfinite(value) else math.nan)
        title = formula.strip() + " (" + ", ".join(s.name for s in sources) + ")"
    else:
        times, samples = clipped(a, bounds)
        if len(times) < 2:
            raise ValueError("求导和积分至少需要两个横轴位置。")
        delta = [(y - x) * TIME_SCALE.get(unit, 1.) for x, y in zip(times, times[1:])]
        if mode == "一阶导数":
            values = [(v - u) / dt if dt > 0 else math.nan
                      for u, v, dt in zip(samples, samples[1:], delta)]
            times = [x / 2 + y / 2 for x, y in zip(times, times[1:])]
        elif mode == "累积积分":
            if any(not math.isfinite(x) for x in samples):
                raise ValueError("积分区间内有未知数值。请缩小区间。")
            values = [0.]
            for u, v, dt in zip(samples, samples[1:], delta):
                values.append(values[-1] + (u / 2 + v / 2) * dt)
        else:
            raise ValueError("未知的波形运算。")
        title = f"{mode}({a.name})"
    if not any(math.isfinite(value) for value in values):
        raise ValueError("运算在此区间内没有有限结果。")
    return Signal(name.strip() or title, times, values)


def radix2_fft(buffer):
    """Transform a power-of-two complex buffer in place, with no normalization."""
    size = len(buffer)
    if not size or size & (size - 1):
        raise ValueError("FFT 点数必须为 2 的幂。")
    j = 0
    for i in range(1, size):
        bit = size >> 1
        while j & bit:
            j ^= bit
            bit >>= 1
        j ^= bit
        if i < j:
            buffer[i], buffer[j] = buffer[j], buffer[i]
    length = 2
    while length <= size:
        half = length // 2
        step = cmath.exp(-2j * math.pi / length)
        for i in range(0, size, length):
            phase = 1.
            for k in range(i, i + half):
                left, right = buffer[k], phase * buffer[k + half]
                buffer[k], buffer[k + half] = left + right, left - right
                phase *= step
        length *= 2


def spectrum(signal, bounds, unit, window, resample_count=None):
    from waveview import Dataset, Signal

    if signal.kind != "analog" or unit not in TIME_SCALE:
        raise ValueError("FFT 需要具有时间单位的模拟信号。")
    if resample_count is None:
        first = bisect.bisect_left(signal.time, bounds[0])
        stop = bisect.bisect_right(signal.time, bounds[1])
        n = stop - first
        if not 4 <= n <= 262144:
            raise ValueError("FFT 区间需要 4 至 262144 个采样点。可使用游标缩小区间。")
        times, samples = signal.time[first:stop], signal.values[first:stop]
        dt = (times[-1] - times[0]) / (n - 1)
        if dt <= 0 or any(not math.isclose(b-a, dt, rel_tol=1e-5)
                          for a, b in zip(times, times[1:])):
            raise ValueError("原始样本间隔不均匀。可选择「线性重采样」。")
    else:
        n = resample_count
        if type(n) is not int or not 4 <= n <= 262144:
            raise ValueError("重采样点数 N 应为 4 至 262144 之间的整数。")
        if not signal.time:
            raise ValueError("信号没有采样点。")
        left, right = max(bounds[0], signal.time[0]), min(bounds[1], signal.time[-1])
        dt = (right - left) / n
        if not math.isfinite(dt) or dt <= 0 or left + dt <= left or right - dt >= right:
            raise ValueError("区间过短或与信号没有交集，无法生成等间隔采样点。")
        first = bisect.bisect_right(signal.time, left)
        stop = bisect.bisect_left(signal.time, right)
        # Check the source trace as well as the target grid. A coarse grid
        # must not hide an unknown stretch between two target samples.
        if (not math.isfinite(sample(signal, left)) or
                not math.isfinite(sample(signal, right, left_limit=True)) or
                any(not math.isfinite(signal.values[i]) for i in range(first, stop))):
            raise ValueError("重采样区间内有未知数值。请用游标选择连续有效的区间。")
        samples = [sample(signal, left + i * dt) for i in range(n)]
    if any(not math.isfinite(v) for v in samples):
        raise ValueError("FFT 区间内有未知数值。")
    weights = ([.5 - .5 * math.cos(2 * math.pi * k / n) for k in range(n)]
               if window == "Hann" else [1.] * n)
    size = 1 << (n - 1).bit_length()
    buffer = [complex(w * y) for w, y in zip(weights, samples)] + [0j] * (size - n)
    radix2_fft(buffer)
    gain = sum(weights)
    frequency = [i / (size * dt * TIME_SCALE[unit]) for i in range(size // 2 + 1)]
    amplitude = [abs(buffer[i]) * (1 if i in (0, size // 2) else 2) / gain
                 for i in range(len(frequency))]
    label = f"|FFT({signal.name})| · {window}"
    if resample_count is not None:
        label += f" · 线性 {n} 点 · Δt={dt:.7g} {unit}"
    return Dataset([Signal(label, frequency, amplitude)], 0., frequency[-1], "Hz")


def open_analysis(viewer):
    data = viewer.data
    if not data.signals:
        return
    # Start with the signals the user highlighted in the browser.
    highlighted = viewer.browser.rows()
    selected = list(dict.fromkeys([*highlighted, *viewer.selected_indices(), 0]))
    if len(selected) == 1 and len(data.signals) > 1:
        selected.append(1)
    existing = getattr(viewer, "_analysis_window", None)
    if existing is not None and existing.winfo_exists():
        existing.destroy()
    win = tk.Toplevel(viewer.root)
    viewer._analysis_window = win
    win.title("波形分析")
    win.geometry("700x640")
    win.minsize(570, 490)
    win.transient(viewer.root)
    frame = ttk.Frame(win, padding=12)
    frame.pack(fill="both", expand=True)
    frame.columnconfigure(1, weight=1)
    names = [f"{i + 1}   {s.name}" for i, s in enumerate(data.signals)]
    selectors = []
    for i, alias in enumerate(("信号 A", "信号 B")):
        ttk.Label(frame, text=alias).grid(row=i, column=0, sticky="w", padx=(0, 10), pady=3)
        combo = ttk.Combobox(frame, values=names, state="readonly")
        combo.current(selected[i] if len(selected) > i else min(i, len(names) - 1))
        combo.grid(row=i, column=1, sticky="ew", pady=3)
        selectors.append(combo)
    scope = tk.StringVar(win, "全部数据")
    ttk.Label(frame, text="分析区间").grid(row=2, column=0, sticky="w")
    scope_combo = ttk.Combobox(frame, values=("全部数据", "可见区间", "游标 A 与 B 之间"),
                               textvariable=scope, state="readonly")
    scope_combo.grid(row=2, column=1, sticky="ew", pady=3)
    book = ttk.Notebook(frame)
    book.grid(row=3, column=0, columnspan=2, sticky="nsew", pady=(9, 0))
    frame.rowconfigure(3, weight=1)
    meas, calc, fft = (ttk.Frame(book, padding=10) for _ in range(3))
    for page, label in ((meas, "自动测量"), (calc, "波形计算"), (fft, "FFT 频谱")):
        book.add(page, text=label)

    def context():
        if viewer.data is not data:
            raise ValueError("当前数据集已切换。请在当前数据集中重新打开分析窗口。")
        bounds = (data.start, data.end)
        if scope.get() == "可见区间":
            bounds = (max(viewer.left, data.start), min(viewer.right, data.end))
        elif scope.get() == "游标 A 与 B 之间":
            if any(t is None for t in viewer.cursors):
                raise ValueError("请先在波形图上放置游标 A 和 B。")
            left, right = sorted(viewer.cursors)
            bounds = (max(left, data.start), min(right, data.end))
        if bounds[0] > bounds[1]:
            raise ValueError("分析区间与数据没有交集。")
        return tuple(data.signals[c.current()] for c in selectors), bounds

    from timing_tools import add_timing_tab
    add_timing_tab(book, viewer, data, context)
    from adc_tools import add_adc_tab
    add_adc_tab(book, viewer, data, context, selectors, scope)
    from replay_tools import add_replay_tab
    add_replay_tab(book, viewer, data, context, scope)

    threshold = tk.StringVar(win)
    bar = ttk.Frame(meas)
    bar.pack(fill="x", pady=(0, 8))
    ttk.Label(bar, text="阈值（数字默认 0.5，模拟默认中点）").pack(side="left")
    threshold_box = ttk.Entry(bar, textvariable=threshold, width=12)
    threshold_box.pack(side="left", padx=5)
    output = ttk.Frame(meas)
    output.pack(fill="both", expand=True)
    table = ttk.Treeview(output, columns=("metric", "value", "unit"), show="headings", height=12)
    for col, label, width in (("metric", "测量项", 180), ("value", "信号 A", 120), ("unit", "单位", 90)):
        table.heading(col, text=label)
        table.column(col, width=width, anchor="w")
    scroll = ttk.Scrollbar(output, orient="vertical", command=table.yview)
    table.configure(yscrollcommand=scroll.set)
    scroll.pack(side="right", fill="y")
    table.pack(side="left", fill="both", expand=True)
    info = tk.StringVar(win)
    ttk.Label(meas, textvariable=info, wraplength=570).pack(anchor="w", pady=(6, 0))

    def refresh(event=None):
        table.delete(*table.get_children())
        try:
            (a, _), bounds = context()
            text = threshold.get().strip()
            if text:
                try:
                    level = float(text)
                except ValueError:
                    raise ValueError("阈值应为数值。")
            else:
                level = None
            rows = measure(a, bounds, data.unit, level)
        except (ValueError, ArithmeticError) as error:
            info.set(str(error))
            return None
        for metric, value, unit in rows:
            table.insert("", "end", values=(metric, "—" if value is None else f"{value:.9g}", unit))
        info.set(f"信号 A · {a.name}")
        return a.name, rows

    def export():
        result = refresh()
        if result is None:
            return
        path = filedialog.asksaveasfilename(parent=win, defaultextension=".csv",
                                           filetypes=[("CSV", "*.csv")])
        if path:
            try:
                with open(path, "w", encoding="utf-8-sig", newline="") as stream:
                    writer = csv.writer(stream)
                    writer.writerow(["信号", "测量项", "值", "单位"])
                    name, rows = result
                    writer.writerows((name, metric, value, unit) for metric, value, unit in rows)
            except (OSError, csv.Error) as exc:
                messagebox.showerror("无法保存", str(exc), parent=win)

    ttk.Button(bar, text="计算", command=refresh).pack(side="left")
    ttk.Button(bar, text="导出 CSV…", command=export).pack(side="right")
    selectors[0].bind("<<ComboboxSelected>>", refresh)
    scope_combo.bind("<<ComboboxSelected>>", refresh)
    threshold_box.bind("<Return>", refresh)

    calc.columnconfigure(1, weight=1)
    mode = tk.StringVar(win, "表达式")
    formula = tk.StringVar(win, "A - B")
    trace_name = tk.StringVar(win)
    for i, label in enumerate(("运算", "表达式", "曲线名称（可选）")):
        ttk.Label(calc, text=label).grid(row=i, column=0, sticky="w", pady=5, padx=(0, 10))
    mode_box = ttk.Combobox(calc, textvariable=mode, state="readonly",
                            values=("表达式", "一阶导数", "累积积分"))
    mode_box.grid(row=0, column=1, sticky="ew")
    expr_box = ttk.Combobox(calc, textvariable=formula,
                            values=("A - B", "A + B", "A * B", "A / B", "abs(A)", "dB(A)", "sqrt(A)"))
    expr_box.grid(row=1, column=1, sticky="ew")

    def update_mode(event):
        expr_box.configure(state="normal" if mode.get() == "表达式" else "disabled")

    mode_box.bind("<<ComboboxSelected>>", update_mode)
    ttk.Entry(calc, textvariable=trace_name).grid(row=2, column=1, sticky="ew")
    ttk.Label(calc, text="表达式可用 +、-、*、/、**、括号和 abs、sqrt、ln、log10、exp、sin、cos、dB。"
              "A、B 按横轴插值对齐。对时间信号求导或积分时，横轴单位折算为秒。",
              wraplength=490, justify="left").grid(row=3, column=0, columnspan=2, sticky="w", pady=8)
    calc_status = tk.StringVar(win)

    def compute():
        try:
            signals, bounds = context()
            trace = calculate(*signals, bounds, mode.get(), formula.get(), trace_name.get(), data.unit)
            viewer.add_signals([trace])
            for combo in selectors:
                combo.configure(values=[f"{i + 1}   {s.name}" for i, s in enumerate(data.signals)])
            calc_status.set(f"已添加曲线 · {trace.name}")
        except (ValueError, ArithmeticError) as exc:
            calc_status.set(str(exc))

    ttk.Button(calc, text="添加计算曲线", command=compute).grid(row=4, column=0, columnspan=2, sticky="w")
    ttk.Label(calc, textvariable=calc_status, wraplength=480).grid(row=5, column=0, columnspan=2,
                                                                    sticky="w", pady=8)

    fft_window = tk.StringVar(win, "Hann")
    fft_status = tk.StringVar(win)
    ttk.Label(fft, text="窗函数").pack(anchor="w")
    ttk.Combobox(fft, textvariable=fft_window, values=("Hann", "矩形窗"), state="readonly").pack(anchor="w")
    resample = tk.BooleanVar(win, False)
    count = tk.StringVar(win, "1024")
    sample_row = ttk.Frame(fft)
    sample_row.pack(anchor="w", pady=(8, 0))
    ttk.Checkbutton(sample_row, text="线性重采样", variable=resample,
                    command=lambda: count_box.configure(state="normal" if resample.get() else "disabled")).pack(side="left")
    ttk.Label(sample_row, text="点数 N").pack(side="left", padx=(12, 4))
    count_box = ttk.Entry(sample_row, textvariable=count, width=9, state="disabled")
    count_box.pack(side="left")
    ttk.Label(fft, text="默认使用原始等间隔样本计算单边峰值幅度谱。重采样在信号与所选区间的交集内取 N 点，"
              "包含左端点，不包含右端点，Δt = 区间长度 / N。非 2 的幂次的点数自动补零。频率单位为 Hz。",
              wraplength=490).pack(anchor="w", pady=10)

    def run_fft():
        try:
            (a, _), bounds = context()
            n = None
            if resample.get():
                try:
                    n = int(count.get())
                except ValueError as exc:
                    raise ValueError("重采样点数 N 必须是整数。") from exc
            result = spectrum(a, bounds, data.unit, fft_window.get(), n)
            viewer.load(result, f"FFT · {a.name}")
            win.destroy()
        except (ValueError, ArithmeticError) as exc:
            fft_status.set(str(exc))

    ttk.Button(fft, text="打开频谱", command=run_fft).pack(anchor="w")
    ttk.Label(fft, textvariable=fft_status).pack(anchor="w", pady=8)
    refresh()
    return win
