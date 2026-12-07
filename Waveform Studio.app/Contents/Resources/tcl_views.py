"""Tcl waveform display commands backed by interactive Tk charts."""
from array import array
from bisect import bisect_left, bisect_right
from dataclasses import dataclass, field, replace
import math
from pathlib import Path
import statistics
import tkinter as tk
from tkinter import messagebox, simpledialog, ttk

from amplitude_axis import draw_clipped
from chart_windows import ChartWindows
from chart_axes import DB_MODES, SCALE_NAMES, decibels, projected_bounds, axes, clipped_paths, display_bounds, parametric_series, special_series
from graph_measure import EXTRA, extended, versus_signals, delay_points
from power_measure import options_dict, settings_dialog
from graph_anchors import markers as draw_anchors, move as move_anchor, hit as hit_anchor
from analysis_tools import TIME_SCALE, clipped
from comparison import visible_analog
from complex_charts import MODES, PLANES, RF_METRICS, pair_for, projected, render_plane, rf_metric, plane_menu
from monitors import interval_stats
from panel_layouts import new_panel, unique_name
from plot_export import save_plot
from sample_storage import FloatColumn
from plot_notes import DrawingLayer, edit_panel, pick_x_signal, resolve_color

NULL = "NULL"
PALETTE = ((0, 255, 0), (255, 255, 0), (0, 255, 255), (255, 0, 0),
           (255, 0, 255), (170, 170, 255), (255, 165, 0), (189, 189, 189))
DASH = ((), (6, 3), (2, 3), (6, 3, 2, 3), (10, 4), (3, 2), (8, 3, 2, 3),
        (8, 3, 2, 3, 2, 3), (10, 3, 5, 3))
PREFIX = {"f":1e-15, "p":1e-12, "n":1e-9, "u":1e-6, "m":1e-3,
          "k":1e3, "M":1e6, "G":1e9, "T":1e12}
MEASURES = {"min":"Min", "max":"Max", "average":"Average", "mean":"Mean",
            "peak2peak":"P2P", "rms":"RMS", "stddev":"STD", "xatmax":"XMax", "xatmin":"XMin"}


def number(raw):
    raw = str(raw)
    suffix = raw[-1:]
    value = float(raw[:-1]) * PREFIX[suffix] if suffix in PREFIX else float(raw)
    if not math.isfinite(value):
        raise ValueError("坐标需要有限数值")
    return value


def eng(value):
    if value == 0:
        return "0"
    value = float(f"{value:.3g}")
    exponent = math.floor(math.log10(abs(value))/3)*3
    suffix = {-15:"f", -12:"p", -9:"n", -6:"u", -3:"m", 0:"", 3:"k", 6:"M", 9:"G", 12:"T"}.get(exponent)
    return f"{value:.3g}" if suffix is None else f"{value/10**exponent:.3g}{suffix}"


@dataclass
class View:
    name: str
    title: str = ""
    metadata: dict = field(default_factory=dict)
    panels: list = field(default_factory=list)
    canvas: object = None
    selected: str = ""
    next_color: int = 0
    focus: str = ""
    notes_layer: object = None
    page: object = None
    floating: object = None
    group: str = ""
    link_range: bool = True
    link_cursors: bool = True
    mode: str = "rowcolumn"


@dataclass
class Panel:
    view: str
    kind: str
    row: int
    col: int
    title: str = ""
    lines: list = field(default_factory=list)
    limits: dict = field(default_factory=dict)
    drawings: list = field(default_factory=list)
    labels: dict = field(default_factory=dict)
    alternate_xlabel: str = ""
    xline: object = None
    axis_options: dict = field(default_factory=dict)
    options: dict = field(default_factory=dict)
    link_enabled: bool = True


@dataclass
class Line:
    panel: str
    wave: str
    signal: object
    file: object
    scale: float
    rgb: tuple
    style: int = 0
    width: str = "thin"
    custom_color: bool = False
    color_index: int = 0
    points: bool = False
    highlighted: bool = False
    pair: object = None
    base: str = ""
    projection: str = ""
    sigtype: str = ""


@dataclass
class Marker:
    parent: str
    x: float
    slot: int | None = None


@dataclass
class Monitor:
    parent: str
    op: str
    region: str


@dataclass
class Measurement:
    line: str
    op: str
    options: tuple = ()
    reference: str | None = None


