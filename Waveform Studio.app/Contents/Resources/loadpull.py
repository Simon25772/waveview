"""Load-pull power and reflection contours from swept complex load measurements."""
import ast
from bisect import bisect_right
from collections import defaultdict
import cmath
import csv
from dataclasses import dataclass
import math

from formula_math import Wave,WaveFamily
from formula_harmonic import harmonic_value,lookup,named_source,order_vector
from sweep_charts import contours

CONTOUR_NAMES={"cPwrContour","reflectionContour","loadpull"}
CONTOUR_OPS={n.lower() for n in CONTOUR_NAMES}


@dataclass
class Measurements:
    rows: list
    columns: list
    gamma: list
    values: list


def grid_samples(records):
    if not all(math.isfinite(r) and math.isfinite(c) and cmath.isfinite(g) and math.isfinite(z)
               for r,c,g,z in records):
        raise ValueError("扫描坐标和测量值须为有限数")
    rows=sorted({r for r,c,_,_ in records});cols=sorted({c for r,c,_,_ in records})
    if len(rows)<2 or len(cols)<2:raise ValueError("等值线需要两个独立扫描坐标")
    table={(r,c):(g,z) for r,c,g,z in records}
    if len(table)!=len(records):raise ValueError("每个负载条件须有唯一的测量记录")
    if len(rows)*len(cols)>2_000_000:raise ValueError("扫描网格过大")
    gamma=[];values=[]
    for r in rows:
        g=[];z=[]
        for c in cols:
            point,value=table.get((r,c),(None,None))
            g.append(point);z.append(value)
        gamma.append(g);values.append(z)
    return Measurements(rows,cols,gamma,values)


def reflection(v,i,r):
    denominator=v+r*i
    if not denominator:raise ValueError("负载的入射波为零，无法计算反射系数")
    return (v-r*i)/denominator


def measured_grid(group,current,voltage,harmonic,load_i,load_v,r,op,modifier):
    dims=list(group[0].sweep_parameters)
    if len(dims)!=2:raise ValueError("需要两维独立的负载扫描")
    if r<=0 or not math.isfinite(r):raise ValueError("参考电阻须为正")
    records=[]
    for d in group:
        def at(name):return harmonic_value(d,lookup(d,name),harmonic)
        v,i=at(voltage),at(current)
        vg=at(load_v) if load_v!=voltage else v
        ig=at(load_i) if load_i!=current else i
        coordinate=reflection(vg,ig,r)
        if op=="reflectioncontour":z=abs(reflection(v,i,r))
        else:z=.5*(v*i.conjugate()).real
        if modifier=="mag":z=abs(z)
        elif modifier in ("db10","db20","dbm"):
            if z<=0:raise ValueError("测量值须为正才能转换为 dB")
            z=(20 if modifier=="db20" else 10)*math.log10(z)+(30 if modifier=="dbm" else 0)
        else:raise ValueError("支持 mag、db10、db20、dbm")
        if not cmath.isfinite(coordinate) or not math.isfinite(z):raise ValueError("负载数据含非有限值")
        records.append((*[d.sweep_parameters[k] for k in dims],coordinate,z))
    return grid_samples(records)


def scalar_grid(group,name):
    keys={k.lower().replace("_",""):k for k in group[0].sweep_parameters}
    if len(keys)!=2:raise ValueError("标量 PSS 网格需要两维扫描")
    rect=next(((keys[a],keys[b]) for a,b in (("gammareal","gammaimag"),("gammare","gammaim"),("gammar","gammai"))
               if a in keys and b in keys),None)
    polar=next(((keys[a],keys[b]) for a,b in (("gammamag","gammaphase"),("rho","theta")) if a in keys and b in keys),None)
    if not (rect or polar):raise ValueError("标量 PSS 网格需包含 gamma_real/gamma_imag 或 gamma_mag/gamma_phase 扫描参数")
    records=[]
    for d in group:
        a,b=(d.sweep_parameters[k] for k in (rect or polar))
        gamma=complex(a,b) if rect else cmath.rect(a,math.radians(b))
        values=lookup(d,name).values
        if len(values)!=1 or isinstance(values[0],complex) or not math.isfinite(values[0]):
            raise ValueError("每个 PSS 负载条件需要一个有限实数测量值")
        records.append((a,b,gamma,values[0]))
    return grid_samples(records)


