"""Y-axis configuration and clipping for analog waveform panels."""

import math
import tkinter as tk
from tkinter import messagebox, ttk


def valid_axes(axes, signals):
    if not isinstance(axes, dict):
        return False
    for key, axis in axes.items():
        if (not isinstance(key, str) or not key.isdecimal() or len(key) > 20 or
            str(int(key)) != key or int(key) >= len(signals) or signals[int(key)].kind != "analog" or
            not isinstance(axis, dict) or axis.get("scale") not in ("linear", "log")):
            return False
        limits = axis.get("limits")
        if limits is not None:
            if (not isinstance(limits, list) or len(limits) != 2 or
                not all(type(x) in (int, float) and math.isfinite(x) for x in limits) or
                limits[0] >= limits[1]):
                return False
            if axis["scale"] == "log" and (limits[0] <= 0 or math.log(limits[0]) == math.log(limits[1])):
                return False
    return True


def fraction(value, low, high):
    """Return the position between ordered or reversed finite endpoints."""
    span = high - low
    if span == 0.:
        return .5
    if math.isfinite(span):
        return (value - low) / span
    return (value/2 - low/2) / (high/2 - low/2)


def draw_clipped(viewer, samples, low, high, logarithmic, top, color):
    """Clip each segment to the Y range; preserve entries, exits and gaps."""
    if logarithmic:
        low, high = math.log(low), math.log(high)
    path = []
    previous = None

    def project(x, y):
        return x, top + 83 - 63 * fraction(y, low, high)

    def finish():
        if path:
            viewer.plot_points(path, color)
            path.clear()

    for pair in samples:
        if pair is None:
            finish()
            previous = None
            continue
        x, y = pair
        if logarithmic:
            if y <= 0:
                finish()
                previous = None
                continue
            y = math.log(y)
        if previous is None:
            if low <= y <= high:
                path.extend(project(x, y))
            previous = (x, y)
            continue
        x0, y0 = previous
        previous = (x, y)
        if max(y, y0) < low or min(y, y0) > high:
            finish()
            continue
        clipped_y0 = max(low, min(high, y0))
        clipped_y1 = max(low, min(high, y))
        x1 = x0 + (x-x0) * fraction(clipped_y0, y0, y) if y0 != clipped_y0 else x0
        x2 = x0 + (x-x0) * fraction(clipped_y1, y0, y) if y != clipped_y1 else x
        if not path:
            path.extend(project(x1, clipped_y0))
        path.extend(project(x2, clipped_y1))
        if clipped_y1 != y:
            finish()
    finish()


def open_axis(viewer, first=None):
    indices = [i for i, s in enumerate(viewer.data.signals) if s.kind == "analog"]
    if not indices:
        messagebox.showinfo("纵轴设置", "当前数据集没有模拟信号。", parent=viewer.root)
        return
    win = tk.Toplevel(viewer.root)
    win.title("模拟信号纵轴")
    win.transient(viewer.root)
    win.resizable(False, False)
    frame = ttk.Frame(win, padding=12)
    frame.pack(fill="both", expand=True)
    ttk.Label(frame, text="轨道").grid(row=0, column=0, sticky="w")
    chosen = ttk.Combobox(frame, state="readonly", width=32,
                          values=[viewer.data.signals[i].name for i in indices])
    chosen.grid(row=0, column=1, columnspan=2, sticky="ew", pady=3)
    initial = first if first in indices else next((i for i in viewer.selected_indices() if i in indices), indices[0])
    chosen.current(indices.index(initial))
    scale = tk.StringVar(win)
    automatic = tk.BooleanVar(win)
    low, high = tk.StringVar(win), tk.StringVar(win)

    def enable():
        for entry in entries:
            entry.configure(state="disabled" if automatic.get() else "normal")

    for col, (label, value) in enumerate((("线性", "linear"), ("对数", "log"))):
        ttk.Radiobutton(frame, text=label, variable=scale, value=value).grid(row=1,column=col+1,sticky="w")
    ttk.Checkbutton(frame, text="随可见数据自动定界", variable=automatic,
                    command=enable).grid(row=2,column=1,columnspan=2,sticky="w",pady=3)
    entries = []
    for row, label, variable in ((3, "下限", low), (4, "上限", high)):
        ttk.Label(frame, text=label).grid(row=row,column=0,sticky="w")
        entry = ttk.Entry(frame, textvariable=variable)
        entry.grid(row=row,column=1,columnspan=2,sticky="ew")
        entries.append(entry)
    data = viewer.data

    def sync(event=None):
        index = indices[chosen.current()]
        settings = viewer.yscales.get(str(index), {})
        scale.set(settings.get("scale", "linear"))
        limits = settings.get("limits")
        automatic.set(limits is None)
        limits = limits or viewer.monitors.range_for(index) or (0, 1)
        low.set(f"{limits[0]:.12g}")
        high.set(f"{limits[1]:.12g}")
        enable()

    def apply():
        if data is not viewer.data:
            win.destroy()
            return
        key = str(indices[chosen.current()])
        try:
            axis = {"scale": scale.get(), "limits": None if automatic.get() else [float(low.get()), float(high.get())]}
            if not valid_axes({key: axis}, data.signals):
                raise ValueError()
        except ValueError:
            messagebox.showerror("纵轴设置", "请输入递增的有限范围；对数纵轴需要两个正值。", parent=win)
            return
        if axis == {"scale": "linear", "limits": None}:
            viewer.yscales.pop(key, None)
        else:
            viewer.yscales[key] = axis
        viewer.draw()
        win.destroy()

    chosen.bind("<<ComboboxSelected>>", sync)
    sync()
    ttk.Button(frame, text="应用", command=apply).grid(row=5,column=2,sticky="e",pady=(7,0))
    win.bind("<Return>", lambda e: apply())
    return win