class ChartDrawing:
    def measure_text(self, l, op, bounds=None, options=(), reference=None):
        line = self.lines[l]
        s = line.signal
        if op in RF_METRICS:
            key=(l,op,options,len(s.time))
            if key not in self.cache:
                self.cache[key]=rf_metric(op,line,self.panels[line.panel],options,eng,number)
            return self.cache[key]
        if not s.time or s.kind == "bus":
            raise ValueError("测量需要带采样点的模拟或单比特波形")
        bounds = (s.time[0],s.time[-1]) if bounds is None else tuple(x/line.scale for x in bounds)
        cachekey = (l,op,bounds,len(s.time),options,reference,len(self.lines[reference].signal.time) if reference else 0)
        if cachekey in self.cache:
            return self.cache[cachekey]
        times, values = clipped(s,bounds)
        samples = [(t,y) for t,y in zip(times,values) if math.isfinite(y)]
        if not samples:
            raise ValueError("测量区间中没有有效数值")
        if op in EXTRA:
            text = extended(op,line,list(zip(times,values)),options,eng,number,self.lines.get(reference))
            self.cache[cachekey] = text
            return text
        if options:
            raise ValueError("此测量不接受附加选项")
        name = MEASURES[op]
        if op in ("xatmin","xatmax"):
            extreme = min if op=="xatmin" else max
            time,value = extreme(samples,key=lambda pair:pair[1])
            text = f"{name}: X:{eng(time*line.scale)} Y{op[3:].upper()}:{eng(value)}"
        else:
            ys = [y for t,y in samples]
            if op in ("average","rms"):
                result = interval_stats(s,bounds)[2 if op=="average" else 3]
                if result is None:
                    raise ValueError("测量需要非零的有效区间")
            elif op == "peak2peak":
                result = max(ys)-min(ys)
            elif op == "stddev":
                result = statistics.stdev(ys)
            else:
                result = {"min":min,"max":max,"mean":statistics.fmean}[op](ys)
            text = f"{name}: {'Stddev' if op=='stddev' else name}:{eng(result)}"
        self.cache[cachekey] = text
        return text

    def forget_readout(self,metric):
        key=metric.line
        options=metric.options
        for signature in tuple(self.cache):
            if len(signature)>=5 and signature[0:2]==(key,metric.op) and signature[4]==options:
                del self.cache[signature]

    def query(self, m):
        item = self.measures[m]
        return self.measure_text(item.line,item.op,options=item.options,reference=item.reference)

    def measure_commands(self, menu, p, line, x, y):
        from tkinter import messagebox
        def add(op,options):
            try:
                self.measure(line,op,options)
            except ValueError as exc:
                messagebox.showerror("图形测量",str(exc),parent=menu)
        line_ref=self.lines[line]
        if self.current_axis(p,line) and p in self.axis_maps:
            left_y=self.axis_maps[p][1]
            right_bounds=display_bounds(*self.limits(p,"y2"),False,lambda:1.)
            if left_y.pixel(y) is not None:
                ratio=(left_y.pixel(y)-left_y.first)/(left_y.last-left_y.first)
                y=right_bounds[0]+(right_bounds[1]-right_bounds[0])*ratio
        if line_ref.pair and self.panels[p].kind in ("polar","linear"):
            rf=(("最近频率","nyfreq"),("固有频率","naturalfreq"),("品质因数","quality"),("阻尼比","dampratio")) if self.panels[p].kind=="polar" else (("相位裕度","phase_m"),("增益裕度","gain_m"))
            for label,op in rf:
                opts=("-real",x,"-imag",y) if self.panels[p].kind=="polar" else ("-basedeg","-180")
                menu.add_command(label=label,command=lambda op=op,opts=opts:add(op,opts))
        if self.panels[p].kind in PLANES:
            return
        panel=self.panels[p]
        cartesian=panel.kind=="linear" and not panel.xline and not any(panel.axis_options.get(k) in DB_MODES for k in ("xaxis","yaxis"))
        if cartesian and line_ref.signal.kind=="analog":
            lo,hi=self.limits(p,"x")
            span=(hi-lo)/5
            for label,op,opts in (("两锚点距离","length",("-x1",x,"-x2",min(hi,x+span))),
                                  ("区间频率随时间","fvst",("-x1",max(lo,x-span),"-x2",min(hi,x+span),"-y",y)),
                                  ("交点抖动直方图","jitter",("-x",x,"-width",span,"-y",y)),
                                  ("1 dB 压缩点","p1db",("-x",x))):
                menu.add_command(label=label,command=lambda op=op,opts=opts:add(op,opts))
            menu.add_command(label="自定义增益压缩…",command=lambda:settings_dialog(menu,"dbcp",
                             lambda opts:self.measure(line,"dbcp",("-x",x,*opts))))
            for ref in panel.lines:
                if ref==line or self.lines[ref].signal.kind!="analog":
                    continue
                submenu=tk.Menu(menu,tearoff=False)
                for label,op,opts in (("边沿延迟","delay",("-x1",x,"-x2",x)),("同横坐标纵差","ydiff",("-x",x)),
                                      ("锚点距离","length",("-x1",x,"-x2",min(hi,x+span))),
                                      ("二阶截点","ipn",("-termorder","2","-x",x)),("三阶截点","ip3_sfdr",("-x",x))):
                    submenu.add_command(label=label,command=lambda op=op,opts=opts,r=ref:add(op,("-refline",r,*opts)))
                for label,op in (("指定阶数的截点…","ipn"),("无杂散动态范围…","ip3_sfdr")):
                    submenu.add_command(label=label,command=lambda op=op,r=ref:settings_dialog(menu,op,
                        lambda opts:self.measure(line,op,("-refline",r,"-x",x,*opts))))
                menu.add_cascade(label="参考 · "+self.lines[ref].signal.name,menu=submenu)
        for label,op in (("当前坐标","data"),("局部斜率","slope"),("阈值频率","freq"),("脉宽","width"),
                         ("占空比","duty"),("下过冲","undershoot"),("上过冲","overshoot"),
                         ("低通截止","lowpass"),("高通截止","highpass"),("通带带宽","bandpass"),("阻带带宽","stopband"),("稳定时间","settletime"),
                         ("上升时间","risefall"),("压摆率","slewrate"),("峰峰值","peak2peak"),
                         ("有效值","rms"),("交流有效值","acrms"),("均值与范围","yrange")):
            if (self.panels[p].xline is not None or self.panels[p].kind in ("eyediag","histogram") or
                    any(self.panels[p].axis_options.get(k) in DB_MODES for k in ("xaxis","yaxis"))) and op not in ("peak2peak","rms","acrms","yrange"):
                continue
            options=("-y",y) if op in ("lowpass","highpass","bandpass","stopband","settletime") else ("-x",x,"-y",y) if op in ("width","freq","duty") else ("-x",x) if op in ("data","slope","risefall","slewrate") else ()
            menu.add_command(label=label,command=lambda op=op,opts=options:add(op,opts))

    def current_axis(self, p, line):
        return self.panels[p].axis_options.get("axis2")=="true" and (self.lines[line].sigtype=="2" or self.lines[line].signal.name.lower().startswith("i("))

    def limits(self, p, axis, full=False):
        panel = self.panels[p]
        if panel.kind in PLANES:
            return (0.,0.) if axis=="x" else (0.,1.)
        if not full and axis in panel.limits:
            return panel.limits[axis]
        if "u"+axis in panel.limits:
            return panel.limits["u"+axis]
        if axis=="y" and panel.axis_options.get("complex")=="phase":
            return -180.,180.
        bounds = []
        mode=panel.axis_options.get(axis+"axis","linear")
        for l in panel.lines:
            line = self.lines[l]
            s = line.signal
            if axis!="x" and (axis=="y2")!=self.current_axis(p,l):
                continue
            if not s.time:
                continue
            if mode in DB_MODES:
                cachekey=(l,axis,mode,len(s.time),panel.xline.wave if panel.xline else None)
                if cachekey not in self.cache:
                    if axis=="x" and panel.xline:
                        values=panel.xline.signal.values
                    elif axis=="x":
                        values=(x*line.scale for x in s.time)
                    else:
                        values=s.values
                    self.cache[cachekey]=projected_bounds(values,mode)
                bounds.append(self.cache[cachekey])
            elif panel.xline is not None and axis=="x":
                vals=panel.xline.signal.values
                cachekey=(panel.xline.wave,"x-values",len(vals))
                if cachekey not in self.cache:
                    finite=[]
                    for value in vals:
                        try:
                            numeric=float(value)
                        except ValueError:
                            continue
                        if math.isfinite(numeric):
                            finite.append(numeric)
                    self.cache[cachekey]=(min(finite),max(finite)) if finite else (0.,0.)
                bounds.append(self.cache[cachekey])
            elif panel.kind=="histogram":
                bins=special_series(panel.kind,line,panel.options,self.cache,l)
                if bins:
                    bounds.append((bins[0][0],bins[-1][1]) if axis=="x" else (0,max(row[2] for row in bins)))
            elif panel.kind=="eyediag" and axis=="x":
                series=special_series(panel.kind,line,panel.options,self.cache,l)
                if series:
                    bounds.append((0.,series[0]))
            elif axis == "x":
                bounds.append((s.time[0]*line.scale, s.time[-1]*line.scale))
            elif s.kind != "analog":
                bounds.append((0.,1.))
            else:
                key = (l,"bounds",len(s.time))
                if key not in self.cache:
                    self.cache[key] = (min((y for y in s.values if math.isfinite(y)),default=math.inf),
                                       max((y for y in s.values if math.isfinite(y)),default=-math.inf))
                if self.cache[key][0] <= self.cache[key][1]:
                    bounds.append(self.cache[key])
        return (min(a for a,b in bounds), max(b for a,b in bounds)) if bounds else (0.,0.)

    def draw(self, v):
        view = self.views[v]
        canvas = view.canvas
        if canvas is None:
            return
        canvas.delete("all")
        if view.notes_layer:
            view.notes_layer.begin()
        width,height = canvas.winfo_width(),canvas.winfo_height()
        title_height = 34 if view.title else 6
        if view.title:
            canvas.create_text(13,16,text=view.title,anchor="w",fill="#dce7ef",font=("TkDefaultFont",14,"bold"))
        self.hits[v] = {}
        if not hasattr(self,"axis_maps"):
            self.axis_maps = {}
        if not view.panels:
            return
        rows = max(self.panels[p].row for p in view.panels)
        cols = max(self.panels[p].col for p in view.panels)
        pw,ph = width/cols,(height-title_height)/rows
        for key in view.panels:
            p = self.panels[key]
            x = (p.col-1)*pw
            y = title_height+(p.row-1)*ph
            if p.kind in PLANES:
                render_plane(self,v,key,(x,y,pw,ph))
                continue
            dual=p.axis_options.get("axis2")=="true"
            box = (x+57, y+43, x+pw-(58 if dual else 15), y+ph-24)
            if box[2] <= box[0] or box[3] <= box[1]:
                continue
            xlim = self.limits(key,"x")
            ylim = self.limits(key,"y")
            def positive(axis):
                cachekey=(key,axis,"positive",tuple((l,len(self.lines[l].signal.time)) for l in p.lines))
                if cachekey not in self.cache:
                    candidates=[]
                    for l in p.lines:
                        if axis=="y" and self.current_axis(key,l):
                            continue
                        line=self.lines[l]
                        seq=line.signal.time if axis=="x" else line.signal.values
                        if axis=="y" and line.signal.kind!="analog":
                            candidates.append(1.)
                            continue
                        minimum=min((n for n in seq if n>0 and math.isfinite(n)),default=math.inf)
                        candidates.append(minimum*(line.scale if axis=="x" else 1.))
                    self.cache[cachekey]=min(candidates,default=math.inf)
                return self.cache[cachekey]
            xlim=display_bounds(*xlim,p.axis_options.get("xaxis")=="log",lambda:positive("x"))
            ylim=display_bounds(*ylim,p.axis_options.get("yaxis")=="log",lambda:positive("y"))
            xa,ya=axes(box,xlim,ylim,p.axis_options)
            self.axis_maps[key]=(xa,ya)
            if dual:
                y2lim=display_bounds(*self.limits(key,"y2"),False,lambda:1.)
                _,right_axis=axes(box,xlim,y2lim,{})
            left,top,right,bottom = box
            self.hits[v][key] = (box,xlim)
            canvas.create_rectangle(*box,outline="#6c8a99" if key in (view.selected,view.focus) else "#3a4c5a")
            for i in range(5):
                fx = left+(right-left)*i/4
                fy = bottom-(bottom-top)*i/4
                if 0<i<4 and p.axis_options.get("xgrid")!="off":
                    canvas.create_line(fx,top,fx,bottom,fill="#30414e")
                if 0<i<4 and p.axis_options.get("ygrid")!="off":
                    canvas.create_line(left,fy,right,fy,fill="#30414e")
                canvas.create_text(fx,bottom+12,text=eng(xa.value(fx)),fill="#a5bbc7")
                canvas.create_text(left-5,fy,text=eng(ya.value(fy)),anchor="e",fill="#a5bbc7")
                if dual:
                    canvas.create_text(right+5,fy,text=eng(right_axis.value(fy)),anchor="w",fill="#b1d8be",tags=("right_axis",))
            if p.alternate_xlabel:
                canvas.create_text((left+right)/2,bottom-4,text=p.alternate_xlabel,anchor="s",fill="#c8c9b4")
            caption = p.title or f"Panel {p.row}:{p.col}"
            if p.labels:
                caption += "   " + "  ·  ".join(f"{axis.upper()} {label}" for axis,label in p.labels.items() if label)
            canvas.create_text(x+9,y+10,text=caption,anchor="w",fill="#e3ebef",font=("TkDefaultFont",11,"bold"))
            tx = x+10
            for l in p.lines:
                line = self.lines[l]
                color = "#%02x%02x%02x" % line.rgb
                label = self.aliases.get(line.wave) or line.signal.name
                if p.xline is not None:
                    label += " / "+p.xline.signal.name
                item = canvas.create_text(tx,y+28,text=label,anchor="w",fill=color,tags=(l,"legend"))
                tx = canvas.bbox(item)[2]+13
                right_line=dual and self.current_axis(key,l)
                self.draw_trace(canvas,l,box,xlim,y2lim if right_line else ylim,right_axis if right_line else None)
            for ci,c in enumerate(self.cursors.values(),1):
                if c.parent == key and xlim[0]<=c.x<=xlim[1]:
                    cx = xa.pixel(c.x)
                    canvas.create_line(cx,top,cx,bottom,fill="#f4b677",dash=(4,3),tags=("cursor",))
                    canvas.create_text(cx+4,top+4,text=f"{ci} · {eng(c.x)}",anchor="nw",fill="#f4b677")
            if p.kind=="linear" and p.xline is None and not any(p.axis_options.get(k) in DB_MODES for k in ("xaxis","yaxis")):
                for m,g in self.measures.items():
                    if g.line in p.lines and not (dual and self.current_axis(key,g.line)):
                        draw_anchors(canvas,m,g,self.lines[g.line],self.lines.get(g.reference),xa,ya,number)
            labels = [(self.query(m),self.lines[g.line].signal.name) for m,g in self.measures.items() if g.line in p.lines]
            for m in self.monitors.values():
                if m.parent in (key,v):
                    for l in p.lines:
                        try:
                            if m.region=="ZOOM" and (p.axis_options.get("xaxis") in DB_MODES or p.xline):
                                raise ValueError("测量区间须为源信号横轴")
                            result = self.measure_text(l,m.op,xlim if m.region=="ZOOM" else None)
                        except ValueError:
                            result = "—"
                        labels.append((result,self.lines[l].signal.name))
            for i,(result,label) in enumerate(labels):
                canvas.create_text(right-4,top+6+15*i,text=f"{label}  {result}",anchor="ne",fill="#eeeab7",
                                   tags=("annotation",))

            if view.notes_layer:
                self.note_region(view.notes_layer,key,p,box,xlim,ylim)

    def note_region(self, layer, key, panel, box, xlim, ylim):
        xa,ya=self.axis_maps[key]
        def project(x,y):
            return xa.pixel(x),ya.pixel(y)
        def inverse(x,y):
            return xa.value(x),ya.value(y)
        traces = [(line.signal,line.scale,getattr(line.file,"path",Path("")).name)
                  for line in (self.lines[l] for l in panel.lines)]
        layer.region(key,panel.drawings,box,project,inverse,() if panel.xline is not None or panel.kind in ("histogram","eyediag") or any(panel.axis_options.get(k) in DB_MODES for k in ("xaxis","yaxis")) else traces)

    def draw_trace(self, canvas, l, box, xlim, ylim, right_axis=None):
        line = self.lines[l]
        s = line.signal
        if not s.time:
            return
        left,top,right,bottom = box
        lo,hi = (x/line.scale for x in xlim)
        color = "#%02x%02x%02x" % line.rgb
        pen = dict(fill=color,width=3 if line.width=="thick" else 1.5,dash=DASH[line.style],tags=("trace",l))
        if line.highlighted or getattr(self,"selected_lines",{}).get(line.panel)==l:
            pen["width"] += 2
        panel=self.panels[line.panel]
        xa,ya=self.axis_maps[line.panel]
        if right_axis is not None:
            ya=right_axis
        def px(t):
            return xa.pixel(t*line.scale)
        xmode,ymode=(panel.axis_options.get(axis+"axis") for axis in ("x","y"))
        if right_axis is not None:
            ymode="linear"
        projected=xmode in DB_MODES or ymode in DB_MODES
        if panel.xline is not None or (projected and s.kind=="analog" and panel.kind=="linear"):
            if panel.xline is not None:
                pairs=parametric_series(line,panel.xline,self.cache,l)
            elif xmode not in DB_MODES:
                pairs=((t*line.scale,y) for t,y in visible_analog(s,lo,hi))
            else:
                pairs=((t*line.scale,y) for t,y in zip(s.time,s.values))
            if projected:
                pairs=((decibels(x,xmode),decibels(y,ymode)) for x,y in pairs)
            for path in clipped_paths(pairs,xlim,ylim):
                coords=[]
                for x,y in pixel_samples(((xa.pixel(x),ya.pixel(y)) for x,y in path)):
                    if x is not None and y is not None:
                        coords.extend((x,y))
                if len(coords)>=4:
                    canvas.create_line(*coords,**pen)
            return
        if panel.kind in ("histogram","eyediag"):
            series=special_series(panel.kind,line,panel.options,self.cache,l)
            if not series:
                return
            if panel.kind=="histogram":
                for a,b,count in series:
                    if b<xlim[0] or a>xlim[1] or count<ylim[0]:
                        continue
                    x1,x2=xa.pixel(max(a,xlim[0])),xa.pixel(min(b,xlim[1]))
                    y1=ya.pixel(min(max(count,ylim[0]),ylim[1]))
                    canvas.create_rectangle(x1,y1,x2,bottom,outline=color,width=2,tags=("trace","bin",l))
            else:
                _,paths=series
                for index,path in enumerate(paths):
                    class EyeStroke:
                        def plot_points(self,pts,unused):
                            coords=list(pts)
                            coords[1::2]=[bottom-(83-y)*(bottom-top)/63 for y in pts[1::2]]
                            if len(coords)>=4:
                                canvas.create_line(*coords,**pen)
                    points=((xa.pixel(t*line.scale),y) if math.isfinite(y) and xlim[0]<=t*line.scale<=xlim[1] else None for t,y in path)
                    draw_clipped(EyeStroke(),pixel_samples(points),*ylim,ya.log,0,color)
                model=getattr(line,"eye_model",None)
                mask=getattr(model,"mask_points",None)
                if mask and panel.lines[-1]==l:
                    canvas.create_line(*[n for x,y in mask for n in (xa.pixel(x),ya.pixel(y))],
                                       fill=model.mask_color,width=2,tags=("eye_mask",))
            return
        if s.kind != "analog":
            begin = max(0,bisect_right(s.time,lo)-1)
            end = bisect_right(s.time,hi)
            prev = None
            for i in range(begin,end):
                a = max(s.time[i],lo)
                b = min(s.time[i+1] if i+1<len(s.time) else line.file.data.end,hi)
                if a>b:
                    continue
                value = s.values[i]
                x1,x2 = px(a),px(b)
                dy = {"0":.14,"1":.84}.get(value,.49)
                y = bottom-(bottom-top)*dy
                if prev is not None and prev!=y:
                    canvas.create_line(x1,prev,x1,y,**pen)
                canvas.create_line(x1,y,x2,y,**pen)
                if value not in ("0","1") and x2-x1>17:
                    canvas.create_text((x1+x2)/2,y-2,text=value,anchor="s",fill=color,tags=("trace",l))
                prev = y
            return

        class Stroke:
            def plot_points(self, coords, unused):
                coords[1::2] = [bottom-(83-y)*(bottom-top)/63 for y in coords[1::2]]
                if len(coords)==2:
                    x,y = coords
                    canvas.create_oval(x-1,y-1,x+1,y+1,fill=color,outline="",tags=("trace",l))
                else:
                    canvas.create_line(*coords,**pen)

        samples = ((px(t),y) if math.isfinite(y) else None for t,y in visible_analog(s,lo,hi))
        draw_clipped(Stroke(),pixel_samples(samples),*ylim,ya.log,0,color)
        if line.points:
            begin,end = bisect_left(s.time,lo),bisect_right(s.time,hi)
            previous = None
            for i in range(begin,end):
                x,y = px(s.time[i]),s.values[i]
                if previous!=int(x) and math.isfinite(y) and ylim[0]<=y<=ylim[1]:
                    yy = ya.pixel(y)
                    canvas.create_oval(x-2,yy-2,x+2,yy+2,outline=color,fill=color,tags=("samples",l))
                    previous = int(x)


