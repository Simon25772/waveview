"""Waterfall, surface and contour views of one signal across numeric sweep runs."""

from bisect import bisect_left, bisect_right
from dataclasses import dataclass
import math
import tkinter as tk
from tkinter import messagebox, simpledialog, ttk

from comparison import sample_value
from amplitude_axis import fraction


RUN_INDEX = "数据集序号"
MODES = ("瀑布图", "三维曲面", "等高线")
GRID = "#3f5367"
TEXT = "#c3d1de"
COLORS = ("#698bff", "#55c3ed", "#66dfbb", "#f1d475", "#f39c71")
UNITS = {"s": ("time", 1.), "ms": ("time", 1e-3), "us": ("time", 1e-6),
         "ns": ("time", 1e-9), "ps": ("time", 1e-12), "fs": ("time", 1e-15),
         "hz": ("freq", 1.), "khz": ("freq", 1e3), "mhz": ("freq", 1e6), "ghz": ("freq", 1e9)}


def factor_between(source, target):
    if source == target:
        return 1.
    a = UNITS.get(source.lower().replace("µ", "u"))
    b = UNITS.get(target.lower().replace("µ", "u"))
    if a and b and a[0] == b[0]:
        return a[1] / b[1]
    return None


@dataclass
class SweepGrid:
    axis: list
    parameters: list
    values: list
    bounds: tuple
    resampled: bool


