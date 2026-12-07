"""Synchronized overlay and stacked views for a snapshot of a waveform dataset."""

import math
import tkinter as tk
from bisect import bisect_left, bisect_right
from tkinter import ttk


COLORS = ("#64e4bd", "#ffb772", "#aaaaff", "#f29cc6", "#7dc9ff", "#e8da75",
          "#b8df86", "#ffa79d")
CURSOR_COLORS = ("#fff09b", "#ffb5dc")
GRID = "#354659"
TEXT = "#bbcad9"
LEFT = 82
TOP = 36


def sample_value(signal, x, end):
    """Evaluate a trace at x using linear interpolation or held digital values."""
    if x is None or x > end:
        return None
    times = signal.time
    i = bisect_right(times, x) - 1
    if i < 0:
        return None
    value = signal.values[i]
    if signal.kind != "analog":
        return value
    if not math.isfinite(value):
        return None
    if times[i] == x:
        return value
    if i + 1 == len(times) or not math.isfinite(signal.values[i + 1]):
        return None
    fraction = (x - times[i]) / (times[i + 1] - times[i])
    return value * (1 - fraction) + signal.values[i + 1] * fraction


def visible_analog(signal, left, right):
    """Include exact edge intersections and preserve gaps as nonfinite values."""
    start = bisect_left(signal.time, left)
    stop = bisect_right(signal.time, right)
    if start and start < len(signal.time) and signal.time[start] > left:
        value = sample_value(signal, left, right)
        if value is not None:
            yield left, value
    for i in range(start, stop):
        yield signal.time[i], signal.values[i]
    if stop and stop < len(signal.time) and signal.time[stop - 1] < right:
        value = sample_value(signal, right, right)
        if value is not None:
            yield right, value


def format_value(value):
    if value is None:
        return "—"
    if isinstance(value, str):
        return value
    return f"{value:.7g}"


from cursor_tools import hit_cursor


