"""Named waveform markers, threshold crossings and live interval monitors."""
from bisect import bisect_left, bisect_right
import math
import tkinter as tk
from tkinter import messagebox, simpledialog, ttk

from analysis_tools import clipped
from comparison import sample_value
from amplitude_axis import fraction

PALETTE = ("#76dbff", "#fbbe9d", "#b4ef8f", "#daaeff", "#ffd59c")


def default_settings():
    return {"markers": [], "signals": [], "interval": "visible"}


def valid_settings(settings, signals):
    def valid_signal(i):
        return type(i) is int and 0 <= i < len(signals)
    try:
        names = set()
        if settings["interval"] not in ("visible", "ab"):
            return False
        if not all(valid_signal(i) and signals[i].kind != "bus" for i in settings["signals"]):
            return False
        for m in settings["markers"]:
            if (not isinstance(m["name"], str) or not m["name"].strip() or m["name"] in names or
                not valid_signal(m["signal"]) or m["axis"] not in ("x", "y") or
                (m["axis"] == "y" and signals[m["signal"]].kind == "bus") or
                type(m["at"]) not in (float, int) or not math.isfinite(m["at"])):
                return False
            names.add(m["name"])
        return isinstance(settings["signals"], list) and isinstance(settings["markers"], list)
    except (KeyError, TypeError, OverflowError):
        return False


def f(value):
    if isinstance(value, str):
        return value
    return f"{value:.7g}" if value is not None and math.isfinite(value) else "—"


def slope(signal, at):
    """Slope of the sampled linear segment to the right, or left at the final sample."""
    times = signal.time
    if signal.kind != "analog" or len(times) < 2 or at < times[0] or at > times[-1]:
        return None
    i = bisect_right(times, at) - 1
    if times[i] == at and i and times[i - 1] == at:
        return None
    if i + 1 == len(times):
        i -= 1
    a, b = signal.values[i:i + 2]
    if math.isfinite(a) and math.isfinite(b):
        result = (b - a) / (times[i + 1] - times[i])
        if math.isfinite(result):
            return result
    return None


def crossings(signal, level, low, high):
    """Return entries into/crossings of the level, treating a plateau once."""
    if signal.kind == "bus":
        return []
    try:
        times, values = clipped(signal, (low, high))
    except ValueError:
        return []
    found = []
    last = math.nan
    for i, value in enumerate(values):
        if value == level and last != level:
            x = times[i]
        elif math.isfinite(last) and math.isfinite(value) and (last < level < value or value < level < last):
            if signal.kind == "digital":
                x = times[i]
            else:
                scale = max(abs(last), abs(level), abs(value), 1.)
                ratio = (level / scale - last / scale) / (value / scale - last / scale)
                x = times[i - 1] * (1 - ratio) + times[i] * ratio
        else:
            last = value
            continue
        if not found or found[-1] != x:
            found.append(x)
        last = value
    return found


def interval_stats(signal, bounds):
    if bounds is None:
        return (None,) * 4
    try:
        times, values = clipped(signal, bounds)
    except ValueError:
        return (None,) * 4
    finite = [v for v in values if math.isfinite(v)]
    if not finite:
        return (None,) * 4
    low, high = min(finite), max(finite)
    scale = max(abs(low), abs(high)) or 1
    length = area = squares = 0.
    step = signal.kind == "digital"
    for i in range(1, len(times)):
        a = values[i - 1] / scale
        b = a if step else values[i] / scale
        if math.isfinite(a) and math.isfinite(b):
            dt = times[i] - times[i - 1]
            length += dt
            area += (a + b) / 2 * dt
            squares += (a * a + a * b + b * b) / 3 * dt
    return low, high, scale * (area / length) if length else None, scale * math.sqrt(squares / length) if length else None