class ViewCommands(ChartWindows, ChartDrawing):
    def __init__(self, engine):
        self.e = engine
        self.viewer = engine.viewer
        if self.viewer:
            from weakref import WeakSet
            if not hasattr(self.viewer,"print_managers"):self.viewer.print_managers=WeakSet()
            self.viewer.print_managers.add(self)
        self.setup_windows()
        self.window = self.tabs = None
        self.views, self.panels, self.lines = {}, {}, {}
        self.cursors, self.measures, self.monitors = {}, {}, {}
        self.serial = self.view_count = 0
        self.active = NULL
        self.pending = None
        self.hits = {}
        self.drag = None
        self.cache = {}
        self.labels = {}
        self.add_mode = "single"
        self.versus_counts={}
        self.zoom_history=[]
        self.measure_drag=None
        self.aliases = engine.aliases
        if not engine.tk.call("info", "commands", "sx_load_signal"):
            engine.register("sx_load_signal", self.load)
        if self.viewer is None:
            for cmd in ("sx_first_wv", "sx_new_wv", "sx_current_wv", "sx_get_active_wv"):
                engine.register(cmd, lambda: NULL)
            return
        self.initial = self.create()
        commands = {
            "sx_gmeas_vs_x":self.measure_versus,
            "sx_gmeas_vs_parm":self.measure_parameter,
            "sx_set_x_full_range":lambda p,lo,hi:self.set_full(p,"x",lo,hi),
            "sx_set_y_full_range":lambda p,lo,hi:self.set_full(p,"y",lo,hi),
            "sx_set_y_ranges":lambda p,lo,hi:self.set_range(p,"y",lo,hi),
            "sx_toggle_right_axis":self.right_axis,
            "sx_set_y2axis_label":lambda p,*a:self.axis_label(p,"y2",*a),
            "sx_undo":self.undo_zoom,
            "sx_set_line_yview":self.yview,
            "sx_select_line":self.select_line, "sx_get_sel_line":self.get_selected_line,
            "sx_set_panel_x_type": lambda p,m:self.axis_type(p,"x",m),
            "sx_set_panel_y_type": lambda p,m:self.axis_type(p,"y",m),
            "sx_current_panel": self.current_panel, "sx_set_wv_mode": self.wv_mode,
            "sx_wv_dsel": self.deselect, "sx_set_x_ranges": lambda p,lo,hi: self.set_range(p,"x",lo,hi),
            "sx_xaxis_attribute": lambda p,*args: self.axis_attribute(p,"x",*args),
            "sx_yaxis_attribute": lambda p,*args: self.axis_attribute(p,"y",*args),
            "sx_set_x_variable": self.set_x_variable, "sx_set_panel_parm": self.panel_parameter, "sx_add_label": self.add_label, "sx_clear_label": self.clear_label, "sx_clear_all_labels": self.clear_labels,
            "sx_set_label_color": self.label_color, "sx_add_h_cursor": self.hcursor,
            "sx_set_xaxis_label": lambda p,*a: self.axis_label(p,"x",*a),
            "sx_xaxis_label": self.alternate_xlabel,
            "sx_set_yaxis_label": lambda p,*a: self.axis_label(p,"y",*a),
            "sx_highlight_line": self.highlight, "sx_set_line_parm": self.line_property,
            "sx_new_wv": self.new, "sx_add_wv": self.new, "sx_clear_wv": self.clear_view,
            "sx_display": self.display, "sx_display_wave": self.display_wave,
            "sx_signal_add_mode": self.signal_add_mode,
            "sx_save_session": self.save_session, "sx_load_session": self.load_session,
            "sx_current_wv": self.current, "sx_get_active_wv": lambda: self.current(),
            "sx_first_wv": lambda: next(iter(self.views), NULL),
            "sx_next_wv": lambda v: engine.follow(list(self.views), v), "sx_wv_name": self.name,
            "sx_set_wv_title": self.view_title, "sx_update_wv": self.update,
            "sx_delete_wv": self.delete_view, "sx_new_panel": lambda *a: self.panel(self.active, *a),
            "sx_append_panel": self.panel, "sx_first_panel": lambda v: next(iter(self.views[v].panels), NULL),
            "sx_get_last_panel": lambda v: next(reversed(self.views[v].panels), NULL),
            "sx_next_panel": lambda p: engine.follow(self.views[self.panels[p].view].panels, p),
            "sx_pick_panel": self.pick, "sx_select_panel": self.select,
            "sx_get_sel_panel": lambda v: self.views[v].selected, "sx_get_panel_type": lambda p: self.panels[p].kind,
            "sx_get_wv_of_panel": lambda p: self.panels[p].view, "sx_set_panel_title": self.panel_title,
            "sx_delete_panel": self.delete_panel, "sx_append_line": self.line,
            "sx_first_line": lambda p: next(iter(self.panels[p].lines), NULL),
            "sx_next_line": lambda l: engine.follow(self.panels[self.lines[l].panel].lines, l),
            "sx_get_panel_of_line": lambda l: self.lines[l].panel, "sx_get_wave": lambda l: self.lines[l].wave,
            "sx_get_line_str": self.line_str, "sx_set_line_color": self.set_color, "sx_get_line_color": self.color,
            "sx_set_line_style": self.style, "sx_set_line_width": self.width,
            "sx_set_line_alias": self.alias, "sx_reset_line_alias": lambda l: self.alias(l,""),
            "sx_delete_line": self.delete_line, "sx_add_cursor": self.cursor, "sx_set_cursor_value": self.move_cursor,
            "sx_delete_cursors": self.clear_cursors, "sx_add_monitor": self.monitor,
            "sx_delete_monitor": lambda m: self.remove(self.monitors,m), "sx_query_gmeas": self.query,
            "sx_first_gmeas": lambda v: next(iter(self.view_measures(v)),NULL),
            "sx_next_gmeas": lambda m: engine.follow(self.view_measures(self.measure_view(m)), m),
            "sx_gmeas_delete": lambda m: self.remove(self.measures,m),
        }
        for axis in ("x", "y"):
            commands[f"sx_get_{axis}_range"] = lambda p, o=None, a=axis: self.range(p,a,o)
            commands[f"sx_get_{axis}_full_range"] = lambda p, o=None, a=axis: self.range(p,a,o,True)
            commands[f"sx_set_{axis}_range"] = lambda p, lo, hi, a=axis: self.set_range(p,a,lo,hi)
        for key in MEASURES.keys() | EXTRA | RF_METRICS:
            commands["sx_gmeas_"+key] = lambda l, *opts, k=key: self.measure(l,k,opts)
        for key, suffixes in (("sx_dump_png",(".png",)), ("sx_dump_jpeg",(".jpg",".jpeg")), ("sx_print_ps",(".ps",".eps"))):
            commands[key] = lambda v,path,s=suffixes: self.snapshot(v,path,s)
        for name, callback in commands.items():
            engine.register(name, callback)
        self.overlay("sx_get_name", lambda l: self.lines[l].base or self.lines[l].signal.name, lambda l: l in self.lines)
        self.overlay("sx_get_wave_alias", lambda l: engine.aliases.get(self.lines[l].wave,""), lambda l: l in self.lines)
        self.overlay("sx_is_obj", lambda key: 1, self.contains)
        engine.tk.createcommand("_wvs_chart_alias_changed",lambda *args:self.schedule())
        engine.tk.call("trace","add","execution","sx_set_wave_alias","leave","_wvs_chart_alias_changed")

    def overlay(self, name, callback, predicate):
        prior = "_wvs_data_"+name
        self.e.tk.call("rename","_"+name,prior)

        def dispatch(key, *args):
            if predicate(key):
                return callback(key, *args)
            code, value = self.e.tk.call(prior, key, *args)
            if int(code):
                raise ValueError(value)
            return value
        self.e.register(name,dispatch)

    def contains(self, key):
        return any(key in d for d in (self.views,self.panels,self.lines,self.cursors,self.monitors,self.measures)) or (
            key in self.labels and self.labels[key][1] in self.panels[self.labels[key][0]].drawings)

    def put(self, collection, item):
        self.serial += 1
        key = f"wvs_{type(item).__name__.lower()}_{self.serial}"
        collection[key] = item
        return key

    def load(self, *waves):
        if len(waves) != 1:
            raise ValueError("需要一个波形句柄或句柄列表")
        wave_ids = self.resolve_waves(waves[0])
        signals = [self.e.signal(w) for w in wave_ids]
        for w, sig in zip(wave_ids, signals):
            if isinstance(sig.values, FloatColumn):
                sig.mapped_values=sig.values
                sig.values = array("d", sig.values)
        return 1

    def create(self):
        self.view_count += 1
        self.active = self.put(self.views, View(f"waveview {self.view_count}"))
        return self.active

    def new(self):
        v = self.create()
        self.show()
        self.current(v)
        return v

    def show(self):
        if self.window is None:
            self.window = tk.Toplevel(self.viewer.root)
            def cancel_redraw(event):
                if event.widget is self.window and self.pending is not None:
                    self.window.after_cancel(self.pending)
                    self.pending=None
            self.window.bind("<Destroy>",cancel_redraw,add="+")
            self.window.title("Tcl 波形视图")
            self.window.geometry("930x570")
            def hide():
                self.cancel_pick()
                self.window.withdraw()
            self.window.protocol("WM_DELETE_WINDOW",hide)
            tools = ttk.Frame(self.window, padding=5)
            tools.pack(fill="x")
            ttk.Button(tools,text="添加到工作区",command=self.save_to_workspace).pack(side="right")
            self.tabs = ttk.Notebook(self.window)
            self.tabs.pack(fill="both",expand=True)
            self.setup_tabs()
            ttk.Button(tools,text="新视图",command=self.new).pack(side="left")
            ttk.Button(tools,text="独立窗口",command=lambda:self.detach(self.active) if self.active in self.views else None).pack(side="left")
            ttk.Button(tools,text="设置联动组…",command=lambda:self.link_dialog(self.active) if self.active in self.views else None).pack(side="left")
        self.window.deiconify()
        for v,view in self.views.items():
            if view.page is None:
                view.page=ttk.Frame(self.tabs)
                self.tabs.add(view.page,text=view.name)
                self.mount_canvas(v,view.page)

    def changed(self, event=None):
        selected = self.tabs.select()
        for key, view in self.views.items():
            if str(view.page) == selected:
                self.active = key
                self.schedule()
                break

    def current(self, key=None):
        if key is not None:
            view = self.views[key]
            self.show()
            self.tabs.select(view.page)
            if view.floating:
                view.floating.lift()
            self.active = key
            self.schedule()
        return self.active

    def name(self, v, name=None):
        view = self.views[v]
        if name is not None:
            view.name = name
            if view.canvas:
                self.tabs.tab(view.page,text=name)
                if view.floating:
                    view.floating.title(name)
        return view.name

    def view_title(self, v, text):
        self.views[v].title = text
        self.schedule()

    def panel_title(self, p, text):
        self.panels[p].title = text
        self.schedule()
        return text

    @staticmethod
    def position(raw):
        row, col = (int(i) for i in raw.split(":"))
        if min(row,col)<1:
            raise ValueError("面板位置从 1:1 开始")
        return row,col

    def pick(self, v, pos):
        row,col = self.position(pos)
        return next((p for p in self.views[v].panels if (self.panels[p].row,self.panels[p].col)==(row,col)),NULL)

    def select(self, v, pos):
        p = self.pick(v,pos)
        if p != NULL:
            self.views[v].focus = p
            self.current(v)
        return p

    def panel(self, v, kind="linear", pos=None):
        view = self.views[v]
        kind = kind.lower()
        if kind not in ("linear","logic","eyediag","histogram",*PLANES):
            raise ValueError("支持 linear、logic、eyediag、histogram、polar 和 smith 面板")
        if pos is None:
            row,col = max((self.panels[p].row for p in view.panels),default=0)+1,1
        else:
            row,col = self.position(pos)
            if self.pick(v,pos) != NULL:
                raise ValueError("面板位置已被占用")
        p = self.put(self.panels,Panel(v,kind,row,col))
        view.panels.append(p)
        view.focus=p
        self.show()
        self.schedule()
        return p

    def line(self, p, w):
        panel = self.panels[p]
        file = self.e.file_of(w)
        sig=self.e.signal(w)
        base,pair=pair_for(file.data,sig)
        if panel.kind=="smith" and not panel.lines and base.startswith("S("):
            panel.options.setdefault("smith_data","s")
            refs=getattr(file.data,"port_impedances",())
            if refs:
                panel.options.setdefault("normz",refs[0])
        if panel.kind in PLANES and not pair:
            raise ValueError("复平面需要包含实部和虚部的源信号")
        if panel.kind in ("histogram","eyediag") and sig.kind=="bus":
            raise ValueError("该面板需要模拟或单比特信号")
        if panel.lines:
            first = self.lines[panel.lines[0]].file.data.unit
            if file.data.unit != first and not (file.data.unit in TIME_SCALE and first in TIME_SCALE):
                raise ValueError("同一面板内需要兼容的横轴单位")
        view = self.views[panel.view]
        index = view.next_color % len(PALETTE)
        view.next_color += 1
        mode=panel.axis_options.get("complex","mag") if pair else ""
        if pair:
            sig=projected(base,pair,mode)
        l = self.put(self.lines,Line(p,w,sig,file,self.e.scale(w),PALETTE[index],color_index=index,
                                     pair=pair,base=base,projection=mode,sigtype={"current":"2","voltage":"1"}.get(getattr(self.e.signal(w),"quantity",""),"")))
        panel.lines.append(l)
        self.schedule()
        return l

    def yview(self,l,mode):
        mode=mode.lower()
        if mode=="image":
            mode="mag"
        if mode not in (*MODES,"db","db10"):
            raise ValueError("使用 mag、db、db10、phase、real 或 imag")
        line=self.lines[l]
        panel=self.panels[line.panel]
        if not line.pair or panel.kind!="linear":
            raise ValueError("复数显示方式需要线性 AC 面板")
        projection="mag" if mode in ("db","db10") else mode
        axis=mode if mode in ("db","db10") else "linear"
        panel.axis_options["complex"]=projection
        self.axis_type(line.panel,"y",axis)
        panel.limits.pop("y",None)
        for k in panel.lines:
            item=self.lines[k]
            if item.pair:
                item.signal=projected(item.base,item.pair,projection)
                item.projection=projection
        self.cache.clear()
        self.schedule()

    def line_str(self, l):
        line = self.lines[l]
        alias = self.e.aliases.get(line.wave,"")
        return f"{'['+alias+']' if alias else line.signal.name} {line.file.path.name}"

    def alias(self, l, value):
        self.e.aliases[self.lines[l].wave] = value
        self.schedule()

    def color(self, l, mode="-dec"):
        rgb = self.lines[l].rgb
        if mode == "-hex":
            return "#"+":".join(format(c,"X") for c in rgb)
        if mode != "-dec":
            raise ValueError("使用 -hex 或 -dec")
        return ":".join(map(str,rgb))

    def set_color(self, l, raw):
        is_hex = raw.startswith("#")
        parts = (raw[1:] if is_hex else raw).split(":")
        color = tuple(int(c,16 if is_hex else 10) for c in parts)
        if len(color)!=3 or min(color)<0 or max(color)>255:
            raise ValueError("需要三个 0 至 255 的 RGB 分量")
        self.lines[l].rgb = color
        self.lines[l].custom_color = True
        self.schedule()

    def style(self, l, value=None):
        if value is not None:
            n = int(value)
            if not 0<=n<len(DASH):
                raise ValueError("线型应为 0 至 8")
            self.lines[l].style = n
            self.schedule()
        return self.lines[l].style

    def width(self, l, value):
        if value not in ("thin","thick"):
            raise ValueError("线宽为 thin 或 thick")
        self.lines[l].width = value
        self.schedule()

    def range(self, p, axis, opt=None, full=False):
        panel=self.panels[p]
        if panel.kind in PLANES:
            bounds=(0.,0.) if axis=="x" else (0.,1.)
        else:
            bounds=self.limits(p,axis,full)
        fmt=".6g" if panel.axis_options.get(axis+"axis") in DB_MODES or any(self.lines[k].pair for k in panel.lines) else ".15g"
        pair = tuple(format(v,fmt) for v in bounds)
        if opt is None:
            return pair
        if opt not in ("-min","-max"):
            raise ValueError("使用 -min 或 -max")
        return pair[int(opt=="-max")]

    def right_axis(self,p,option):
        if self.panels[p].kind!="linear" or option not in ("show","hide"):
            raise ValueError("线性面板使用 show 或 hide 控制电流右轴")
        self.panels[p].axis_options["axis2"]="true" if option=="show" else "false"
        self.schedule()

    def set_full(self,p,axis,lo,hi):
        bounds=number(lo),number(hi)
        panel=self.panels[p]
        if bounds[0]>=bounds[1] or panel.kind in PLANES:
            raise ValueError("请为直角坐标轴指定递增范围")
        if axis=="x" and axis not in panel.limits:
            previous=self.limits(p,axis)
            if previous[0]<previous[1]:
                panel.limits[axis]=previous
        panel.limits["u"+axis]=bounds
        if axis=="y":
            panel.limits["y"]=bounds
        self.schedule()

    def remember_zoom(self,p):
        snapshot=(p,self.limits(p,"x"),self.panels[p].options.get("radius"))
        if not self.zoom_history or self.zoom_history[-1]!=snapshot:
            self.zoom_history.append(snapshot)
            del self.zoom_history[:-100]

    def undo_zoom(self):
        while self.zoom_history:
            p,bounds,radius=self.zoom_history.pop()
            if p not in self.panels:
                continue
            if self.panels[p].kind in PLANES:
                if radius is None:
                    self.panels[p].options.pop("radius",None)
                else:
                    self.panels[p].options["radius"]=radius
                self.schedule()
            else:
                self.set_range(p,"x",*bounds)
            break

    def set_range(self, p, axis, lo, hi):
        lo,hi = number(lo),number(hi)
        if lo >= hi:
            raise ValueError("范围应递增")
        if self.panels[p].kind in PLANES:
            if axis!="y" or hi<=0:
                raise ValueError("复平面通过正值半径缩放")
            self.panels[p].options["radius"]=hi
            self.schedule()
            return
        self.panels[p].limits[axis] = lo,hi
        if axis=="x":
            self.propagate(p,(lo,hi))
        self.schedule()

    def cursor(self, p, x):
        if p not in self.panels:
            raise ValueError("游标需要面板句柄")
        occupied={m.slot for m in self.cursors.values() if m.parent==p}
        slot=next((i for i in (0,1) if i not in occupied),None)
        key = self.put(self.cursors,Marker(p,number(x),slot))
        if slot is not None:
            self.propagate(p,cursors=self.marker_pair(p))
        self.schedule()
        return key

    def move_cursor(self, c, x):
        self.cursors[c].x = number(x)
        if self.cursors[c].slot is not None:
            self.propagate(self.cursors[c].parent,cursors=self.marker_pair(self.cursors[c].parent))
        self.schedule()

    def clear_cursors(self, parent):
        panels = set(self.views[parent].panels if parent in self.views else [parent])
        if parent not in self.panels and parent not in self.views:
            raise ValueError("未知视图或面板")
        for p in panels:
            self.panels[p].drawings[:] = [n for n in self.panels[p].drawings if n["kind"] not in ("hcursor","cross")]
        for key in list(self.cursors):
            if self.cursors[key].parent in panels:
                del self.cursors[key]
        for p in panels:
            self.propagate(p,cursors=[None,None])
        self.schedule()

    def monitor(self, parent, *args):
        if parent not in self.panels and parent not in self.views:
            raise ValueError("监测器需要视图或面板")
        if len(args)%2:
            raise ValueError("每个选项需要一个值")
        opts = dict(zip(args[::2],args[1::2]))
        op = opts.get("-atype","").lower()
        region = opts.get("-range","FULL").upper()
        if opts.keys()-{"-range","-atype"} or op not in ("min","max") or region not in ("FULL","ZOOM"):
            raise ValueError("支持 -atype MIN|MAX 与 -range FULL|ZOOM")
        key = self.put(self.monitors,Monitor(self.panels[parent].view if parent in self.panels else parent,op,region))
        self.schedule()
        return key

    def measure(self, l, op, options=()):
        ref=None
        options=list(options)
        if "-refline" in options:
            i=options.index("-refline")
            if op not in ("diff","length","delay","ip2","ipn","ip3_sfdr","ydiff") or i+1>=len(options) or options[i+1] not in self.panels[self.lines[l].panel].lines:
                raise ValueError("两条轨道须在同一面板中")
            ref=options[i+1]
            del options[i:i+2]
        if op=="ydiff" and ref is None:
            if len(self.e.sources.traces(self.lines[l].wave))<2:
                raise ValueError("纵向差值需要扫描信号")
            ref=l
        self.measure_text(l,op,options=tuple(options),reference=ref)
        key = self.put(self.measures,Measurement(l,op,tuple(options),ref))
        self.schedule()
        return key

    def graph_target(self, options):
        if options and (len(options)!=2 or options[0]!="-wv"):
            raise ValueError("使用 -wv new|active|视图")
        target=options[1] if options else "new"
        target=self.active if target=="active" else target
        if target!="new" and target not in self.views:
            raise ValueError("无效的目标视图")
        return target

    def plot_results(self, title, signals, unit, target, kind="linear"):
        from waveview import Dataset
        data=Dataset(signals,min(s.time[0] for s in signals),max(s.time[-1] for s in signals),unit)
        file=self.e.add(Path(title),title,data)
        v=self.new() if target=="new" else target
        self.current(v)
        for w in self.e.files[file].waves:
            self.line(self.panel(v,kind),w)
        self.update(v)
        return self.e.files[file].waves[0]

    def measure_versus(self,m,*options):
        target=self.graph_target(options)
        metric=self.measures[m]
        line=self.lines[metric.line]
        key=metric.op,line.wave
        n=self.versus_counts.get(key,0)
        if metric.op=="delay":
            from waveview import Signal
            rows=delay_points(line,self.lines.get(metric.reference,line),options_dict(metric.options),number)
            if not rows:
                raise ValueError("指定电平没有匹配的边沿")
            signals=[Signal(f"USER.DelayVST_{line.base or line.signal.name}",[t for t,_ in rows],[val for _,val in rows])]
        else:
            signals=versus_signals(metric,line,number,n)
        unit="s" if line.file.data.unit in TIME_SCALE else line.file.data.unit
        self.plot_results("USER" if metric.op=="delay" else "FVST",signals,unit,target)
        self.versus_counts[key]=n+1

    def family_lines(self,line):
        return [replace(line,wave=w,file=self.e.file_of(w),signal=self.e.signal(w),scale=self.e.scale(w))
                for w in self.e.sources.traces(line.wave)]

    def measure_parameter(self,m,parameter,*options):
        from graph_sweeps import sample_result
        from waveview import Signal
        target=self.graph_target(options)
        metric=self.measures[m]
        line=self.lines[metric.line]
        members=self.family_lines(line)
        if len(members)<2 or parameter not in line.file.data.sweep_parameters:
            raise ValueError("请选择扫描波形和已有的参数名")
        other=self.lines.get(metric.reference,line)
        refs={tuple(sorted(item.file.data.sweep_parameters.items())):item for item in self.family_lines(other)}
        fixed={k:v for k,v in line.file.data.sweep_parameters.items() if k!=parameter}
        rows=[]
        for member in members:
            params=member.file.data.sweep_parameters
            if any(params.get(k)!=v for k,v in fixed.items()):
                continue
            ref=refs.get(tuple(sorted(params.items())),other)
            name,value=sample_result(metric.op,member,ref,metric.options,number)
            rows.append((params[parameter],value))
        rows.sort(key=lambda r:r[0])
        if len(rows)<2:
            raise ValueError("所选参数需要至少两个不同扫描点")
        index=self.e.sources.files().index(self.e.sources.group(line.wave)[0])
        rindex=self.e.sources.files().index(self.e.sources.group(other.wave)[0])
        opts=options_dict(metric.options)
        coordinate=",x="+eng(number(opts["-x"])) if "-x" in opts else ""
        label=f"DMvsPARM.{name}:{parameter}({index}|{line.base or line.signal.name},{rindex}|{other.base or other.signal.name}{coordinate})"
        signal=Signal(label,[x for x,_ in rows],[y for _,y in rows])
        return self.plot_results("DMvsPARM",[signal],parameter,target)

    def measure_distribution(self,m):
        from graph_sweeps import threshold_series
        metric=self.measures[m]
        line=self.lines[metric.line]
        try:
            signals=threshold_series(metric.op,line,metric.options,number,self.family_lines(line))
            jitter=metric.op=="jitter"
            return self.plot_results("交点直方图" if jitter else "频率和周期",signals,"样点" if jitter else "s",
                                     "new","histogram" if jitter else "linear")
        except ValueError as exc:
            messagebox.showerror("图形测量",str(exc),parent=self.window)

    def measure_view(self, m):
        return self.panels[self.lines[self.measures[m].line].panel].view

    def view_measures(self, v):
        if v not in self.views:
            raise ValueError("未知视图")
        return [m for m in self.measures if self.measure_view(m)==v]

    def remove(self, collection, key):
        del collection[key]
        self.schedule()

    def delete_line(self, l):
        panel = self.panels[self.lines[l].panel]
        panel.lines.remove(l)
        if self.selected_lines.get(self.lines[l].panel)==l:
            self.selected_lines.pop(self.lines[l].panel,None)
        for key in [m for m,item in self.measures.items() if item.line==l or item.reference==l]:
            del self.measures[key]
        for key in [k for k in self.cache if k[0] == l]:
            del self.cache[key]
        self.remove(self.lines,l)

    def delete_panel(self, p):
        panel = self.panels[p]
        for l in list(panel.lines):
            self.delete_line(l)
        self.clear_cursors(p)
        for key in [m for m,item in self.monitors.items() if item.parent==p]:
            del self.monitors[key]
        view = self.views[panel.view]
        view.panels.remove(p)
        for key in [key for key,(parent,_) in self.labels.items() if parent==p]:
            del self.labels[key]
        if view.focus == p:
            view.focus = view.panels[-1] if view.panels else ""
        self.axis_maps.pop(p,None)
        if view.selected == p:
            view.selected = ""
        self.remove(self.panels,p)

    def delete_view(self, v):
        view = self.views[v]
        for p in list(view.panels):
            self.delete_panel(p)
        for key in [m for m,item in self.monitors.items() if item.parent==v]:
            del self.monitors[key]
        if view.floating:
            view.floating.destroy()
        if view.page:
            view.page.destroy()
        del self.views[v]
        if v == self.active:
            self.active = next(iter(self.views),NULL)
        self.schedule()

    def schedule(self):
        if self.window is not None and self.pending is None:
            self.pending = self.window.after_idle(self.redraw)

    def redraw(self):
        self.pending = None
        for v,view in self.views.items():
            if view.floating or v==self.active or (self.tabs and str(view.page)==self.tabs.select()):
                self.draw(v)

    def update(self, v):
        self.current(v)
        self.window.update_idletasks()
        self.draw(v)

    def snapshot(self, v, path, suffixes):
        if Path(path).suffix.lower() not in suffixes:
            raise ValueError("图像文件的扩展名应为 "+" / ".join(suffixes))
        self.update(v)
        save_plot(self.views[v].canvas,path)

    def click(self, v, event):
        self.activate(v)
        if self.pick_request:
            self.trace_press(v,event)
            return
        canvas=self.views[v].canvas
        self.measure_drag=hit_anchor(canvas,event,self.measures,self.lines,self.axis_maps,number)
        if self.measure_drag:
            return
        if self.views[v].notes_layer.press(event) or self.trace_press(v,event):
            return
        for p,(box,limits) in self.hits.get(v,{}).items():
            left,top,right,bottom = box
            if left<=event.x<=right and top<=event.y<=bottom:
                self.views[v].selected = self.views[v].focus = p
                for key,c in self.cursors.items():
                    if c.parent==p and limits[0]<=c.x<=limits[1] and abs(self.axis_maps[p][0].pixel(c.x)-event.x)<=7:
                        self.drag = key
                        break
                self.schedule()
                return

    def motion(self, v, event):
        if self.measure_drag:
            key,opt,offset=self.measure_drag
            g=self.measures.get(key)
            if g is None:
                return
            line=self.lines[g.line]
            xa,ya=self.axis_maps[line.panel]
            anchor_line=self.lines.get(g.reference,line) if opt=="-x2" else line
            new=move_anchor(g,opt,xa.value(event.x),ya.value(event.y),anchor_line,number,offset)
            try:
                self.measure_text(g.line,g.op,options=new,reference=g.reference)
            except ValueError:
                return
            self.forget_readout(g)
            g.options=new
            self.schedule()
            return
        if self.drag_navigation(v,event):
            return
        if self.views[v].notes_layer.move(event):
            return
        c = self.cursors.get(self.drag)
        if c is not None and c.parent in self.hits.get(v,{}):
            box,limits = self.hits[v][c.parent]
            ratio = min(1,max(0,(event.x-box[0])/(box[2]-box[0])))
            self.move_cursor(self.drag,self.axis_maps[c.parent][0].value(box[0]+(box[2]-box[0])*ratio))

    def release(self, v, event):
        if self.measure_drag:
            self.measure_drag=None
            return
        if self.trace_release(event) or self.drag_navigation(v,event,True):
            return
        self.views[v].notes_layer.move(event,True)
        self.drag = None

    def save_to_workspace(self):
        try:
            self.store_run(self.active)
        except ValueError as exc:
            messagebox.showerror("无法添加到工作区",str(exc),parent=self.window)

    def make_run(self, v):
        """Keep duplicates, source references, positions and styles in a workspace run."""
        from waveview import Dataset, Signal
        view = self.views[v]
        panels,signals,refs,starts,ends = [],[],[],[],[]
        wave_indices={}
        variables=[]
        backing=[]
        units = {self.lines[l].file.data.unit for p in view.panels for l in self.panels[p].lines}
        if not units:
            raise ValueError("请先添加波形")
        if len(units)>1 and not units.issubset(TIME_SCALE):
            raise ValueError("当前工作区数据集需要一致的横轴单位")
        time_axis = units.issubset(TIME_SCALE)
        unit = "s" if time_axis else next(iter(units))
        for p in view.panels:
            panel = self.panels[p]
            pane = new_panel(unique_name(panel.title or f"Panel {panel.row}:{panel.col}",panels))
            panels.append(pane)
            pane["sx_kind"] = panel.kind
            if not panel.link_enabled:
                pane["link_enabled"]=False
            if panel.options:
                pane["parameters"] = dict(panel.options)
            if panel.drawings:
                pane["drawings"] = [dict(note) for note in panel.drawings]
            attrs = pane["sx_panel"] = {"ridx":str(panel.row-1),"cidx":str(panel.col-1)}
            attrs.update(panel.axis_options)
            attrs.update({axis+"label":label for axis,label in panel.labels.items()})
            for attr,x in zip(("xcur","mcur"),self.marker_pair(p)):
                if x is not None:
                    attrs[attr] = format(x,".16g")
            for axis,bounds in panel.limits.items():
                attrs[axis+"min"],attrs[axis+"max"] = (format(x,".16g") for x in bounds)
            if panel.xline is not None:
                variables.append((pane,panel.xline))
            pane_start=len(signals)
            for l in panel.lines:
                line = self.lines[l]
                sig = line.signal
                scale = line.scale if time_axis else 1.
                i = len(signals)
                pane["traces"].append(i)
                wave_indices.setdefault(line.wave,i)
                metrics=[dict(trace=i,op=g.op,options=list(g.options),
                              **({"ref_trace":pane_start+panel.lines.index(g.reference)} if g.reference else {}))
                         for g in self.measures.values() if g.line==l]
                if metrics:
                    pane.setdefault("graph_measures",[]).extend(metrics)
                style = pane.setdefault("sx_attrs",{})[str(i)] = {}
                style["attr"] = f"{128 if line.custom_color else line.color_index}:{line.color_index}:{2 if line.width=='thick' else 1}:{line.style}"
                if line.sigtype:
                    style["sigtype"]=line.sigtype
                if line.points:
                    style["attr"] += ":1"
                if line.custom_color:
                    style["user_color"] = self.color(l)
                if line.wave in self.e.aliases:
                    style["alias"] = self.e.aliases[line.wave]
                origin=line.pair[0].name if line.pair else sig.name
                refs.append([str(line.file.path),line.file.title,origin])
                if line.pair:
                    spec=pane.setdefault("complex_lines",{})[str(i)]={"name":line.base,"mode":line.projection}
                    backing.append((spec,line,scale))
                signals.append(Signal(sig.name,sig.time if scale==1 else array("d",(x*scale for x in sig.time)),sig.values,sig.kind))
                starts.append(line.file.data.start*scale)
                ends.append(line.file.data.end*scale)
        displayed=list(range(len(signals)))
        for pane,xline in variables:
            if xline.wave not in wave_indices:
                sig=xline.signal
                wave_indices[xline.wave]=len(signals)
                factor=xline.scale if time_axis else 1.
                signals.append(Signal(sig.name,sig.time if factor==1 else array("d",(x*factor for x in sig.time)),sig.values,sig.kind))
                refs.append([str(xline.file.path),xline.file.title,sig.name])
            pane["x_signal"]=wave_indices[xline.wave]
        stored={}
        for spec,line,scale in backing:
            for part,sig in zip(("real","imag"),line.pair):
                ref=(str(line.file.path),line.file.title,sig.name)
                if ref not in stored:
                    stored[ref]=len(signals)
                    refs.append(list(ref))
                    signals.append(Signal(sig.name,sig.time if scale==1 else array("d",(x*scale for x in sig.time)),sig.values,sig.kind))
                spec[part]=stored[ref]
        data = Dataset(signals,min(starts),max(ends),unit)
        first = next(p for p in view.panels if self.panels[p].lines)
        left,right = self.viewer.default_range(data)
        if self.navigation_unit(first) is not None:
            left,right = self.panels[first].limits.get("x",(left,right))
        cursors = self.marker_pair(first)
        tab = {"name":view.name,"panels":panels,"sx_title":view.title,"sx_mode":view.mode,"sx_metadata":dict(view.metadata)}
        book = {"active":0,"tabs":[tab],"range":[left,right],"cursors":list(cursors)}
        state = dict(left=left,right=right,cursors=cursors,selected=displayed,layouts=book,
                     sx_refs=refs,sx_title=view.title)
        if view.group:
            state["navigation_link"]=dict(group=view.group,range=view.link_range,cursors=view.link_cursors)
        return [view.name,data,state]

    def store_run(self, v):
        run = self.make_run(v)
        self.viewer.runs.append(run)
        self.viewer.switch(len(self.viewer.runs)-1)
        return run[2]

    def save_session(self, path, *options):
        from sx_session import write_sx_runs
        if options not in ((),("-relpath",)):
            raise ValueError("使用 sx_save_session 路径 ?-relpath?")
        runs = [self.make_run(v) for v,view in self.views.items()
                if any(self.panels[p].lines for p in view.panels)]
        if not runs:
            self.viewer.capture()
            run = self.viewer.runs[self.viewer.current]
            if not run[2].get("source_path") and not run[2].get("sx_refs"):
                raise ValueError("请先加载并显示文件中的波形")
            runs = [run]
        write_sx_runs(path,runs,bool(options))

    def load_session(self, path):
        from sx_session import parse, read_sx
        runs,active,basket,warnings = read_sx(path)
        # Resolve every chart reference and geometry before replacing live objects.
        sources = {(state["source_path"],state["source_plot"],s.name):(n,i)
                   for n,(_,data,state) in enumerate(runs) if "source_path" in state
                   for i,s in enumerate(data.signals)}
        plans = []
        for name,data,state in runs:
            for tab in state.get("layouts",{}).get("tabs",[]):
                specs = []
                for i,pane in enumerate(tab["panels"]):
                    meta = pane.get("sx_panel",{})
                    pos = (int(meta.get("ridx",i))+1,int(meta.get("cidx",0))+1)
                    if min(pos)<1 or any(x[1]==pos for x in specs):
                        raise ValueError("会话包含无效或重复的面板位置")
                    limits = {}
                    for axis in ("x","y","ux","uy"):
                        if axis+"min" in meta and axis+"max" in meta:
                            pair = tuple(number(meta[axis+k]) for k in ("min","max"))
                            if pair[0]>=pair[1]:
                                raise ValueError("会话包含无效的面板范围")
                            limits[axis] = pair
                    trs = []
                    for idx in pane["traces"]:
                        src,si = sources[tuple(state["sx_refs"][idx])]
                        attrs = pane.get("sx_attrs",{}).get(str(idx),{})
                        rgb,style,width = native_style(attrs,len(trs))
                        trs.append((src,si,rgb,style,width,attrs))
                    xsig=sources[tuple(state["sx_refs"][pane["x_signal"]])] if "x_signal" in pane else None
                    specs.append((pane,pos,limits,trs,xsig))
                scale = TIME_SCALE.get(data.unit,1.)
                cursors = [x*scale if x is not None else None for x in state["cursors"]]
                plans.append((tab["name"],tab.get("sx_title",state.get("sx_title","")),specs,cursors,tab.get("sx_mode","rowcolumn"),state.get("navigation_link",{}),tab.get("sx_metadata",{})))
        # Source-linked runs omit empty views. Reinsert original blank tabs in order.
        for i,source_view in enumerate(parse(path)[1]):
            if not source_view.panels:
                plans.insert(min(i,len(plans)),(source_view.name,source_view.attrs.get("wvtitle",""),[],[],source_view.mode,source_view.navigation,{k:source_view.attrs[k] for k in ("userinfo","testbench") if k in source_view.attrs}))
        for v in list(self.views):
            self.delete_view(v)
        for f in list(self.e.files):
            self.e.close(f)
        self.view_count = 0
        files = {}
        for i,(name,data,state) in enumerate(runs):
            if "source_path" in state:
                f = self.e.add(Path(state["source_path"]),state["source_plot"],data)
                files[i] = self.e.files[f]
                self.e.current = f
        self.viewer.runs,self.viewer.current,self.viewer.basket = runs,None,basket
        self.viewer.compare_button.configure(text=f"查看对比集合 ({len(basket)})")
        self.viewer.switch(next((i for i in reversed(range(len(runs))) if "layouts" in runs[i][2]),active))
        for name,title,specs,cursors,mode,link,metadata in plans:
            v = self.new()
            self.name(v,name)
            self.view_title(v,title)
            self.views[v].metadata.update(metadata)
            first = None
            own_cursors = False
            for pane,(row,col),limits,trs,xsig in specs:
                is_logic = trs and all(files[src].data.signals[si].kind!="analog" for src,si,*_ in trs)
                p = self.panel(v,pane.get("sx_kind","logic" if is_logic else "linear"),f"{row}:{col}")
                first = first or p
                self.panel_title(p,pane["name"])
                self.panels[p].limits = limits
                self.panels[p].options = dict(pane.get("parameters",{}))
                self.panels[p].link_enabled=pane.get("link_enabled",True)
                meta = pane.get("sx_panel",{})
                self.panels[p].axis_options={k:meta[k] for k in ("xaxis","yaxis","xgrid","ygrid","axis2") if k in meta}
                for slot,attr in enumerate(("xcur","mcur")):
                    if attr in meta:
                        self.put(self.cursors,Marker(p,number(meta[attr]),slot))
                        own_cursors = True
                self.panels[p].labels = {a:meta[a+"label"] for a in ("x","y","y2") if a+"label" in meta}
                for note in pane.get("drawings",[]):
                    self.keep_note(p,dict(note))
                pane_lines={}
                for idx,(src,si,rgb,style,width,attrs) in zip(pane["traces"],trs):
                    l = self.line(p,files[src].waves[si])
                    line = self.lines[l]
                    line.rgb,line.style,line.width = rgb,style,width
                    line.sigtype=attrs.get("sigtype",line.sigtype)
                    line.points = attrs.get("attr","").split(":")[4:5]==["1"]
                    line.custom_color = "user_color" in attrs
                    if rgb in PALETTE:
                        line.color_index = PALETTE.index(rgb)
                    if "alias" in attrs:
                        self.alias(l,attrs["alias"])
                    pane_lines[idx]=l
                for spec in pane.get("graph_measures",[]):
                    opts=list(spec.get("options",()))
                    if "ref_trace" in spec:
                        opts.extend(("-refline",pane_lines[spec["ref_trace"]]))
                    self.measure(pane_lines[spec["trace"]],spec["op"],opts)
                if xsig is not None:
                    src,si=xsig
                    self.set_x_variable(p,files[src].waves[si])
                    self.panels[p].limits=limits
            if first and not own_cursors:
                for slot,x in enumerate(cursors):
                    if x is not None:
                        self.put(self.cursors,Marker(first,x,slot))
            self.views[v].mode,self.views[v].group=mode,link.get("group","")
            self.views[v].link_range,self.views[v].link_cursors=link.get("range",True),link.get("cursors",True)
        if not plans:
            self.new()
        if warnings:
            self.viewer.status.configure(text="SX 已打开；以下设置未应用："+"、".join(warnings))

    def edit_panel(self, p):
        panel = self.panels[p]
        def apply(title,labels,limits,kind,axis_options,options):
            if kind in PLANES and any(not self.lines[l].pair for l in panel.lines):
                raise ValueError("复平面需要包含实部和虚部的源信号")
            if kind in ("eyediag","histogram") and any(self.lines[l].signal.kind=="bus" for l in panel.lines):
                raise ValueError("所选图表不接受总线信号")
            panel.title,panel.labels,panel.limits = title,labels,limits
            panel.kind,panel.axis_options,panel.options=kind,axis_options,options
            if kind!="linear":
                panel.xline=None
            self.schedule()
        return edit_panel(self.window,panel.title,panel.labels,panel.limits,panel.kind,panel.axis_options,panel.options,apply)

    def keep_note(self, p, note):
        self.panels[p].drawings.append(note)
        self.schedule()
        if note["kind"]=="text":
            self.serial += 1
            key = f"wvs_label_{self.serial}"
            self.labels[key] = p,note
            return key

    def add_label(self, p, text, x, y, *opts):
        options = dict(item.split("=",1) for item in opts)
        allowed = {"orient":("vert","horz"),"anchor":("on","off"),"font":("large","small"),
                   "border":("on","off"),"coordinate":("screen",)}
        if options.keys()-allowed.keys()-{"color"} or any(options[k] not in choices for k,choices in allowed.items() if k in options):
            raise ValueError("无效的标注选项")
        color = resolve_color(self.viewer.root,options.get("color","#ffd284"))
        return self.keep_note(p,dict(kind="text",text=text,x=number(x),y=number(y),color=color,
            vertical=options.get("orient")=="vert",anchor=options.get("anchor")=="on",large=options.get("font")=="large",
            border=options.get("border","on")=="on",space=options.get("coordinate","data")))

    def clear_label(self, label):
        p,note = self.labels.pop(label)
        if note in self.panels[p].drawings:
            self.panels[p].drawings.remove(note)
        self.schedule()

    def clear_labels(self, v):
        for p in self.views[v].panels:
            self.panels[p].drawings[:] = [n for n in self.panels[p].drawings if n["kind"]!="text"]
        for key in [k for k,(p,n) in self.labels.items() if self.panels[p].view==v]:
            del self.labels[key]
        self.schedule()

    def label_color(self, label, color):
        p,note = self.labels[label]
        if note not in self.panels[p].drawings:
            raise ValueError("标注已删除")
        note["color"] = resolve_color(self.viewer.root,color)
        self.schedule()

    def hcursor(self, p, w, y, *opts):
        if set(opts)-{"label","lock","signame","filename"}:
            raise ValueError("无效的水平游标选项")
        panel = self.panels[p]
        names = [line.signal.name for line in (self.lines[l] for l in panel.lines)
                 if line.wave==w or self.e.tk.call("string","match",w,line.signal.name)]
        if not names:
            raise ValueError("面板中没有匹配的信号")
        self.keep_note(p,dict(kind="hcursor",x=self.limits(p,"x")[0],y=number(y),color="#ffd284",
                              labels="label" in opts,locked="lock" in opts,signame="signame" in opts,
                              filename="filename" in opts,waves=names))

    def range_dialog(self,p):
        dialog=tk.Toplevel(self.window)
        dialog.title("面板完整范围")
        dialog.transient(self.window)
        fields={}
        for row,axis in enumerate(("x","y")):
            ttk.Label(dialog,text=axis.upper()+" 轴").grid(row=row,column=0,padx=6,pady=4)
            values=self.limits(p,axis,True)
            for i,val in enumerate(values):
                text=tk.StringVar(dialog,format(val,".12g"))
                ttk.Entry(dialog,width=14,textvariable=text).grid(row=row,column=i+1,padx=3,pady=4)
                fields[axis,i]=text
        def save():
            try:
                ranges={axis:tuple(number(fields[axis,i].get()) for i in (0,1)) for axis in ("x","y")}
                if any(a>=b for a,b in ranges.values()):
                    raise ValueError("完整范围上限应大于下限")
                for axis,bounds in ranges.items():
                    self.set_full(p,axis,*bounds)
                dialog.destroy()
            except ValueError as exc:
                messagebox.showerror("面板完整范围",str(exc),parent=dialog)
        ttk.Button(dialog,text="应用",command=save).grid(row=2,column=2,padx=5,pady=6,sticky="e")
        return dialog

    def graph_actions(self,menu,p,x,y):
        panel=self.panels[p]
        if self.views[panel.view].group:
            def toggle():
                panel.link_enabled=not panel.link_enabled
            menu.add_command(label="取消此面板联动" if panel.link_enabled else "联动此面板",command=toggle)
        if panel.kind in PLANES:
            def save_plane(options):
                panel.options=options
                self.schedule()
            plane_menu(menu,panel,save_plane)
        else:
            if panel.kind=="linear":
                visible=panel.axis_options.get("axis2")=="true"
                menu.add_command(label="电流使用左轴" if visible else "电流使用右轴",command=lambda:self.right_axis(p,"hide" if visible else "show"))
                if visible:
                    def label_right():
                        text=simpledialog.askstring("右轴标题","电流轴标题",initialvalue=panel.labels.get("y2",""),parent=self.window)
                        if text is not None:
                            self.axis_label(p,"y2",text)
                    menu.add_command(label="右轴标题…",command=label_right)
                menu.add_command(label="设置面板完整范围…",command=lambda:self.range_dialog(p))
            if self.zoom_history:
                menu.add_command(label="撤销上一次缩放",command=self.undo_zoom)
            menu.add_command(label="在此添加游标",command=lambda:self.cursor(p,x))
            menu.add_command(label="适合横轴",command=lambda:self.set_range(p,"x",*self.limits(p,"x",True)))
        for l in panel.lines:
            if self.lines[l].signal.kind=="bus":
                continue
            actions=tk.Menu(menu,tearoff=False)
            self.measure_commands(actions,p,l,x,y)
            for m,metric in self.measures.items():
                if metric.line==l and metric.op in ("fvst","jitter"):
                    actions.add_command(label="绘制交点直方图" if metric.op=="jitter" else "绘制选区频率和周期",
                                        command=lambda m=m:self.measure_distribution(m))
                if metric.line==l and metric.op in ("max","min","mean","average","rms","acrms","stddev","data","ydiff","peak2peak"):
                    for param in self.lines[l].file.data.sweep_parameters:
                        actions.add_command(label="绘制测量随 "+param+" 变化",command=lambda m=m,k=param:self.measure_parameter(m,k))
                if metric.line==l and metric.op in ("freq","duty","delay"):
                    label="绘制频率和周期随时间变化" if metric.op=="freq" else "绘制延迟随时间变化" if metric.op=="delay" else "绘制占空比随时间变化"
                    actions.add_command(label=label,command=lambda m=m:self.measure_versus(m,"-wv","new"))
            menu.add_cascade(label="测量 · "+self.lines[l].signal.name,menu=actions)
        selected=self.selected_lines.get(p)
        if selected:
            for label,copy in (("将所选轨道移至",False),("复制所选轨道到",True)):
                submenu=tk.Menu(menu,tearoff=False)
                for target,op in self.panels.items():
                    if p!=target:
                        dest=f"{self.views[op.view].name} · {op.title or str(op.row)+':'+str(op.col)}"
                        submenu.add_command(label=dest,command=lambda k=target,c=copy:self.transfer_with_feedback(selected,k,c))
                if submenu.index("end") is not None:
                    menu.add_cascade(label=label,menu=submenu)
            menu.add_command(label="移除所选轨道",command=lambda:self.delete_line(selected))
        if panel.kind=="linear" and panel.lines and any(self.lines[l].pair for l in panel.lines):
            submenu=tk.Menu(menu,tearoff=False)
            l=next(l for l in panel.lines if self.lines[l].pair)
            for mode,label in (("mag","幅值"),("db","幅值 (dB20)"),("db10","功率 (dB10)"),("phase","相位"),("real","实部"),("imag","虚部")):
                submenu.add_command(label=label,command=lambda m=mode:self.yview(l,m))
            menu.add_cascade(label="复数显示",menu=submenu)
        if panel.kind=="linear":
            def choose():
                choices=[(w,f"{self.e.file_of(w).path.name}  ·  {self.e.signal(w).name}") for w in self.e.waves if self.e.signal(w).kind!="bus"]
                return pick_x_signal(self.window,choices,lambda w:self.set_x_variable(p,w))
            menu.add_command(label="选择参数图横轴…",command=choose)
        def clear():
            for m in list(self.measures):
                if self.measures[m].line in panel.lines:
                    self.remove(self.measures,m)
        if any(m.line in panel.lines for m in self.measures.values()):
            menu.add_command(label="移除此面板的图形测量",command=clear)

    def set_x_variable(self, p, wave=None):
        panel=self.panels[p]
        if panel.kind!="linear":
            raise ValueError("参数横轴需要线性波形面板")
        if wave:
            if wave not in self.e.waves:
                candidates=[line.file for line in (self.lines[l] for l in panel.lines)]
                wave=next((w for file in candidates for w in file.waves if self.e.signal(w).name==wave),None)
                if wave is None:
                    raise ValueError("未找到横轴波形")
            sig=self.e.signal(wave)
            file=self.e.file_of(wave)
            if sig.kind=="bus":
                raise ValueError("横轴需要数值信号")
            for l in panel.lines:
                unit=self.lines[l].file.data.unit
                if unit!=file.data.unit and not (unit in TIME_SCALE and file.data.unit in TIME_SCALE):
                    raise ValueError("横轴及纵轴信号需要兼容的采样域")
            panel.xline=Line(p,wave,sig,file,self.e.scale(wave),PALETTE[0])
        else:
            panel.xline=None
        panel.limits.pop("x",None)
        self.schedule()

    def axis_type(self,p,axis,mode):
        mode=mode.lower()
        mode={"log10":"log","db20":"db"}.get(mode,mode)
        if mode not in SCALE_NAMES:
            raise ValueError("轴类型须为 linear、log10、db10、db20 或 dbm10")
        panel=self.panels[p]
        if mode in DB_MODES and (panel.kind!="linear" or any(self.lines[l].signal.kind!="analog" for l in panel.lines)):
            raise ValueError("分贝轴需要模拟波形面板")
        previous=panel.axis_options.get(axis+"axis","linear")
        if previous!=mode and (mode in DB_MODES or previous in DB_MODES):
            panel.limits.pop(axis,None)
        panel.axis_options[axis+"axis"]=mode
        self.schedule()

    def axis_attribute(self, p, axis, option, *values):
        panel=self.panels[p]
        if option in ("-grid","-scale"):
            attr=axis+("grid" if option=="-grid" else "axis")
            allowed=("on","off") if option=="-grid" else tuple(SCALE_NAMES)+("log10",)
            if values:
                if len(values)!=1 or values[0].lower() not in allowed:
                    raise ValueError("支持 "+" / ".join(allowed))
                if option=="-scale":
                    self.axis_type(p,axis,values[0])
                else:
                    panel.axis_options[attr]=values[0].lower()
                    self.schedule()
            result=panel.axis_options.get(attr,"linear" if option=="-scale" else "on")
            if option=="-scale":
                result=SCALE_NAMES.get(result,result)
        elif option=="-label":
            result=self.axis_label(p,axis,*values)
        elif option=="-range":
            if len(values)==2:
                self.set_range(p,axis,*values)
            elif values not in ((),("-min",),("-max",)):
                raise ValueError("请提供递增的最小值和最大值")
            result=" ".join(self.range(p,axis))
        else:
            raise ValueError("支持 -grid、-scale、-label 和 -range")
        return result+" "

    def panel_parameter(self, p, key, value=None):
        if value is None:
            if '=' not in key:raise ValueError('请提供面板属性与数值')
            key,value=key.split('=',1)
        if key=="hist_bin":key="bin_count"
        panel=self.panels[p]
        if panel.kind=="histogram" and key=="bin_count":
            value=int(value)
            if not 1<=value<=65536:
                raise ValueError("分箱数须在 1 至 65536 之间")
        elif panel.kind=="eyediag" and key in ("eye_width","start_time","stop_time"):
            value=number(value)
            if key=="eye_width" and value<=0:
                raise ValueError("眼图单位间隔须为正数")
        else:
            raise ValueError("本面板不支持该参数")
        from chart_axes import valid_parameters
        changed=dict(panel.options)
        changed[key]=value
        if not valid_parameters(panel.kind,changed):
            raise ValueError("请检查面板参数及起止范围")
        panel.options=changed
        self.schedule()

    def alternate_xlabel(self, p, value=None):
        panel = self.panels[p]
        if value is not None:
            panel.alternate_xlabel = value
            self.schedule()
        return panel.alternate_xlabel

    def axis_label(self, p, axis, value=None):
        panel = self.panels[p]
        if value is not None:
            panel.labels[axis] = value
            self.schedule()
        if axis in panel.labels:
            return panel.labels[axis]
        if not panel.lines or axis=="y2":
            return ""
        line = self.lines[panel.lines[0]]
        if axis=="x":
            if panel.xline is not None:
                return ""
            return "time(sec)" if line.file.data.unit in TIME_SCALE else line.file.data.unit
        return "V" if line.signal.name.lower().startswith("v(") else "A" if line.signal.name.lower().startswith("i(") else ""

    def highlight(self, *args):
        if len(args)==1:
            self.lines[args[0]].highlighted = True
        elif len(args)==2 and args[0]=="clear":
            self.lines[args[1]].highlighted = False
        else:
            raise ValueError("使用 sx_highlight_line ?clear? line")
        self.schedule()

    def line_property(self, l, option, value):
        if option!="-show_point" or value not in ("on","off","true","false"):
            raise ValueError("支持 -show_point on|off")
        self.lines[l].points = value in ("on","true")
        self.schedule()

    def resolve_waves(self, raw):
        parts = self.e.tk.splitlist(raw)
        if parts and all(w in self.e.waves for w in parts):
            return parts
        return self.e.match(raw)

    def signal_add_mode(self, mode=None):
        if mode is not None:
            if mode not in ("single","overlap"):
                raise ValueError("添加模式为 single 或 overlap")
            self.add_mode = mode
            return
        return self.add_mode.capitalize()

    def display_wave(self, v, w, *opts):
        if opts not in ((),("-auto_new_wv",)):
            raise ValueError("支持 -auto_new_wv")
        s = self.e.signal(w)
        self.line(self.panel(v,"linear" if s.kind=="analog" else "logic"),w)
        self.update(v)

    def display(self, raw, *opts):
        if set(opts)-{"-auto_new_wv","-noreload","-showalias"}:
            raise ValueError("支持 -auto_new_wv、-noreload 与 -showalias")
        waves = self.resolve_waves(raw)
        if self.active not in self.views:
            self.new()
        lines = []
        for w in waves:
            sig = self.e.signal(w)
            kind = "linear" if sig.kind=="analog" else "logic"
            panels = self.views[self.active].panels
            if self.add_mode=="overlap" and panels and self.panels[panels[-1]].kind==kind:
                p = panels[-1]
            else:
                p = self.panel(self.active,kind)
            lines.append(self.line(p,w))
        self.update(self.active)
        return tuple(lines)

    def clear_view(self):
        if self.active in self.views:
            for p in list(self.views[self.active].panels):
                self.delete_panel(p)