class Comparison:
    def __init__(self, viewer):
        self.window = win = tk.Toplevel(viewer.root)
        name = viewer.filename.cget("text")
        win.title(f"波形对比 · {name}")
        win.geometry("1040x720")
        win.minsize(690, 480)
        self.signals = tuple(viewer.data.signals)
        self.start, self.end, self.unit = viewer.data.start, viewer.data.end, viewer.data.unit
        self.left, self.right = viewer.left, viewer.right
        self.cursors = list(viewer.cursors)
        self.stacked = tk.BooleanVar(win, False)
        self.active = tk.IntVar(win, 0)
        self.drag = None
        self.cursor_target = None
        self._redraw = None
        tools = ttk.Frame(win, padding=6)
        tools.pack(fill="x")
        self.mode_controls(tools)
        for label, callback in (("放大", lambda: self.zoom(.5)), ("缩小", lambda: self.zoom(2)),
                                 ("全范围", self.fit)):
            ttk.Button(tools, text=label, command=callback, width=7).pack(side="left")
        for index, label in enumerate(("游标 A", "游标 B")):
            ttk.Radiobutton(tools, text=label, variable=self.active, value=index).pack(side="left", padx=3)
        ttk.Button(tools, text="清除", command=self.clear, width=6).pack(side="left")
        self.summary = ttk.Label(win, padding=(10, 2))
        self.summary.pack(side="bottom", fill="x")
        split = ttk.Panedwindow(win, orient="vertical")
        split.pack(fill="both", expand=True)
        plot = ttk.Frame(split)
        split.add(plot, weight=4)
        self.canvas = c = tk.Canvas(plot, background="#151e29", highlightthickness=0, height=380)
        scroll = ttk.Scrollbar(plot, orient="vertical", command=c.yview)
        c.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        c.pack(side="left", fill="both", expand=True)
        legend = ttk.Frame(split, padding=(6, 3))
        split.add(legend, weight=1)
        self.legend_controls(legend)
        table_box = ttk.Frame(legend)
        table_box.pack(fill="both", expand=True)
        self.table = table = ttk.Treeview(table_box, columns=("a", "b", "delta"), height=5,
                                          selectmode="extended")
        for column, label in (("#0", "信号"), ("a", "A"), ("b", "B"), ("delta", "B − A")):
            table.heading(column, text=label, anchor="w")
            table.column(column, width=290 if column == "#0" else 110, minwidth=60, anchor="w")
        scrollbar = ttk.Scrollbar(table_box, orient="vertical", command=table.yview)
        table.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side="right", fill="y")
        table.pack(fill="both", expand=True)
        self.swatches = []
        for color in COLORS:
            swatch = tk.PhotoImage(master=win, width=11, height=11)
            swatch.put(color, to=(0, 0, 11, 11))
            self.swatches.append(swatch)
        for i, signal in enumerate(self.signals):
            table.insert("", "end", iid=str(i), text=signal.name, image=self.swatches[i % len(COLORS)])
        selected = tuple(str(i) for i in viewer.selected_indices())
        if selected:
            table.selection_set(selected)
            table.see(selected[0])
        table.bind("<<TreeviewSelect>>", self.selection_changed)
        c.bind("<Configure>", self.refresh)
        c.bind("<MouseWheel>", self.wheel)
        c.bind("<Button-4>", self.wheel)
        c.bind("<Button-5>", self.wheel)
        c.bind("<ButtonPress-1>", self.press)
        c.bind("<B1-Motion>", self.pan)
        c.bind("<ButtonRelease-1>", self.release)
        self.refresh()

    def mode_controls(self, tools):
        ttk.Radiobutton(tools, text="叠加模拟信号", variable=self.stacked, value=False,
                        command=self.refresh).pack(side="left")
        ttk.Radiobutton(tools, text="独立面板", variable=self.stacked, value=True,
                        command=self.refresh).pack(side="left", padx=(0, 8))

    def legend_controls(self, legend):
        ttk.Label(legend, text="选中要显示的信号（可多选）").pack(anchor="w")

    def selection_changed(self, event=None):
        self.canvas.yview_moveto(0)
        self.refresh()

    @property
    def width(self):
        return max(1, self.canvas.winfo_width() - LEFT - 24)

    def pixel(self, t):
        return LEFT + (t - self.left) / (self.right - self.left) * self.width

    def timestamp(self, x):
        ratio = min(1., max(0., (x - LEFT) / self.width))
        return (1 - ratio) * self.left + ratio * self.right

    def fit(self):
        self.left, self.right = self.start, self.end
        if self.left == self.right:
            margin = max(0.5, abs(self.left) * 1e-8)
            self.left -= margin
            self.right += margin
        self.refresh()

    def zoom(self, factor, center=None):
        if center is None:
            center = self.left / 2 + self.right / 2
        left = center + (self.left - center) * factor
        right = center + (self.right - center) * factor
        if left < right and math.isfinite(right - left):
            self.left, self.right = left, right
            self.refresh()

    def wheel(self, event):
        if LEFT <= event.x <= LEFT + self.width:
            self.zoom(.8 if event.num == 4 or event.delta > 0 else 1.25, self.timestamp(event.x))

    def press(self, event):
        if LEFT <= event.x <= LEFT + self.width:
            self.drag = (event.x, self.left, self.right)
            self.cursor_target = hit_cursor(self.cursors, event.x, self.left, self.right, self.pixel, self.active.get())

    def pan(self, event):
        if self.drag:
            x, left, right = self.drag
            if abs(event.x - x) > 3:
                if self.cursor_target is not None:
                    self.active.set(self.cursor_target)
                    self.cursors[self.cursor_target] = self.timestamp(event.x)
                    self.refresh()
                    return
                delta = (x - event.x) / self.width * (right - left)
                if math.isfinite(left + delta) and math.isfinite(right + delta):
                    self.left, self.right = left + delta, right + delta
                    self.refresh()

    def release(self, event):
        if self.drag:
            x, left, right = self.drag
            if self.cursor_target is not None and abs(event.x - x) > 3:
                self.active.set(self.cursor_target)
                self.cursors[self.cursor_target] = self.timestamp(event.x)
                self.refresh()
            elif abs(event.x - x) <= 3 and (left, right) == (self.left, self.right):
                self.cursors[self.active.get()] = self.timestamp(event.x)
                self.refresh()
        self.drag = None

    def clear(self):
        self.cursors = [None, None]
        self.refresh()

    def refresh(self, event=None):
        if self._redraw is None:
            self._redraw = self.canvas.after_idle(self.draw)

    def panel_rows(self):
        selected = [int(i) for i in self.table.selection()]
        panels = [[i] for i in selected]
        if not self.stacked.get():
            analog = [i for i in selected if self.signals[i].kind == "analog"]
            panels = ([analog] if analog else []) + [
                [i] for i in selected if self.signals[i].kind != "analog"]
        return [("", group) for group in panels]

    def draw(self):
        self._redraw = None
        c = self.canvas
        c.delete("all")
        panels = self.panel_rows()
        selected = [i for _, group in panels for i in group]
        available = max(1, c.winfo_height() - TOP - 10)
        row_height = max(118, available / max(len(panels), 1))
        bottom = TOP + max(1, len(panels)) * row_height
        c.configure(scrollregion=(0, 0, c.winfo_width(), bottom + 9))
        divisions = max(2, min(10, self.width // 96))
        c.create_text(8, TOP / 2, text=self.unit, anchor="w", fill=TEXT)
        for i in range(divisions + 1):
            x = LEFT + self.width * i / divisions
            c.create_text(x, TOP / 2, text=f"{self.timestamp(x):.5g}", fill=TEXT)
            c.create_line(x, TOP, x, bottom, fill=GRID)
        if not panels:
            c.create_text(LEFT, TOP + 25, anchor="w", text="在下方选择要对比的信号", fill=TEXT)
        for row, (group_name, group) in enumerate(panels):
            top = TOP + row * row_height
            low = top + row_height - 12
            high = top + 26
            i = group[0]
            signal = self.signals[i]
            title = signal.name if len(group) == 1 else f"模拟叠加 · {len(group)} 个信号"
            if group_name:
                title = f"{group_name}  /  {title}"
            c.create_line(4, top, LEFT + self.width, top, fill=GRID)
            c.create_text(8, top + 4, anchor="nw", text=title,
                          fill=COLORS[i % len(COLORS)] if len(group) == 1 else TEXT)
            if signal.kind == "analog":
                self.analog_panel(group, high, low)
            else:
                self.logic_panel(signal, high, low, COLORS[i % len(COLORS)])
        for name, t, color in zip("AB", self.cursors, CURSOR_COLORS):
            if t is not None and self.left <= t <= self.right:
                x = self.pixel(t)
                c.create_line(x, TOP - 6, x, bottom, fill=color, dash=(4, 3))
                c.create_text(x + 3, TOP - 6, anchor="nw", text=name, fill=color)
        self.readouts(selected)

    def readouts(self, selected):
        # Clear deselected rows so they cannot retain an older cursor reading.
        previous = getattr(self, "_displayed", set())
        for i in previous.difference(selected):
            self.table.item(str(i), values=("", "", ""))
        self._displayed = set(selected)
        for i in selected:
            signal = self.signals[i]
            a, b = (sample_value(signal, t, self.end) for t in self.cursors)
            diff = b - a if signal.kind == "analog" and a is not None and b is not None else None
            self.table.item(str(i), values=tuple(map(format_value, (a, b, diff))))
        labels = [f"{name}  {t:.7g} {self.unit}" for name, t in zip("AB", self.cursors)
                  if t is not None]
        if None not in self.cursors:
            labels.append(f"Δ  {self.cursors[1] - self.cursors[0]:.7g} {self.unit}")
        self.summary.configure(text="    ·    ".join(labels) or "点击设置游标，拖动平移，滚轮缩放")

    def analog_panel(self, group, high, low):
        # Two passes avoid allocating a second copy of long traces for the current view.
        minimum, maximum = math.inf, -math.inf
        for i in group:
            for _, value in visible_analog(self.signals[i], self.left, self.right):
                if math.isfinite(value):
                    minimum, maximum = min(minimum, value), max(maximum, value)
        if minimum > maximum:
            return
        magnitude = max(abs(minimum), abs(maximum)) or 1
        base = minimum / magnitude
        span = maximum / magnitude - base
        for fraction in (0, .5, 1) if span else (.5,):
            y = low + (high - low) * fraction
            value = minimum * (1 - fraction) + maximum * fraction
            self.canvas.create_text(LEFT - 6, y, text=f"{value:.4g}", fill=TEXT, anchor="e")
            self.canvas.create_line(LEFT, y, LEFT + self.width, y, fill=GRID, dash=(2, 5))
        for i in group:
            points = []
            bucket = None
            first = last = lowest = highest = None
            color = COLORS[i % len(COLORS)]

            def flush_bucket():
                if first is not None:
                    # Keep extrema in their original order within this screen pixel.
                    for _, x, y in sorted(set((first, lowest, highest, last))):
                        points.extend((x, y))

            def flush_line():
                if len(points) > 2:
                    self.canvas.create_line(points, fill=color, width=1.6)
                elif points:
                    x, y = points
                    self.canvas.create_oval(x-2, y-2, x+2, y+2, fill=color, outline="")
                points.clear()

            for order, (t, value) in enumerate(visible_analog(self.signals[i], self.left, self.right)):
                if not math.isfinite(value):
                    flush_bucket()
                    flush_line()
                    first = bucket = None
                    continue
                x = self.pixel(t)
                fraction = (value / magnitude - base) / span if span else .5
                point = (order, x, low + (high - low) * fraction)
                if int(x) != bucket:
                    flush_bucket()
                    first = lowest = highest = point
                    bucket = int(x)
                else:
                    if point[2] < lowest[2]:
                        lowest = point
                    if point[2] > highest[2]:
                        highest = point
                last = point
            flush_bucket()
            flush_line()

    def logic_panel(self, signal, high, low, color):
        c = self.canvas
        first = max(0, bisect_right(signal.time, self.left) - 1)
        stop = bisect_right(signal.time, self.right)
        middle = (low + high) / 2
        levels = {"0": low, "1": high}
        for i in range(first, stop):
            end = signal.time[i + 1] if i + 1 < len(signal.time) else self.end
            if end < self.left:
                continue
            x1 = self.pixel(max(self.left, signal.time[i]))
            x2 = self.pixel(min(self.right, end))
            value = str(signal.values[i])
            if signal.kind == "bus":
                c.create_rectangle(x1, high, x2, low, outline=color)
                if len(value) * 8 + 9 < x2 - x1:
                    c.create_text((x1 + x2) / 2, middle, text=value, fill=color)
            else:
                y = levels.get(value, middle)
                c.create_line(x1, y, x2, y, fill=color, width=2, dash=() if value in levels else (3, 3))
                if i > first:
                    c.create_line(x1, levels.get(signal.values[i - 1], middle), x1, y, fill=color)
                if value not in levels and x2 - x1 > 22:
                    c.create_text((x1 + x2) / 2, y - 8, text=value.upper(), fill=color)


def open_comparison(viewer):
    return Comparison(viewer)