class MonitorLayer:
    def __init__(self, viewer):
        self.v = viewer
        self.window = None
        self.pending = None
        self.drag = None
        self.ranges = {}
        self.settings = default_settings()
        self.hits = []
        self.stat_cache = {}
        self.cross_key = None
        self.cross_data = []
        self.cross_position = 0

    def load(self, settings):
        self.settings = settings
        self.drag = None
        self.hits = []
        self.ranges.clear()
        self.stat_cache.clear()
        self.cross_key = None
        if self.window:
            self.refresh_sources()

    def range_for(self, index):
        signal = self.v.data.signals[index]
        return (0., 1.) if signal.kind == "digital" else self.ranges.get(id(signal))

    def row_axis(self, index, rows):
        if index not in rows:
            return None
        bounds = self.range_for(index)
        if bounds is None:
            return None
        top = 43 + rows[index] * self.v.ROW
        digital = self.v.data.signals[index].kind == "digital"
        return bounds, top + (23 if digital else 20), top + (82 if digital else 83)

    def y_coord(self, index, value, rows):
        a = self.row_axis(index, rows)
        if a is None or not isinstance(value, (int, float)):
            return None
        (low, high), upper, lower = a
        if not low <= value <= high:
            return None
        if self.v.yscales.get(str(index), {}).get("scale") == "log":
            value, low, high = math.log(value), math.log(low), math.log(high)
        return lower + (upper-lower) * fraction(value, low, high)

    def y_value(self, index, canvas_y):
        rows = {index: row for row, index in enumerate(self.v.selected_indices())}
        a = self.row_axis(index, rows)
        if a:
            (low, high), upper, lower = a
            ratio = min(1., max(0., (lower - canvas_y) / (lower - upper)))
            if self.v.yscales.get(str(index), {}).get("scale") == "log":
                return math.exp((1-ratio)*math.log(low) + ratio*math.log(high))
            return (1-ratio) * low + ratio * high
        return None

    def add(self, index, axis, at=None):
        v = self.v
        signal = v.data.signals[index]
        if axis == "y" and signal.kind == "bus":
            return None
        if index not in v.selected:
            v.selected.add(index)
            v.filter_list()
            v.draw()
        if at is None:
            if axis == "x":
                at = v.axis_value(.5)
            else:
                bounds = self.range_for(index)
                if bounds is None:
                    return None
                at = bounds[0] / 2 + bounds[1] / 2
        markers = self.settings["markers"]
        names = {m["name"] for m in markers}
        n = 1
        while axis.upper() + str(n) in names:
            n += 1
        name = axis.upper() + str(n)
        markers.append(dict(name=name, signal=index, axis=axis, at=at))
        v.draw_cursors()
        if self.window:
            self.update_table()
            self.marker_table.selection_set(str(len(markers) - 1))
        return name

    def paint(self, indices, height):
        v, c = self.v, self.v.canvas
        self.hits = []
        rows = {i: row for row, i in enumerate(indices)}
        for n, marker in enumerate(self.settings["markers"]):
            name, axis, at, index = (marker[k] for k in ("name", "axis", "at", "signal"))
            color = PALETTE[n % len(PALETTE)]
            if axis == "x" and v.left <= at <= v.right:
                x = v.position(at)
                c.create_line(x, 36, x, height, fill=color, dash=(3, 4), tags="readouts")
                value = sample_value(v.data.signals[index], at, v.data.end)
                c.create_text(x + 3, 54 + 14 * (n % 3), text=f"{name}  {f(value)}",
                              fill=color, anchor="nw", tags="readouts")
                y = self.y_coord(index, value, rows)
                if y is not None:
                    c.create_oval(x-3, y-3, x+3, y+3, fill=color, outline="", tags="readouts")
                self.hits.append(("x", x, n))
            elif axis == "y":
                y = self.y_coord(index, at, rows)
                if y is not None:
                    xmax = v.GUTTER + v.width
                    c.create_line(v.GUTTER, y, xmax, y, fill=color, dash=(3, 4), tags="readouts")
                    c.create_text(xmax-4, y-3, text=f"{name}  {f(at)}", fill=color, anchor="se", tags="readouts")
                    self.hits.append(("y", y, n))
        self.schedule()

    def nearest(self, event):
        v = self.v
        if not v.GUTTER <= event.x <= v.GUTTER + v.width:
            return None
        y = v.canvas.canvasy(event.y)
        candidates = [(abs((event.x if axis == "x" else y) - coord), -n) for axis, coord, n in self.hits]
        if candidates:
            d, neg_n = min(candidates)
            if d <= 5:
                return -neg_n
        return None

    def move(self, event):
        if self.drag is None:
            return False
        m = self.settings["markers"][self.drag]
        if m["axis"] == "x":
            at = self.v.to_time(event.x)
            times = self.v.data.signals[m["signal"]].time
            if self.v.snap.get() and times:
                i = bisect_left(times, at)
                at = min(times[max(0, i-1):i+1], key=lambda t: abs(t-at))
        else:
            at = self.y_value(m["signal"], self.v.canvas.canvasy(event.y))
        if at is not None:
            m["at"] = at
            self.v.draw_cursors()
        return True

    def open(self):
        if self.window:
            self.window.lift()
            return
        win = self.window = tk.Toplevel(self.v.root)
        win.title("游标与监测器")
        win.geometry("900x520")
        top = ttk.Frame(win, padding=7)
        top.pack(fill="x")
        self.source = ttk.Combobox(top, state="readonly", width=25)
        self.source.pack(side="left")
        for text, fn in (("+ 纵向游标", lambda: self.add(self.source.current(), "x")),
                         ("+ 水平游标", lambda: self.add_from_box("y")),
                         ("+ 区间监测", self.add_stat)):
            ttk.Button(top, text=text, command=fn).pack(side="left", padx=3)
        self.marker_table = self.table(win, ("游标", "方向", "关联信号", "X", "Y", "dY/dX", "dX/dY"), 6)
        self.marker_table.bind("<<TreeviewSelect>>", lambda e: self.schedule())
        actions = ttk.Frame(win, padding=5)
        actions.pack(fill="x")
        for text, fn in (("重命名", self.rename), ("指定坐标", self.set_coordinate), ("移除游标", self.remove),
                         ("上一交点 → A", lambda: self.jump(-1)), ("下一交点 → A", lambda: self.jump(1))):
            ttk.Button(actions, text=text, command=fn).pack(side="left", padx=2)
        self.cross_label = ttk.Label(win, padding=(10, 3))
        self.cross_label.pack(fill="x")
        bar = ttk.Frame(win, padding=5)
        bar.pack(fill="x")
        ttk.Label(bar, text="统计区间").pack(side="left")
        self.interval = tk.StringVar(win)
        for text, key in (("可见范围", "visible"), ("A/B 之间", "ab")):
            ttk.Radiobutton(bar, text=text, value=key, variable=self.interval,
                            command=self.set_interval).pack(side="left")
        ttk.Button(bar, text="移除监测", command=self.remove_stat).pack(side="left", padx=4)
        self.stats_table = self.table(win, ("信号", "最小", "最大", "加权均值", "RMS"), 4)
        self.refresh_sources()
        win.bind("<Destroy>", self.closed)
        self.update_table()

    @staticmethod
    def table(parent, headers, height):
        frame = ttk.Frame(parent, padding=(6, 0))
        frame.pack(fill="both", expand=True)
        table = ttk.Treeview(frame, columns=headers, show="headings", height=height, selectmode="browse")
        for col in headers:
            table.heading(col, text=col, anchor="w")
            table.column(col, width=105, minwidth=46)
        scroll = ttk.Scrollbar(frame, command=table.yview)
        table.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        table.pack(fill="both", expand=True)
        return table

    def closed(self, event):
        if event.widget == self.window:
            if self.pending:
                self.v.root.after_cancel(self.pending)
            self.window, self.pending = None, None

    def refresh_sources(self):
        if self.window:
            self.source.configure(values=[s.name for s in self.v.data.signals])
            self.source.current(next(iter(self.v.selected_indices()), 0))
            self.interval.set(self.settings["interval"])
            self.schedule()

    def add_from_box(self, axis):
        if self.add(self.source.current(), axis) is None:
            messagebox.showinfo("水平游标", "请选择在可见区间有数值的模拟信号或单比特信号。", parent=self.window)

    def add_stat(self):
        i = self.source.current()
        if self.v.data.signals[i].kind == "bus":
            messagebox.showinfo("区间监测", "请选择模拟信号或单比特信号。", parent=self.window)
        elif i not in self.settings["signals"]:
            self.settings["signals"].append(i)
            self.update_table()

    def set_interval(self):
        self.settings["interval"] = self.interval.get()
        self.update_table()

    def remove_stat(self):
        selected = self.stats_table.selection()
        if selected:
            self.settings["signals"].remove(int(selected[0]))
            self.update_table()

    def marker_index(self):
        selection = self.marker_table.selection()
        return int(selection[0]) if selection and int(selection[0]) < len(self.settings["markers"]) else None

    def rename(self):
        i = self.marker_index()
        if i is None:
            return
        marker = self.settings["markers"][i]
        name = simpledialog.askstring("命名游标", "游标名称", initialvalue=marker["name"], parent=self.window)
        if name is None:
            return
        name = name.strip()
        if not name or any(j != i and m["name"] == name for j, m in enumerate(self.settings["markers"])):
            messagebox.showerror("游标名称", "请输入唯一的非空名称。", parent=self.window)
            return
        marker["name"] = name
        self.v.draw_cursors()

    def set_coordinate(self):
        i = self.marker_index()
        if i is not None:
            m = self.settings["markers"][i]
            value = simpledialog.askfloat("坐标", m["axis"].upper(), initialvalue=m["at"], parent=self.window)
            if value is not None and math.isfinite(value):
                m["at"] = value
                self.v.draw_cursors()

    def remove(self):
        i = self.marker_index()
        if i is not None:
            self.settings["markers"].pop(i)
            self.v.draw_cursors()

    def schedule(self):
        if self.window and not self.pending:
            self.pending = self.v.root.after(60, self.update_table)

    @staticmethod
    def replace_rows(table, rows):
        remain = set(table.get_children())
        for key, data in rows:
            key = str(key)
            if key in remain:
                remain.remove(key)
                table.item(key, values=data)
            else:
                table.insert("", "end", iid=key, values=data)
        if remain:
            table.delete(*remain)

    def update_table(self):
        if self.pending:
            self.v.root.after_cancel(self.pending)
            self.pending = None
        if not self.window:
            return
        v = self.v
        left, right = max(v.left, v.data.start), min(v.right, v.data.end)
        i = self.marker_index()
        chosen = self.settings["markers"][i] if i is not None else None
        if chosen and chosen["axis"] == "y":
            key = (chosen["signal"], chosen["at"], left, right)
            if key != self.cross_key:
                self.cross_data = crossings(v.data.signals[key[0]], *key[1:]) if left <= right else []
                self.cross_key, self.cross_position = key, 0
            if self.cross_data:
                self.cross_label.configure(text=f"可见范围内 {len(self.cross_data)} 个交点 · "
                     f"第 {self.cross_position+1} 个，X = {f(self.cross_data[self.cross_position])} {v.data.unit}")
            else:
                self.cross_label.configure(text="可见范围内没有交点")
        else:
            self.cross_label.configure(text="选中水平游标可以查看交点，并将 A 移到相邻交点。")
        rows = []
        for j, m in enumerate(self.settings["markers"]):
            s = v.data.signals[m["signal"]]
            if m["axis"] == "x":
                x = m["at"]
                y = sample_value(s, x, v.data.end)
            else:
                x = self.cross_data[self.cross_position] if j == i and self.cross_data else None
                y = m["at"]
            derivative = slope(s, x) if x is not None else None
            inverse = 1 / derivative if derivative else None
            rows.append((j, (m["name"], m["axis"].upper(), s.name, f(x), f(y), f(derivative), f(inverse))))
        self.replace_rows(self.marker_table, rows)
        bounds = (left, right) if left <= right else None
        if self.settings["interval"] == "ab":
            if None in v.cursors:
                bounds = None
            else:
                a, b = sorted(v.cursors)
                bounds = (max(a, v.data.start), min(b, v.data.end))
                if bounds[0] > bounds[1]:
                    bounds = None
        cache, rows = {}, []
        for i in self.settings["signals"]:
            key = (i, bounds)
            result = self.stat_cache.get(key)
            if result is None:
                result = interval_stats(v.data.signals[i], bounds)
            cache[key] = result
            rows.append((i, (v.data.signals[i].name, *map(f, result))))
        self.stat_cache = cache
        self.replace_rows(self.stats_table, rows)

    def jump(self, direction):
        self.update_table()
        i = self.marker_index()
        if i is None or self.settings["markers"][i]["axis"] != "y" or not self.cross_data:
            return
        # Start with the intersection after/before A and wrap at the boundary.
        anchor = self.v.cursors[0]
        if anchor is None:
            at = 0 if direction > 0 else len(self.cross_data) - 1
        elif direction > 0:
            at = bisect_right(self.cross_data, anchor) % len(self.cross_data)
        else:
            at = (bisect_left(self.cross_data, anchor) - 1) % len(self.cross_data)
        self.cross_position = at
        self.v.cursors[0] = self.cross_data[at]
        self.v.draw_cursors()
        self.update_table()
