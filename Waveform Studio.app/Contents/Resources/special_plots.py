"""Histogram, XY and eye diagram dialogs."""

from bisect import bisect_left, bisect_right
from heapq import merge
from itertools import groupby
import math
import statistics
import tkinter as tk
from tkinter import messagebox, ttk


def numeric(value):
    try:
        number = float(value)
        return number if math.isfinite(number) else math.nan
    except (ValueError, TypeError):
        return math.nan


def bounded_samples(signal, left, right):
    start = bisect_left(signal.time, left)
    stop = bisect_right(signal.time, right)
    return signal.time[start:stop], signal.values[start:stop]


def interpolate(signal, coordinate):
    times, values = signal.time, signal.values
    index = bisect_right(times, coordinate) - 1
    if index < 0 or coordinate > times[-1]:
        return math.nan
    left = numeric(values[index])
    if coordinate == times[index] or signal.kind == "digital":
        return left
    ratio = (coordinate - times[index]) / (times[index + 1] - times[index])
    return (1 - ratio) * left + ratio * numeric(values[index + 1])


def xy_points(horizontal, vertical, left, right):
    if not horizontal.time or not vertical.time:
        return []
    left = max(left, horizontal.time[0], vertical.time[0])
    right = min(right, horizontal.time[-1], vertical.time[-1])
    if left > right:
        return []
    first, _ = bounded_samples(horizontal, left, right)
    second, _ = bounded_samples(vertical, left, right)
    points = []
    stepped = horizontal.kind == "digital" or vertical.kind == "digital"
    for time, _ in groupby(merge((left, right), first, second)):
        if stepped and time > left:
            points.append(tuple(interpolate(signal, math.nextafter(time, -math.inf)
                                           if signal.kind == "digital" else time)
                                for signal in (horizontal, vertical)))
        points.append((interpolate(horizontal, time), interpolate(vertical, time)))
    return points


def histogram(signal, left, right, bins):
    _, samples = bounded_samples(signal, left, right)
    values = [value for sample in samples if math.isfinite(value := numeric(sample))]
    if not values:
        return []
    minimum, maximum = extent(min(values), max(values))
    width = (maximum - minimum) / bins
    counts = [0] * bins
    for value in values:
        counts[min(bins - 1, int((value - minimum) / width))] += 1
    return [(minimum + index * width, minimum + (index + 1) * width, count)
            for index, count in enumerate(counts)]