def transform(grid,point):
    x,y=point
    j=min(max(0,bisect_right(grid.columns,x)-1),len(grid.columns)-2)
    i=min(max(0,bisect_right(grid.rows,y)-1),len(grid.rows)-2)
    fx=(x-grid.columns[j])/(grid.columns[j+1]-grid.columns[j])
    fy=(y-grid.rows[i])/(grid.rows[i+1]-grid.rows[i])
    terms=[(grid.gamma[i][j],1-max(fx,fy)),(grid.gamma[i+1][j+1],min(fx,fy))]
    side=grid.gamma[i][j+1] if fx>=fy else grid.gamma[i+1][j]
    terms.append((side,abs(fx-fy)))
    # Vertices on a valid cell's top/right edge can be indexed inside an adjacent
    # incomplete cell. Its missing vertices have zero barycentric weight.
    return sum(g*w for g,w in terms if w>0)


def chains(segments):
    """Join matching contour endpoints, retaining disjoint islands at each level."""
    neighbors=defaultdict(set)
    for a,b in segments:
        # Keys are in grid index units. Quantize only roundoff on shared edges.
        a=tuple(round(v,12) for v in a);b=tuple(round(v,12) for v in b)
        if a!=b:
            neighbors[a].add(b);neighbors[b].add(a)
    while neighbors:
        start=next((point for point,near in neighbors.items() if len(near)==1),next(iter(neighbors)))
        path=[start];point=start
        while point in neighbors:
            other=min(neighbors[point])
            neighbors[point].remove(other);neighbors[other].remove(point)
            for node in (point,other):
                if not neighbors[node]:del neighbors[node]
            path.append(other);point=other
            if point==start:break
        if len(path)>=2:yield path


def contour_paths(grid,minimum=None,maximum=None,count=8,close=False):
    z=[v for row in grid.values for v in row if v is not None]
    lo=min(z) if minimum is None else minimum;hi=max(z) if maximum is None else maximum
    if not 1<=count<=128 or int(count)!=count or not math.isfinite(hi) or not math.isfinite(lo) or hi<lo:
        raise ValueError("无效的等值范围或数量（1 至 128）")
    levels=[(lo+hi)/2] if count==1 or lo==hi else [lo+(hi-lo)*i/(int(count)-1) for i in range(int(count))]
    # Trace the topology in unit grid indices first; transfer the intersections to the
    # measured reflection plane using the same triangular interpolation as contours().
    indexed=Measurements(list(range(len(grid.rows))),list(range(len(grid.columns))),grid.gamma,grid.values)
    paths=[]
    for level in levels:
        for path in chains(contours(indexed.columns,indexed.rows,grid.values,level)):
            points=[transform(indexed,point) for point in path]
            if close and points[0]!=points[-1]:points.append(points[0])
            paths.append((level,points))
    if not paths:raise ValueError("没有跨越所选等值范围的有效网格单元")
    return paths


def path_family(paths):
    curves=[];labels=[]
    for i,(level,path) in enumerate(paths,1):
        distance=[0.]
        for a,b in zip(path,path[1:]):distance.append(distance[-1]+abs(b-a))
        labels.append(f"{level:.9g} · {i}");curves.append(Wave(distance,path,axis_unit="Γ 路径长度"))
    return WaveFamily(tuple(labels),curves)