def build_grid(traces, resolution):
    """Interpolate on a shared axis inside the common support of all runs.

    Each input is (outer parameter, analog signal, inner-axis unit factor).
    Irregular coordinates are retained when they fit the display resolution.
    """
    ordered = sorted(traces, key=lambda item: item[0])
    if len(ordered) < 2:
        raise ValueError("请选择至少两个具有同名模拟信号的数据集。")
    params = [p for p, _, _ in ordered]
    if not all(map(math.isfinite, params)) or len(set(params)) != len(params):
        raise ValueError("外层扫描坐标须为互不相同的有限数值。可选择固定参数切片或重新选择数据集。")
    if any(not s.time for _, s, _ in ordered):
        raise ValueError("存在没有采样点的信号。")
    low = max(s.time[0] * scale for _, s, scale in ordered)
    high = min(s.time[-1] * scale for _, s, scale in ordered)
    if not math.isfinite(low) or not math.isfinite(high) or low >= high:
        raise ValueError("选中的信号没有共同的横轴区间。")
    if resolution < 2:
        raise ValueError("横轴至少需要两个显示采样点。")
    limit = min(resolution, max(4, 16000 // len(ordered)))
    coords = {low, high}
    resampled = False
    for _, signal, scale in ordered:
        i = bisect_left(signal.time, low / scale)
        end = bisect_right(signal.time, high / scale)
        while i < end:
            coords.add(min(high, max(low, signal.time[i] * scale)))
            if len(coords) > limit:
                resampled = True
                break
            i += 1
        if resampled:
            break
    axis = sorted(coords)
    if resampled:
        axis = [low * (1 - i/(limit-1)) + high * (i/(limit-1)) for i in range(limit)]
    rows = []
    vmin, vmax = math.inf, -math.inf
    for _, signal, scale in ordered:
        values = []
        for x in axis:
            at = min(signal.time[-1], max(signal.time[0], x/scale))
            val = sample_value(signal, at, signal.time[-1])
            values.append(val)
        # A resampled segment may straddle NaNs missing from the display grid.
        if resampled:
            first = bisect_left(signal.time, low / scale)
            last = bisect_right(signal.time, high / scale)
            for k in range(first, last):
                if not math.isfinite(signal.values[k]):
                    col = min(len(axis)-1, bisect_left(axis, signal.time[k] * scale))
                    values[col] = None
        for value in values:
            if value is not None:
                vmin, vmax = min(vmin, value), max(vmax, value)
        rows.append(values)
    if vmin > vmax:
        raise ValueError("共同区间没有有限的幅值数据。")
    return SweepGrid(axis, params, rows, (vmin, vmax), resampled)


def contours(xs, ys, values, level):
    """Piecewise-linear isolines on two triangles per valid sample cell."""
    for row in range(len(ys)-1):
        for col in range(len(xs)-1):
            a, b = values[row][col:col+2]
            c, d = values[row+1][col:col+2]
            if None in (a,b,c,d):
                continue
            if level < min(a,b,c,d) or level > max(a,b,c,d):
                continue
            v = ((xs[col],ys[row],a),(xs[col+1],ys[row],b),
                 (xs[col],ys[row+1],c),(xs[col+1],ys[row+1],d))
            for indices in ((0,1,3),(0,3,2)):
                edges = []
                for start, stop in zip(indices, indices[1:] + indices[:1]):
                    x1, y1, z1 = v[start]
                    x2, y2, z2 = v[stop]
                    if (z1 < level <= z2) or (z2 < level <= z1):
                        weight = fraction(level, z1, z2)
                        edges.append((x1*(1-weight)+x2*weight, y1*(1-weight)+y2*weight))
                if len(edges) == 2 and edges[0] != edges[1]:
                    yield edges[0], edges[1]


def color_at(weight):
    weight = min(1., max(0., weight)) * (len(COLORS)-1)
    i = min(int(weight), len(COLORS)-2)
    a, b = COLORS[i][1:], COLORS[i+1][1:]
    return "#" + "".join(f"{round(int(a[j:j+2],16)*(1-(weight-i))+int(b[j:j+2],16)*(weight-i)):02x}"
                         for j in (0, 2, 4))


class SweepChart:
    def __init__(self, viewer):
        self.runs = list(viewer.runs)
        self.dataset = viewer.data
        self.unit = self.dataset.unit
        self.window = win = tk.Toplevel(viewer.root)
        win.title("多维扫描图")
        win.geometry("1020x650")
        win.minsize(840, 480)
        controls = ttk.Frame(win, padding=6)
        controls.pack(fill="x")
        self.channels = [(i, s) for i,s in enumerate(self.dataset.signals) if s.kind == "analog"]
        self.channel = self.combo(controls, "信号", [s.name for _,s in self.channels], 18, self.update_sources)
        selected = set(viewer.selected_indices())
        first = next((j for j,(i,_) in enumerate(self.channels) if i in selected), 0)
        self.channel.current(first)
        self.mode = self.combo(controls, "图形", MODES, 10, self.draw)
        self.parameter = self.combo(controls, "外层坐标", [RUN_INDEX], 14, self.update_slices)
        self.slice = self.combo(controls, "固定其它参数", ["全部"], 17, self.show_runs)
        self.status = ttk.Label(win, padding=7)
        self.status.pack(side="bottom", fill="x")
        split = ttk.Panedwindow(win, orient="horizontal")
        split.pack(fill="both", expand=True)
        side = ttk.Frame(split, padding=4)
        split.add(side, weight=0)
        ttk.Label(side, text="参与绘图的数据集（可多选）").pack(anchor="w")
        box = ttk.Frame(side)
        box.pack(fill="both", expand=True)
        self.list = ttk.Treeview(box, columns=("param",), selectmode="extended", height=8)
        self.list.heading("#0", text="数据集",anchor="w")
        self.list.column("#0", width=155, minwidth=60)
        self.list.heading("param", text="坐标",anchor="w")
        self.list.column("param", width=70,minwidth=45)
        scroll = ttk.Scrollbar(box, command=self.list.yview)
        self.list.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.list.pack(fill="both",expand=True)
        self.list.bind("<<TreeviewSelect>>", self.recalculate)
        self.list.bind("<Double-Button-1>", lambda e: self.edit_parameter())
        ttk.Button(side, text="设置所选运行的参数…", command=self.edit_parameter).pack(fill="x", pady=4)
        self.canvas = tk.Canvas(split, bg="#111b28", highlightthickness=0)
        split.add(self.canvas, weight=1)
        self.canvas.bind("<Configure>", self.draw)
        self.canvas.bind("<ButtonPress-1>", self.press)
        self.canvas.bind("<B1-Motion>", self.rotate)
        self.canvas.bind("<ButtonRelease-1>", self.release)
        self.angle = .55
        self.drag = None
        self.grid = None
        self.message = ""
        self.pending = None
        self.points = []
        self.update_sources()

    @staticmethod
    def combo(parent, label, items, width, callback):
        ttk.Label(parent, text=label).pack(side="left", padx=(5, 1))
        box = ttk.Combobox(parent, values=items, width=width, state="readonly")
        box.pack(side="left", padx=1)
        box.current(0)
        box.bind("<<ComboboxSelected>>", callback)
        return box

    def update_sources(self, event=None):
        reference_index, reference = self.channels[self.channel.current()]
        occurrence = sum(s.name == reference.name and s.kind == "analog"
                         for s in self.dataset.signals[:reference_index])
        self.sources = {}
        names = set()
        for run, (_, data, _) in enumerate(self.runs):
            scale = factor_between(data.unit, self.unit)
            if scale is None:
                continue
            matching = [s for s in data.signals if s.name == reference.name and s.kind == "analog"]
            if len(matching) > occurrence:
                self.sources[run] = (matching[occurrence], scale)
                names.update(data.sweep_parameters)
        opts = [RUN_INDEX, *sorted(names)]
        old = self.parameter.get()
        self.parameter.configure(values=opts)
        self.parameter.current(opts.index(old) if old in names else int(bool(names)))
        self.update_slices()

    def fixed(self, run, name):
        return tuple(sorted((k,v) for k,v in self.runs[run][1].sweep_parameters.items() if k != name))

    def update_slices(self, event=None):
        param = self.parameter.get()
        opts = [] if param == RUN_INDEX else sorted({self.fixed(i, param) for i in self.sources})
        self.fixed_values = [None] + [item for item in opts if item]
        labels = ["全部"] + [", ".join(f"{k}={v:g}" for k,v in part) for part in self.fixed_values[1:]]
        self.slice.configure(values=labels)
        self.slice.current(1 if len(labels) > 1 else 0)
        self.show_runs()

    def show_runs(self, event=None):
        self.list.delete(*self.list.get_children())
        fixed = self.fixed_values[self.slice.current()]
        selected = []
        param = self.parameter.get()
        for i in self.sources:
            if fixed is not None and self.fixed(i, param) != fixed:
                continue
            name, data, _ = self.runs[i]
            value = i + 1 if param == RUN_INDEX else data.sweep_parameters.get(param)
            self.list.insert("", "end", iid=str(i), text=name, values=("—" if value is None else f"{value:.12g}",))
            if value is not None:
                selected.append(str(i))
        self.list.selection_set(selected)
        self.recalculate()

    def edit_parameter(self):
        runs = [int(i) for i in self.list.selection()]
        if not runs:
            return
        name = self.parameter.get()
        if name == RUN_INDEX:
            name = simpledialog.askstring("扫描参数", "外层参数名称（可带单位）", parent=self.window)
            if not name or not name.strip():
                return
            name = name.strip()
            if name == RUN_INDEX:
                return
        params = [self.runs[i][1].sweep_parameters.get(name) for i in runs]
        name_list = "\n".join(f"{j+1}. {self.runs[i][0]}" for j,i in enumerate(runs[:10]))
        if len(runs)>10:
            name_list += f"\n… 共 {len(runs)} 项"
        text = simpledialog.askstring("扫描参数", f"{name_list}\n按上述顺序输入 {name} 数值，以空格分隔",
                    initialvalue=" ".join("" if p is None else f"{p:.12g}" for p in params), parent=self.window)
        if text is None:
            return
        try:
            vals = [float(word) for word in text.replace(",", " ").split()]
            if len(vals) != len(runs) or not all(map(math.isfinite, vals)):
                raise ValueError()
        except ValueError:
            messagebox.showerror("扫描参数", "每个所选数据集需要一个有限数值。", parent=self.window)
            return
        for i, value in zip(runs, vals):
            self.runs[i][1].sweep_parameters[name] = value
        self.update_sources()
        self.parameter.set(name)
        self.update_slices()

    def recalculate(self, event=None):
        if self.pending is None:
            self.pending = self.window.after_idle(self.prepare)

    def prepare(self):
        self.pending = None
        param = self.parameter.get()
        try:
            traces = []
            for key in self.list.selection():
                i = int(key)
                value = i+1 if param == RUN_INDEX else self.runs[i][1].sweep_parameters.get(param)
                if value is None:
                    raise ValueError("请双击数据集设置缺失的参数值，或取消选择该行。")
                signal, scale = self.sources[i]
                traces.append((value,signal,scale))
            self.grid = build_grid(traces, 160)
            self.message = ""
        except ValueError as exc:
            self.grid = None
            self.message = str(exc)
        self.draw()

    def press(self, event):
        self.drag = (event.x, self.angle)

    def rotate(self, event):
        if self.mode.current() == 1 and self.drag:
            self.angle = self.drag[1] + .008 * (event.x-self.drag[0])
            self.draw()

    def release(self, event):
        if self.drag and abs(event.x-self.drag[0]) < 4 and self.points:
            x,y,col,row = min(self.points,key=lambda p: math.hypot(event.x-p[0],event.y-p[1]))
            g = self.grid
            self.canvas.delete("mark")
            self.canvas.create_oval(x-4,y-4,x+4,y+4,outline="#ffdd8e",width=2,tags="mark")
            self.status.configure(text=f"X = {g.axis[col]:.8g} {self.unit}    "
                f"{self.parameter.get()} = {g.parameters[row]:.8g}    {self.channel.get()} = {g.values[row][col]:.8g}")
        self.drag = None

    def draw(self, event=None):
        c, g = self.canvas, self.grid
        c.delete("all")
        self.points = []
        w, h = max(1,c.winfo_width()), max(1,c.winfo_height())
        if g is None:
            c.create_text(w/2,h/2,text=self.message,fill=TEXT,width=max(50,w-50))
            self.status.configure(text="")
            return
        xx = [fraction(x,g.axis[0],g.axis[-1]) for x in g.axis]
        yy = [fraction(p,g.parameters[0],g.parameters[-1]) for p in g.parameters]
        zz = [[fraction(z,*g.bounds) if z is not None else None for z in line] for line in g.values]
        left, right, upper, bottom = 75,max(80,w-55),35,max(45,h-54)
        mode = self.mode.current()
        if mode == 1:
            self.surface(xx, yy, zz, (left,right,upper,bottom))
        else:
            xp = [left+x*(right-left) for x in xx]
            yp = [bottom-y*(bottom-upper) for y in yy]
            if mode == 2:
                for k in range(1,10):
                    value = g.bounds[0]*(1-k/10) + g.bounds[1]*k/10
                    color = color_at(k/10)
                    for a,b in contours(xp,yp,g.values,value):
                        c.create_line(*a,*b,fill=color,width=1.4)
                    y = upper+(bottom-upper)*(1-k/10)
                    c.create_text(right+5,y,anchor="w",text=f"{value:.3g}",fill=color)
                self.points = [(xp[j],yp[i],j,i) for i,line in enumerate(zz)
                               for j,z in enumerate(line) if z is not None]
            else:
                for i,line in enumerate(zz):
                    coords = []
                    base = bottom - yy[i]*(bottom-upper)*.68
                    color = color_at(yy[i])
                    for j,z in enumerate(line):
                        if z is None:
                            self.line(coords,color)
                            coords = []
                            continue
                        y = base-z*(bottom-upper)*.32
                        coords.extend((xp[j],y))
                        self.points.append((xp[j],y,j,i))
                    self.line(coords,color)
                    yp[i] = base
            for i in self.ticks(len(yy),6):
                c.create_text(left-6,yp[i],text=f"{g.parameters[i]:.4g}",anchor="e",fill=TEXT)
            for j in self.ticks(len(xx),5):
                c.create_text(xp[j],bottom+12,text=f"{g.axis[j]:.4g}",fill=TEXT)
            c.create_line(left,upper,left,bottom,right,bottom,fill=GRID)
            c.create_text((left+right)/2,h-14,text=f"X ({self.unit})",fill=TEXT)
            c.create_text(8,12,anchor="w",text=self.parameter.get(),fill=TEXT)
        kind = "均匀重采样" if g.resampled else "原始横轴并集"
        self.status.configure(text=f"{len(yy)} 组 × {len(xx)} 个横坐标 · {kind} · "
             f"幅值 {g.bounds[0]:.5g} 至 {g.bounds[1]:.5g} · 点击读数" + (" · 拖动旋转" if mode == 1 else ""))

    @staticmethod
    def ticks(count, limit):
        return sorted({round(i*(count-1)/(limit-1)) for i in range(limit)})

    def line(self, coords, color):
        if len(coords)>=4:
            self.canvas.create_line(coords,fill=color,width=1.6)
        elif coords:
            x,y=coords
            self.canvas.create_oval(x-2,y-2,x+2,y+2,fill=color,outline="")

    def surface(self, xs, ys, zs, bounds):
        left,right,top,bottom = bounds
        cosine, sine = math.cos(self.angle), math.sin(self.angle)
        def project(x,y,z):
            x -= .5
            y -= .5
            u, depth = x*cosine+y*sine, -x*sine+y*cosine
            return ((left+right)/2 + u*(right-left)*.68,
                    bottom - (.24 + depth*.24 + z*.55)*(bottom-top), depth)
        cells = []
        points = []
        for i,y in enumerate(ys):
            line = []
            for j,x in enumerate(xs):
                z = zs[i][j]
                p = None if z is None else project(x,y,z)
                line.append(p)
                if p is not None:
                    self.points.append((p[0],p[1],j,i))
            points.append(line)
        for i in range(len(ys)-1):
            for j in range(len(xs)-1):
                corners = [points[r][s] for r,s in ((i,j),(i,j+1),(i+1,j+1),(i+1,j))]
                if None not in corners:
                    depth = sum(p[2] for p in corners)/4
                    color = color_at(sum((zs[i][j],zs[i][j+1],zs[i+1][j],zs[i+1][j+1]))/4)
                    cells.append((depth,[c for p in corners for c in p[:2]],color))
        for _, coords, color in sorted(cells, key=lambda cell: -cell[0]):
            self.canvas.create_polygon(coords,fill=color,outline="#263a4c",width=.5)
        for axis, end, label in (("X",(1,0,0),f"X ({self.unit})"),
                                 ("P",(0,1,0),self.parameter.get()),
                                 ("Z",(0,0,1),self.channel.get())):
            origin = project(0,0,0)[:2]
            dest = project(*end)[:2]
            self.canvas.create_line(*origin,*dest,fill=TEXT,arrow="last")
            self.canvas.create_text(*dest,text=label,anchor="s",fill=TEXT)
            values = self.grid.axis if axis=="X" else self.grid.parameters if axis=="P" else self.grid.bounds
            self.canvas.create_text(*dest,text=f"{values[-1]:.4g}",anchor="n",fill=TEXT)


def open_sweeps(viewer):
    if not any(s.kind == "analog" for s in viewer.data.signals):
        messagebox.showinfo("多维扫描图", "请先选择一个含模拟信号的数据集。", parent=viewer.root)
        return
    return SweepChart(viewer)