def eye_traces(signal, left, right, period, offset, cycle_limit=250):
    if not signal.time:
        return [], False
    left = max(left, signal.time[0])
    right = min(right, signal.time[-1])
    if right <= left:
        return [], False
    start_cycle = math.floor((left - offset) / period)
    end_cycle = math.ceil((right - offset) / period)
    cycles = end_cycle - start_cycle
    stride = max(1, (cycles + cycle_limit - 1) // cycle_limit)
    traces = []
    for cycle in range(start_cycle, end_cycle, stride):
        origin = offset + cycle * period
        start = max(left, origin)
        stop = min(right, origin + period)
        if stop <= start:
            continue
        times, values = bounded_samples(signal, start, stop)
        path = [(start - origin, interpolate(signal, start))]
        for timestamp, sample in zip(times, values):
            value = numeric(sample)
            if signal.kind == "digital" and math.isfinite(path[-1][1]):
                path.append((timestamp - origin, path[-1][1]))
            path.append((timestamp - origin, value))
        last = interpolate(signal, stop)
        if signal.kind == "digital" and math.isfinite(path[-1][1]):
            path.append((stop - origin, path[-1][1]))
        path.append((stop - origin, last))
        traces.append(path)
    return traces, stride > 1



def eye_metrics(paths, period):
    """Observed NRZ opening for complete finite UIs in the displayed ensemble."""
    complete = [path for path in paths if len(path) >= 2 and
                math.isclose(path[0][0], 0, abs_tol=period * 1e-9) and
                math.isclose(path[-1][0], period, rel_tol=1e-9) and
                all(math.isfinite(y) for x, y in path)]
    if not complete:
        return 0, None, None, None
    threshold = (min(y for path in complete for x, y in path) / 2 +
                 max(y for path in complete for x, y in path) / 2)
    low, high, phases = [], [], []
    center = period / 2
    for path in complete:
        i = bisect_right(path, center, key=lambda point: point[0]) - 1
        x0, y0 = path[i]
        x1, y1 = path[i+1]
        ratio = (center-x0) / (x1-x0)
        y = (1-ratio)*y0 + ratio*y1
        (low if y < threshold else high).append(y)
        for (x0, y0), (x1, y1) in zip(path, path[1:]):
            if (y0 < threshold) != (y1 < threshold):
                x = x0 + (x1-x0) * ((threshold-y0) / (y1-y0))
                phases.append(x % period)
    height = None
    if min(len(low), len(high)) >= 2:
        height = (statistics.fmean(high) - statistics.fmean(low) -
                  3*(statistics.pstdev(low) + statistics.pstdev(high)))
    width = None
    if len(phases) >= 2:
        phases.sort()
        width = max(phases[0]+period-phases[-1], max(b-a for a,b in zip(phases,phases[1:])))
    return len(complete), threshold, height, width

def extent(low, high):
    if low != high:
        return low, high
    margin = abs(low) * 0.05 or 0.5
    return low - margin, high + margin


HIST = "幅值直方图"
XY = "XY 轨迹"
EYE = "眼图"


def open_special(viewer):
    indices = viewer.selected_indices()
    available = [
        viewer.data.signals[index] for index in indices
        if viewer.data.signals[index].kind in ("analog", "digital")
    ]
    if not available:
        messagebox.showinfo("专用图表", "请选择至少一条模拟或数字信号。", parent=viewer.root)
        return
    SpecialPlot(viewer, available)


class SpecialPlot:
    def __init__(self, viewer, signals):
        self.signals = signals
        self.left, self.right = viewer.left, viewer.right
        self.unit = viewer.data.unit
        self.window = tk.Toplevel(viewer.root)
        self.window.title("Waveform Studio · 专用图表")
        self.window.geometry("850x590")
        self.window.minsize(650, 420)

        self.mode = tk.StringVar(value=HIST)
        self.bins = tk.StringVar(value="30")
        span = self.right - self.left
        self.period = tk.StringVar(value=f"{span / 10:.8g}")
        self.offset = tk.StringVar(value="0")
        toolbar = ttk.Frame(self.window, padding=8)
        toolbar.pack(fill="x")
        self.combo(toolbar, "图表", (HIST, XY, EYE), variable=self.mode, width=15)
        from eye_mask import open_eye_mask
        ttk.Button(toolbar, text="模板与 DDR 采样…", command=lambda: open_eye_mask(viewer)).pack(side="left", padx=6)
        from statistical_tools import open_statistics
        ttk.Button(toolbar, text="Pareto / Q-Q…", command=lambda: open_statistics(viewer)).pack(side="left", padx=4)
        self.options = ttk.Frame(self.window, padding=(8, 0, 8, 8))
        self.options.pack(fill="x")
        names = [f"{index + 1}. {signal.name}" for index, signal in enumerate(signals)]
        self.primary = self.combo(self.options, "信号 / X", names)
        self.secondary = self.combo(self.options, "Y", names, initial=min(1, len(names) - 1))
        self.bins_controls = self.entry(self.options, "区间数", self.bins)
        self.period_controls = self.entry(self.options, f"周期 ({self.unit})", self.period)
        self.offset_controls = self.entry(self.options, f"起点 ({self.unit})", self.offset)
        ttk.Button(self.options, text="绘制", command=self.refresh).pack(side="right")
        self.status = ttk.Label(self.window, padding=(10, 6), anchor="w")
        self.status.pack(side="bottom", fill="x")
        self.canvas = tk.Canvas(self.window, bg="#111b28", highlightthickness=0)
        self.canvas.pack(fill="both", expand=True)
        self.canvas.bind("<Configure>", lambda event: self.draw())
        self.window.bind("<Return>", lambda event: self.refresh())
        self.mode.trace_add("write", self.update_mode)
        self.update_mode()

    def combo(self, parent, label, values, variable=None, width=24, initial=0):
        frame = ttk.Frame(parent)
        frame.pack(side="left", padx=(0, 10))
        ttk.Label(frame, text=label).pack(anchor="w")
        combo = ttk.Combobox(frame, textvariable=variable, values=values,
                             width=width, state="readonly")
        combo.current(initial)
        combo.pack(anchor="w")
        combo.bind("<<ComboboxSelected>>", lambda event: self.refresh())
        return combo

    def entry(self, parent, text, variable):
        frame = ttk.Frame(parent)
        ttk.Label(frame, text=text).pack(anchor="w")
        ttk.Entry(frame, textvariable=variable, width=10).pack(anchor="w")
        return frame

    def update_mode(self, *_):
        self.secondary.master.pack_forget()
        for frame in (self.bins_controls, self.period_controls, self.offset_controls):
            frame.pack_forget()
        if self.mode.get() == XY:
            self.secondary.master.pack(side="left", padx=(0, 10))
        elif self.mode.get() == HIST:
            self.bins_controls.pack(side="left", padx=(0, 10))
        else:
            self.period_controls.pack(side="left", padx=(0, 10))
            self.offset_controls.pack(side="left", padx=(0, 10))
        self.refresh()

    def refresh(self):
        mode = self.mode.get()
        signal = self.signals[self.primary.current()]
        message = f"数据范围  {self.left:.6g} 至 {self.right:.6g} {self.unit}"
        self.paths, self.bars, self.bounds = [], [], None
        try:
            if mode == HIST:
                bins = int(self.bins.get())
                if not 1 <= bins <= 200:
                    raise ValueError("区间数须为 1 至 200 的整数。")
                self.bars = histogram(signal, self.left, self.right, bins)
                if self.bars:
                    self.bounds = (self.bars[0][0], self.bars[-1][1], 0,
                                   max(count for _, _, count in self.bars))
                self.axis_labels = (signal.name, "样本数")
            elif mode == XY:
                vertical = self.signals[self.secondary.current()]
                self.paths = [xy_points(signal, vertical, self.left, self.right)]
                self.axis_labels = (signal.name, vertical.name)
            else:
                period, offset = float(self.period.get()), float(self.offset.get())
                if not math.isfinite(period) or period <= 0 or not math.isfinite(offset):
                    raise ValueError("请输入正的有限周期和有限起点。")
                if period <= math.ulp(max(abs(offset), abs(self.left), abs(self.right))):
                    raise ValueError("周期低于当前数据坐标的精度。")
                self.paths, limited = eye_traces(signal, self.left, self.right, period, offset)
                self.axis_labels = (f"周期内时间 ({self.unit})", signal.name)
                if limited:
                    message += " · 已均匀抽取至多 250 个周期"
                count, threshold, eye_height, eye_width = eye_metrics(self.paths, period)
                if threshold is not None:
                    height_label = "—" if eye_height is None else f"{eye_height:.6g}"
                    width_label = "—" if eye_width is None else f"{eye_width:.6g} {self.unit}"
                    message += (f"\n{count} 个完整有效 UI · 中点阈值 {threshold:.6g} · "
                                f"中心眼高（两电平均值差扣除两侧 3σ） {height_label}\n"
                                f"阈值交点的最大无穿越相位宽度 {width_label}")
            if self.bounds is None and self.paths:
                finite = [(x, y) for path in self.paths for x, y in path
                          if math.isfinite(x) and math.isfinite(y)]
                if finite:
                    xs, ys = zip(*finite)
                    x_range = (0, period) if mode == EYE else extent(min(xs), max(xs))
                    self.bounds = (*x_range, *extent(min(ys), max(ys)))
        except (ValueError, OverflowError) as error:
            message = str(error)
        self.status.configure(text=message)
        self.draw()

    def draw(self):
        canvas = self.canvas
        canvas.delete("all")
        if self.bounds is None:
            canvas.create_text(canvas.winfo_width() / 2, canvas.winfo_height() / 2,
                               text="当前范围没有可绘制的数据", fill="#b2c3d4")
            return
        low_x, high_x, low_y, high_y = self.bounds
        left, top = 84, 38
        right = max(left + 1, canvas.winfo_width() - 28)
        bottom = max(top + 1, canvas.winfo_height() - 59)

        def position(x, y):
            return (left + (x - low_x) / (high_x - low_x) * (right - left),
                    bottom - (y - low_y) / (high_y - low_y) * (bottom - top))

        for index in range(6):
            ratio = index / 5
            x_value = low_x + ratio * (high_x - low_x)
            y_value = low_y + ratio * (high_y - low_y)
            x, y = position(x_value, y_value)
            canvas.create_line(x, top, x, bottom, fill="#314255")
            canvas.create_line(left, y, right, y, fill="#314255")
            canvas.create_text(x, bottom + 14, text=f"{x_value:.5g}", fill="#abc0d3")
            canvas.create_text(left - 7, y, text=f"{y_value:.5g}", fill="#abc0d3", anchor="e")
        canvas.create_text((left + right) / 2, bottom + 37, text=self.axis_labels[0], fill="#dbe6f0")
        canvas.create_text(left, top - 18, text=self.axis_labels[1], fill="#dbe6f0", anchor="w")
        for start, stop, count in self.bars:
            if count:
                x1, y1 = position(start, 0)
                x2, y2 = position(stop, count)
                canvas.create_rectangle(x1, y2, x2, y1, fill="#42b99a", outline="#142d37")
        for path in self.paths:
            for finite, group in groupby(path, key=lambda pt: all(map(math.isfinite, pt))):
                if not finite:
                    continue
                points = [coordinate for x, y in group for coordinate in position(x, y)]
                if len(points) == 2:
                    x, y = points
                    canvas.create_oval(x - 2, y - 2, x + 2, y + 2, fill="#61e6c0", outline="")
                elif points:
                    canvas.create_line(*points, fill="#61e6c0", width=1)