def contour_call(op,node,ev,signals,d):
    from formula_dsp import number,options,choice
    if not node.args or node.keywords:raise ValueError("等值线方程需要位置参数")
    def argument(a):
        sig=named_source(a,signals)
        if sig:return sig.name
        if isinstance(a,ast.Constant) and isinstance(a.value,str):return a.value
        if isinstance(a,ast.Name):return a.id.lower()
        return ev(a)
    args=[argument(a) for a in node.args]
    src=named_source(node.args[0],signals)
    group=getattr(src,"sweep_family",None) or getattr(d,"sweep_family",None)
    if not group:raise ValueError("需要参数扫描波形")
    if op=="loadpull":
        name,hi,lo,n,close=options(args,[None,None,None,8,"off"],1)
        grid=scalar_grid(group,name)
    else:
        defaults=[None,None,None,None,None,None,None,8,50.,"off"]
        i,v,h,li,lv,hi,lo,n,r,close,*extra=options(args,defaults+(["mag"] if op=="cpwrcontour" else []),3)
        grid=measured_grid(group,i,v,order_vector(h),li or i,lv or v,number(r),op,extra[0] if extra else "mag")
    return path_family(contour_paths(grid,None if lo is None else number(lo),None if hi is None else number(hi),
                                     number(n),choice(close,("on","off",1,0)) in ("on",1)))


def export_paths(path, paths, unit):
    from workspace_io import write_text_atomically
    with write_text_atomically(path, encoding="utf-8-sig") as stream:
        out = csv.writer(stream)
        out.writerow(["level", "unit", "path", "point", "gamma_real", "gamma_imag"])
        for index, (level, points) in enumerate(paths, 1):
            out.writerows((level, unit, index, n, z.real, z.imag) for n, z in enumerate(points, 1))