def pixel_samples(samples):
    """Keep first, last and both extrema in time order for each screen column."""
    def emit(bucket):
        chosen = {item[0]:item[1] for item in bucket}
        return [chosen[i] for i in sorted(chosen)]
    column = None
    bucket = []
    for i,point in enumerate(samples):
        if point is None:
            if bucket:
                yield from emit(bucket)
                bucket = []
            column = None
            yield None
            continue
        x = int(point[0])
        if x != column:
            if bucket:
                yield from emit(bucket)
            column = x
            bucket = [(i,point)]*4
        else:
            if point[1]<bucket[1][1][1]:
                bucket[1] = i,point
            if point[1]>bucket[2][1][1]:
                bucket[2] = i,point
            bucket[3] = i,point
    if bucket:
        yield from emit(bucket)


def native_style(attrs, index):
    """Decode the verified SX line-attribute components used by our chart."""
    parts = attrs.get("attr",f"{index}:0:1:0").split(":")
    if len(parts) not in (4,5):
        raise ValueError("无效的 SX 线条属性")
    rgb = PALETTE[int(parts[0]) % len(PALETTE)]
    if "user_color" in attrs:
        rgb = tuple(int(c) for c in attrs["user_color"].split(":"))
        if len(rgb)!=3 or min(rgb)<0 or max(rgb)>255:
            raise ValueError("无效的 SX 线条颜色")
    style = int(parts[3])
    if style not in range(len(DASH)):
        raise ValueError("无效的 SX 线型")
    return rgb,style,"thick" if parts[2]=="2" else "thin"


