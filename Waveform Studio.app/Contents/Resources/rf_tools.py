"""Complex-plane waveform views."""
import cmath
import math
import re
import tkinter as tk
from tkinter import messagebox, ttk

from touchstone_import import read_network


def open_rf(viewer):
    signals = viewer.data.signals
    imag = {s.name[:-5]: s for s in signals if s.name.endswith(" · Im")}
    pairs = {s.name[:-5]: (s, imag[s.name[:-5]]) for s in signals
             if s.name.endswith(" · Re") and s.name[:-5] in imag}
    if not pairs:
        messagebox.showinfo("复平面", "请先打开 Touchstone 文件或含实部、虚部通道的 AC 结果。", parent=viewer.root)
        return
    win = tk.Toplevel(viewer.root)
    win.title("Smith 圆图与极坐标")
    win.geometry("700x610")
    controls = ttk.Frame(win, padding=8)
    controls.pack(fill="x")
    channel = ttk.Combobox(controls, values=list(pairs), state="readonly", width=26)
    channel.current(0)
    channel.pack(side="left")
    mode = ttk.Combobox(controls, values=("极坐标", "Smith 圆图"), state="readonly", width=14)
    mode.current(0)
    mode.pack(side="left", padx=6)
    status = ttk.Label(win, padding=7)
    status.pack(side="bottom", fill="x")
    canvas = tk.Canvas(win, bg="#111b28", highlightthickness=0)
    canvas.pack(fill="both", expand=True)
    points = []

    def draw(event=None):
        canvas.delete("all")
        points.clear()
        name = channel.get()
        re_part, im_part = pairs[name]
        smith = mode.current() == 1
        diagonal = re.fullmatch(r"S\((\d+),\1\)", name)
        if smith and not diagonal:
            status.configure(text="Smith 圆图需要反射系数，请选择 S(1,1) 或其他对角 S 参数。")
            return
        if re_part.time != im_part.time:
            status.configure(text="实部与虚部需要相同的频率采样点。")
            return
        cx, cy = canvas.winfo_width()/2, canvas.winfo_height()/2
        samples = [complex(r, i) for r, i in zip(re_part.values, im_part.values)]
        bound = max((abs(z) for z in samples if math.isfinite(abs(z))), default=1)
        scale = max(1, min(cx, cy)-35) / max(1, bound)
        def xy(z):
            return cx + scale*z.real, cy - scale*z.imag
        def line(z1, z2, color):
            canvas.create_line(*xy(z1), *xy(z2), fill=color)
        def circle(z, radius):
            x, y = xy(z)
            r = radius*scale
            canvas.create_oval(x-r, y-r, x+r, y+r, outline="#456177")
        circle(0j, 1)
        line(-1, 1, "#537082")
        if smith:
            for r in (.2, .5, 1., 2., 5.):
                circle(r/(1+r), 1/(1+r))
            for x in (.2, .5, 1., 2., 5.):
                for sign in (-1, 1):
                    coords = []
                    for k in range(101):
                        resistance = math.tan(k/101*math.pi/2)
                        z = complex(resistance, sign*x)
                        coords.extend(xy((z-1)/(z+1)))
                    canvas.create_line(*coords, *xy(1), fill="#334b60")
        else:
            for degree in (30, 60, 90, 120, 150):
                end = cmath.rect(1, math.radians(degree))
                line(-end, end, "#334b60")
            for radius in (.25, .5, .75):
                circle(0j, radius)
        for z, label in ((1,"1"),(-1,"−1"),(1j,"+j"),(-1j,"−j")):
            x, y = xy(z)
            canvas.create_text(x, y-10, text=label, fill="#aabed1")
        segment = []
        def finish():
            if len(segment) >= 4:
                canvas.create_line(*segment, fill="#61e6c0", width=2)
            elif segment:
                x, y = segment
                canvas.create_oval(x-2,y-2,x+2,y+2,fill="#61e6c0",outline="")
            segment.clear()
        for i, z in enumerate(samples):
            if math.isfinite(abs(z)):
                x, y = xy(z)
                points.append((x, y, re_part.time[i], z))
                segment.extend((x,y))
            else:
                finish()
        finish()
        status.configure(text=f"{name} · {len(points)} 个频点 · 点击轨迹读取最近的样本")

    def inspect(event):
        if not points:
            return
        x, y, freq, z = min(points, key=lambda p: (p[0]-event.x)**2 + (p[1]-event.y)**2)
        canvas.delete("marker")
        canvas.create_oval(x-4,y-4,x+4,y+4,outline="#ffdc7a",width=2,tags="marker")
        label = f"{freq:.7g} Hz    Re {z.real:.6g}    Im {z.imag:.6g}    |值| {abs(z):.6g}"
        if mode.current() == 1:
            label += f"    Z/Z₀ {(1+z)/(1-z):.5g}" if z != 1 else "    Z/Z₀ ∞"
        status.configure(text=label)
    canvas.bind("<Configure>", draw)
    canvas.bind("<Button-1>", inspect)
    for box in (channel, mode):
        box.bind("<<ComboboxSelected>>", draw)
    return win