def open_loadpull(viewer, data):
    import tkinter as tk
    from tkinter import filedialog, ttk
    from frequency_metrics import complex_pairs
    from sweep_charts import color_at

    win = tk.Toplevel(viewer.root)
    win.title("负载牵引等值线")
    win.geometry("860x680")
    group = getattr(data, "sweep_family", ())
    names = list(complex_pairs(data))
    names.extend(s.name for s in data.signals if s.kind == "complex" and s.name not in names)
    sources = [s.name for s in data.signals if len(s.values) == 1 and s.kind == "analog"]
    top = ttk.Frame(win, padding=8)
    top.pack(fill="x")
    power, reflection_mode, scalar_mode = "交付功率", "反射系数幅值", "标量 PSS"
    mode = tk.StringVar(win, power if names else scalar_mode)
    current = tk.StringVar(win, next((s for s in names if "sense" in s.lower() and s.startswith("i")),
                                     next((s for s in names if s.startswith("i")), "")))
    voltage = tk.StringVar(win, next((s for s in names if s.lower() == "v(out)"),
                                     next((s for s in names if s.startswith("v")), "")))
    scalar = tk.StringVar(win, next(iter(sources), ""))
    order, resistance = tk.StringVar(win, "1"), tk.StringVar(win, "50")
    unit = tk.StringVar(win, "W")
    low, high, count = tk.StringVar(win), tk.StringVar(win), tk.StringVar(win, "8")

    def control(row, col, label, variable, choices=None):
        ttk.Label(top, text=label).grid(row=row, column=2*col, sticky="w", padx=(6, 2), pady=3)
        if choices is None:
            widget = ttk.Entry(top, textvariable=variable, width=11)
        else:
            widget = ttk.Combobox(top, textvariable=variable, values=choices, width=15, state="readonly")
        widget.grid(row=row, column=2*col+1, sticky="ew", padx=(0, 4))
        return widget

    mode_input = control(0, 0, "测量", mode, (power, reflection_mode, scalar_mode))
    v_input = control(0, 1, "端电压", voltage, names)
    i_input = control(0, 2, "流入负载的电流", current, names)
    source_input = control(1, 0, "标量测量", scalar, sources)
    order_input = control(1, 1, "谐波索引", order)
    r_input = control(1, 2, "参考阻抗 (Ω)", resistance)
    control(2, 0, "下限（空为自动）", low)
    control(2, 1, "上限（空为自动）", high)
    control(2, 2, "等值数", count)
    unit_input = control(3, 0, "功率单位", unit, ("W", "dBm"))
    status = tk.StringVar(win)
    ttk.Label(win, textvariable=status, wraplength=810).pack(side="bottom", fill="x", padx=10, pady=4)
    bar = ttk.Frame(win, padding=(6, 2))
    bar.pack(side="bottom", fill="x")
    canvas = tk.Canvas(win, background="#101d2a", highlightthickness=0, width=800, height=380)
    canvas.pack(fill="both", expand=True, padx=8, pady=4)
    measured, paths, z_unit = None, [], ""

    def draw(event=None):
        canvas.delete("all")
        if measured is None or not paths:
            return
        width, height = canvas.winfo_width(), canvas.winfo_height()
        if min(width, height) < 65:
            return
        points = [g for row in measured.gamma for g in row if g is not None]
        extent = max(1., max(max(abs(g.real), abs(g.imag)) for g in points)) * 1.07
        radius = max(8., min((width-150) / 2, (height-32) / 2) / extent)
        ox, oy = (width-115)/2, height/2
        def xy(g):
            return ox+g.real*radius, oy-g.imag*radius
        canvas.create_oval(ox-radius, oy-radius, ox+radius, oy+radius, outline="#899bae")
        canvas.create_line(*xy(-extent), *xy(extent), fill="#4c6273")
        canvas.create_line(*xy(-extent*1j), *xy(extent*1j), fill="#4c6273")
        for label, z, anchor in (("Re Γ",extent,"se"), ("Im Γ",extent*1j,"nw")):
            canvas.create_text(*xy(z),text=label,anchor=anchor,fill="#c2d3df")
        for g in points:
            x, y = xy(g)
            canvas.create_oval(x-2, y-2, x+2, y+2, outline="", fill="#b2c1cd", tags="sample")
        levels = sorted({level for level, path in paths})
        colors = {lev: color_at(j / max(1, len(levels)-1)) for j, lev in enumerate(levels)}
        for level, path in paths:
            coordinates = [coord for g in path for coord in xy(g)]
            canvas.create_line(*coordinates, fill=colors[level], width=2, tags="contour")
        stride = max(1, math.ceil(len(levels)/max(1, (height-32)//18)))
        for j, level in enumerate(levels[::stride]):
            x, y = width-123, 18+j*18
            canvas.create_line(x, y, x+15, y, fill=colors[level], width=2)
            canvas.create_text(x+20, y, text=f"{level:.5g} {z_unit}", fill="#d9e4eb", anchor="w")

    def calculate():
        nonlocal measured, paths, z_unit
        measured, paths = None, []
        try:
            if len(group) < 4:
                raise ValueError("请选择包含二维负载参数扫描的数据。")
            if mode.get() == scalar_mode:
                measured = scalar_grid(group, scalar.get())
                z_unit = ""
            else:
                is_power = mode.get() == power
                op = "cpwrcontour" if is_power else "reflectioncontour"
                modifier = "dbm" if is_power and unit.get() == "dBm" else "mag"
                z_unit = unit.get() if is_power else "|Γ|"
                measured = measured_grid(group, current.get(), voltage.get(), order_vector(order.get()),
                                         current.get(), voltage.get(), float(resistance.get()), op, modifier)
            paths = contour_paths(measured, float(low.get()) if low.get().strip() else None,
                                  float(high.get()) if high.get().strip() else None, int(count.get()))
            status.set(f"{len(group)} 个负载条件，{len(paths)} 条路径。圆周对应 |Γ| = 1，灰点为实测位置。")
        except (ValueError, ArithmeticError) as exc:
            status.set(str(exc))
        draw()
        return bool(paths)

    def configure(event=None):
        is_scalar = mode.get() == scalar_mode
        for widget in (v_input, i_input):
            widget.configure(state="disabled" if is_scalar else "readonly")
        for widget in (order_input, r_input):
            widget.configure(state="disabled" if is_scalar else "normal")
        source_input.configure(state="readonly" if is_scalar else "disabled")
        unit_input.configure(state="readonly" if mode.get() == power else "disabled")
        calculate()

    def save():
        if calculate():
            path = filedialog.asksaveasfilename(parent=win, defaultextension=".csv", filetypes=[("CSV", "*.csv")])
            if path:
                try:
                    export_paths(path, paths, z_unit)
                except OSError as exc:
                    status.set(str(exc))

    ttk.Button(bar, text="计算", command=calculate).pack(side="left", padx=3)
    ttk.Button(bar, text="导出 CSV…", command=save).pack(side="left", padx=3)
    canvas.bind("<Configure>", draw)
    mode_input.bind("<<ComboboxSelected>>", configure)
    configure()
    return win