def open_measurement_chart(viewer):
    from batch_tcl import Interpreter
    indices=viewer.selected_indices() or sorted(viewer.highlighted)
    if not indices:
        messagebox.showinfo("交互测量面板","请先选择要测量的轨道。",parent=viewer.root)
        return
    viewer.capture()
    engine=getattr(viewer,"measurement_engine",None)
    if engine is None:
        engine=viewer.measurement_engine=Interpreter(viewer)
        viewer.measurement_views={}
    charts=engine.charts
    source=None
    for i,(name,data,state) in enumerate(viewer.runs):
        state=state or {}
        handle=next((h for h,f in engine.files.items() if f.data is data and len(f.waves)==len(data.signals)),None)
        if handle is None:
            handle=engine.add(Path(state.get("source_path",name)),state.get("source_plot",name),data)
        else:
            engine.files[handle].title=state.get("source_plot",name)
        if i==viewer.current:
            source=handle
    engine.current=source
    key=source,tuple(indices)
    v=viewer.measurement_views.get(key)
    if v in charts.views:
        charts.current(v)
        charts.show()
        return v
    initial=charts.initial
    v=initial if initial in charts.views and not charts.views[initial].panels else charts.new()
    charts.show()
    charts.current(v)
    charts.name(v,viewer.runs[viewer.current][0])
    charts.window.title("交互测量面板")
    groups={}
    file=engine.files[source]
    for i in indices:
        kind="linear" if file.data.signals[i].kind=="analog" else "logic"
        if kind not in groups:
            groups[kind]=charts.panel(v,kind)
        charts.line(groups[kind],file.waves[i])
    scale=engine.scale(file.waves[indices[0]])
    for p in groups.values():
        charts.set_range(p,"x",viewer.left*scale,viewer.right*scale)
        for x in viewer.cursors:
            if x is not None:
                charts.cursor(p,x*scale)
    viewer.measurement_views[key]=v
    charts.update(v)
    return v
