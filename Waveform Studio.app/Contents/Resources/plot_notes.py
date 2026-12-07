"""Editable waveform drawings in data coordinates, with canvas hit testing."""
from dataclasses import dataclass
import math
import tkinter as tk
from tkinter import colorchooser, simpledialog

from monitors import crossings

SHAPES = {"text","line","arrow","rectangle","cross","hcursor"}
SEGMENTS = {"line","arrow","rectangle"}
GOLD = "#ffd284"


def valid_notes(notes):
    if not isinstance(notes,list):
        return False
    try:
        for note in notes:
            kind = note["kind"]
            keys = ("x","y","x2","y2") if kind in SEGMENTS else ("x","y")
            if (kind not in SHAPES or not all(type(note[k]) in (int,float) and math.isfinite(note[k]) for k in keys)
                or not isinstance(note.get("text",""),str) or not isinstance(note.get("color",GOLD),str)
                or note.get("space","data") not in ("screen","data")):
                return False
            color = note.get("color",GOLD)
            if len(color)!=7 or color[0]!="#":
                return False
            int(color[1:],16)
        return True
    except (ValueError,TypeError,KeyError):
        return False


def resolve_color(widget, raw):
    if ":" in raw:
        pieces = raw.lstrip("#").split(":")
        hexadecimal = raw.startswith("#") or any(any(c.lower() in "abcdef" for c in part) or len(part)>3 for part in pieces)
        rgb = [int(p,16 if hexadecimal else 10) for p in pieces]
        if hexadecimal and any(len(p)>2 for p in pieces):
            rgb = [round(255*n/65535) for n in rgb]
        if len(rgb)!=3 or min(rgb)<0 or max(rgb)>255:
            raise ValueError("无效的 RGB 颜色")
        return "#%02x%02x%02x"%tuple(rgb)
    try:
        return "#%02x%02x%02x"%tuple(v//257 for v in widget.winfo_rgb(raw))
    except tk.TclError as exc:
        raise ValueError("无法识别颜色 "+raw) from exc


@dataclass
class Region:
    notes: list
    box: tuple
    forward: object
    inverse: object
    traces: tuple


class DrawingLayer:
    def __init__(self, canvas, refresh):
        self.canvas = canvas
        self.refresh = refresh
        self.regions = {}
        self.targets = {}
        self.edit_panel = self.graph_actions = None
        self.cross_cache = {}
        self.drag = None
        self.pending = None

    def begin(self):
        self.regions.clear()
        self.targets.clear()

    def region(self, key, notes, box, project, unproject, traces=()):
        region = Region(notes,box,project,unproject,tuple(traces))
        self.regions[key] = region
        for note in notes:
            self.paint(key,region,note)

    def paint(self, key, region, note):
        c = self.canvas
        color = note.get("color",GOLD)
        kind = note["kind"]
        project = (lambda x,y:(x,y)) if note.get("space")=="screen" else region.forward
        x,y = project(note["x"],note["y"])
        if x is None or y is None or not math.isfinite(x) or not math.isfinite(y):
            return
        left,top,right,bottom = region.box
        if not left<=x<=right or not top<=y<=bottom:
            if kind=="hcursor" and not top<=y<=bottom:
                return
            if kind not in SEGMENTS | {"hcursor"} and note.get("space")!="screen":
                return
        keytag = f"note_{id(note)}"
        tags = ("drawing",keytag)
        self.targets[keytag] = key,note
        text = note.get("text","")
        if kind in SEGMENTS:
            x2,y2 = project(note["x2"],note["y2"])
            if x2 is None or y2 is None:
                return
            if x<left and x2<left or x>right and x2>right or y<top and y2<top or y>bottom and y2>bottom:
                return
            x,x2 = (min(right,max(left,n)) for n in (x,x2))
            y,y2 = (min(bottom,max(top,n)) for n in (y,y2))
            if kind=="rectangle":
                c.create_rectangle(x,y,x2,y2,outline=color,width=2,tags=tags)
            else:
                c.create_line(x,y,x2,y2,fill=color,width=2,arrow="last" if kind=="arrow" else "none",tags=tags)
            for xx,yy,part in ((x,y,"start"),(x2,y2,"end")):
                c.create_oval(xx-2,yy-2,xx+2,yy+2,fill=color,outline="",tags=tags+(part,))
            if text:
                c.create_text(x2,y2-4,text=text,anchor="s",fill=color,tags=tags)
        elif kind=="text":
            size = 15 if note.get("large") else 11
            if note.get("anchor"):
                c.create_oval(x-3,y-3,x+3,y+3,fill=color,outline="",tags=tags)
                c.create_line(x,y,x+6,y-6,fill=color,tags=tags)
            item = c.create_text(x+5,y-4,text=text,anchor="sw",fill=color,angle=90 if note.get("vertical") else 0,
                                 font=("TkDefaultFont",size),tags=tags)
            if note.get("border"):
                bounds = c.bbox(item)
                c.create_rectangle(*bounds,outline=color,tags=tags)
        else:
            c.create_line(left,y,right,y,fill=color,dash=(5,3),tags=tags)
            if kind=="cross":
                c.create_line(x,top,x,bottom,fill=color,dash=(5,3),tags=tags)
                c.create_oval(x-3,y-3,x+3,y+3,fill=color,outline="",tags=tags)
            label = text or (f"X {note['x']:.6g}   Y {note['y']:.6g}" if kind=="cross" else f"Y {note['y']:.6g}")
            c.create_text(right-4,y-3,text=label,anchor="se",fill=color,tags=tags)
            if kind=="hcursor" and note.get("labels"):
                ax,_ = region.inverse(left,y)
                bx,_ = region.inverse(right,y)
                for sig,scale,filename in region.traces:
                    if note.get("waves") and sig.name not in note["waves"]:
                        continue
                    previous = -math.inf
                    signature = (id(sig),len(sig.time),note["y"],ax/scale,bx/scale)
                    if signature not in self.cross_cache:
                        if len(self.cross_cache)>=12:
                            self.cross_cache.clear()
                        self.cross_cache[signature] = crossings(sig,note["y"],ax/scale,bx/scale)
                    for t in self.cross_cache[signature]:
                        xx,_ = project(t*scale,note["y"])
                        if xx<previous+6:
                            continue
                        previous = xx
                        label = f"{t*scale:.5g}"
                        if note.get("signame"):
                            label += " "+sig.name
                        if note.get("filename"):
                            label += " "+filename
                        c.create_oval(xx-2,y-2,xx+2,y+2,fill=color,outline="",tags=tags)
                        c.create_text(xx,y+4,text=label,anchor="n",fill=color,tags=tags)

    def event_xy(self, event):
        return self.canvas.canvasx(event.x),self.canvas.canvasy(event.y)

    def region_at(self, x, y):
        return next((key for key,r in self.regions.items() if r.box[0]<=x<=r.box[2] and r.box[1]<=y<=r.box[3]),None)

    def hit(self, x, y):
        for item in reversed(self.canvas.find_overlapping(x-4,y-4,x+4,y+4)):
            tags = self.canvas.gettags(item)
            for tag in tags:
                if tag in self.targets:
                    return *self.targets[tag],("end" if "end" in tags else "start" if "start" in tags else "body")
        return None

    def add_at(self, key, kind, x, y, text=""):
        region = self.regions[key]
        a,b = region.inverse(x,y)
        if a is None or b is None:
            return
        note = dict(kind=kind,x=a,y=b,color=GOLD,text=text)
        if kind in SEGMENTS:
            note.update(x2=a,y2=b)
            self.pending = key,note
        elif kind=="hcursor":
            note["labels"] = True
        region.notes.append(note)
        self.refresh()
        return note

    def press(self, event):
        x,y = self.event_xy(event)
        if self.pending:
            key,note = self.pending
            if key in self.regions:
                note["x2"],note["y2"] = self.regions[key].inverse(x,y)
            self.pending = None
            self.refresh()
            return True
        hit = self.hit(x,y)
        if hit and not hit[1].get("locked"):
            key,note,part = hit
            self.drag = key,note,part,x,y,dict(note)
            return True
        return False

    def move(self, event, finish=False):
        if not self.drag:
            return False
        key,note,part,sx,sy,original = self.drag
        r = self.regions.get(key)
        if r is None:
            self.drag = None
            return False
        x,y = self.event_xy(event)
        project = (lambda a,b:(a,b)) if note.get("space")=="screen" else r.forward
        unproject = (lambda a,b:(a,b)) if note.get("space")=="screen" else r.inverse
        keys = ["","2"] if note["kind"] in SEGMENTS and part=="body" else ["2" if part=="end" else ""]
        for suffix in keys:
            kx,ky = "x"+suffix,"y"+suffix
            ox,oy = project(original[kx],original[ky])
            xx,yy = unproject(min(r.box[2],max(r.box[0],ox+x-sx)),min(r.box[3],max(r.box[1],oy+y-sy)))
            if xx is not None and yy is not None:
                note[kx],note[ky] = xx,yy
        if finish:
            self.drag = None
        self.refresh()
        return True

    def menu_items(self, menu, key, x, y):
        hit = self.hit(x,y)
        if hit:
            _,note,_ = hit
            def edit():
                text = simpledialog.askstring("编辑标注","文本",initialvalue=note.get("text",""),parent=self.canvas)
                if text is not None:
                    note["text"] = text
                    self.refresh()
            def recolor():
                _,value = colorchooser.askcolor(color=note.get("color",GOLD),parent=self.canvas)
                if value:
                    note["color"] = value
                    self.refresh()
            def delete():
                self.regions[hit[0]].notes.remove(note)
                self.refresh()
            menu.add_command(label="编辑标注文字…",command=edit)
            menu.add_command(label="标注颜色…",command=recolor)
            menu.add_command(label="删除此标注",command=delete)
            menu.add_separator()
        def text_note():
            text = simpledialog.askstring("文字标注","文本",parent=self.canvas)
            if text:
                self.add_at(key,"text",x,y,text)
        menu.add_command(label="添加文字标注…",command=text_note)
        for label,kind in (("绘制箭头（点击终点）","arrow"),("绘制线段（点击终点）","line"),
                           ("绘制矩形（点击对角）","rectangle"),("添加十字游标","cross"),("标出水平交点","hcursor")):
            menu.add_command(label=label,command=lambda k=kind:self.add_at(key,k,x,y))

    def popup(self, event):
        x,y = self.event_xy(event)
        key = self.region_at(x,y)
        if key is None:
            return
        menu = tk.Menu(self.canvas,tearoff=False)
        self.menu_items(menu,key,x,y)
        if self.graph_actions:
            menu.add_separator()
            self.graph_actions(menu,key,*self.regions[key].inverse(x,y))
        if self.edit_panel:
            menu.add_separator()
            menu.add_command(label="面板设置…",command=lambda:self.edit_panel(key))
        menu.bind("<Unmap>",lambda e:menu.after_idle(menu.destroy))
        try:
            menu.tk_popup(event.x_root,event.y_root)
        finally:
            menu.grab_release()
        return "break"


class MainDrawings(DrawingLayer):
    def __init__(self, viewer):
        self.viewer = viewer
        super().__init__(viewer.canvas,viewer.draw)
        self.rows = {}

    def load(self, by_signal):
        self.rows = by_signal
        self.pending = self.drag = None
        self.begin()

    def paint_rows(self, indices):
        v = self.viewer
        self.begin()
        rows = {idx:n for n,idx in enumerate(indices)}
        for idx in indices:
            axis = v.monitors.row_axis(idx,rows)
            if axis is None:
                continue
            _,top,bottom = axis
            box = (v.GUTTER,top,v.GUTTER+v.width,bottom)
            def project(x,y,i=idx):
                return v.position(x) if not v.log_x.get() or x>0 else None,v.monitors.y_coord(i,y,rows)
            def inverse(x,y,i=idx):
                return v.to_time(x),v.monitors.y_value(i,y)
            notes = self.rows.setdefault(str(idx),[])
            self.region(idx,notes,box,project,inverse,[(v.data.signals[idx],1.,v.filename.cget("text"))])


def edit_panel(parent, title, labels, limits, kind, axes, params, apply):
    from tkinter import messagebox, ttk
    window = tk.Toplevel(parent)
    window.title("面板设置")
    window.transient(parent.winfo_toplevel())
    frame = ttk.Frame(window,padding=12)
    frame.pack(fill="both",expand=True)
    fields = {}
    rows = [("标题","title",title),("横轴标签","x",labels.get("x","")),("纵轴标签","y",labels.get("y",""))]
    for axis,caption in (("x","横轴范围"),("y","纵轴范围")):
        bounds = limits.get(axis)
        rows.append((caption+"（留空为自动）",axis+"range","" if bounds is None else " ".join(f"{v:.15g}" for v in bounds)))
    for index,(name,key,value) in enumerate(rows):
        ttk.Label(frame,text=name).grid(row=index,column=0,sticky="w",pady=3)
        entry = tk.StringVar(value=value,master=window)
        fields[key] = entry
        ttk.Entry(frame,textvariable=entry,width=27).grid(row=index,column=1,sticky="ew",padx=4)
    kinds={"线性波形":"linear","逻辑波形":"logic","直方图":"histogram","眼图":"eyediag","极坐标":"polar","Smith 圆图":"smith"}
    choice=tk.StringVar(window,next((k for k,v in kinds.items() if v==kind),"线性波形"))
    yrow=len(rows)
    ttk.Label(frame,text="图表类型").grid(row=yrow,column=0,sticky="w")
    picker=ttk.Combobox(frame,state="readonly",textvariable=choice,values=list(kinds))
    picker.grid(row=yrow,column=1,sticky="ew")
    controls={}
    for offset,axis in enumerate(("x","y"),1):
        line=ttk.Frame(frame)
        line.grid(row=yrow+offset,column=0,columnspan=2,sticky="w",pady=2)
        from chart_axes import SCALE_NAMES
        mode=tk.StringVar(window,SCALE_NAMES.get(axes.get(axis+"axis","linear"),"linear"))
        grid=tk.BooleanVar(window,axes.get(axis+"grid")!="off")
        ttk.Label(line,text=axis.upper()+" 刻度").pack(side="left")
        ttk.Combobox(line,width=9,state="readonly",values=("linear","log","dB10","dB20","dBm10"),textvariable=mode).pack(side="left",padx=4)
        ttk.Checkbutton(line,text="显示网格",variable=grid).pack(side="left")
        controls[axis]=mode,grid
    parameter=tk.StringVar(window)
    label=ttk.Label(frame)
    entry=ttk.Entry(frame,textvariable=parameter)
    label.grid(row=yrow+3,column=0,sticky="w")
    entry.grid(row=yrow+3,column=1,sticky="ew")
    def parameter_mode(event=None):
        selected=kinds[choice.get()]
        if event:
            fields["xrange"].set("")
            fields["yrange"].set("")
        if selected=="histogram":
            label.configure(text="直方图分箱数")
            parameter.set(str(params.get("bin_count",20)))
        elif selected=="eyediag":
            label.configure(text="单位间隔 (s，可留空)")
            parameter.set(str(params.get("eye_width","")))
        else:
            label.configure(text="")
            parameter.set("")
        entry.configure(state="normal" if selected in ("histogram","eyediag") else "disabled")
    picker.bind("<<ComboboxSelected>>",parameter_mode)
    parameter_mode()
    def save():
        ranges = {}
        try:
            for axis in ("x","y"):
                text = fields[axis+"range"].get().strip()
                if text:
                    a,b = (float(x) for x in text.split())
                    if not math.isfinite(a) or not math.isfinite(b) or a>=b:
                        raise ValueError()
                    ranges[axis] = a,b
            selected=kinds[choice.get()]
            options=dict(params) if selected==kind else {}
            if selected=="histogram":
                bins=int(parameter.get())
                if not 1<=bins<=65536:
                    raise ValueError()
                options["bin_count"]=bins
            elif selected=="eyediag":
                options.pop("eye_width",None)
                if parameter.get().strip():
                    width=float(parameter.get())
                    if not math.isfinite(width) or width<=0:
                        raise ValueError()
                    options["eye_width"]=width
            axis_options={}
            for axis,(mode,grid) in controls.items():
                axis_options[axis+"axis"]="db" if mode.get()=="dB20" else mode.get().lower()
                if selected!="linear" and mode.get().startswith("dB"):
                    raise ValueError()
                axis_options[axis+"grid"]="on" if grid.get() else "off"
            apply(fields["title"].get(),{k:fields[k].get() for k in ("x","y")},ranges,selected,axis_options,options)
        except ValueError:
            messagebox.showerror("面板设置","每个范围需要两个递增的有限数值。",parent=window)
            return
        window.destroy()
    ttk.Button(frame,text="应用",command=save).grid(row=yrow+4,column=1,sticky="e",pady=5)
    window.bind("<Return>",lambda e:save())
    return window


def pick_x_signal(parent, choices, apply):
    from tkinter import ttk
    win=tk.Toplevel(parent)
    win.title("选择参数图横轴")
    win.transient(parent.winfo_toplevel())
    frame=ttk.Frame(win,padding=10)
    frame.pack(fill="both",expand=True)
    ttk.Label(frame,text="横轴使用此信号的瞬时值").pack(anchor="w")
    names=[f"{i+1} · {label}" for i,(key,label) in enumerate(choices)]
    picker=ttk.Combobox(frame,values=names,state="readonly",width=42)
    picker.pack(fill="x",pady=6)
    if choices:
        picker.current(0)
    def choose(key):
        try:
            apply(key)
        except ValueError as exc:
            from tkinter import messagebox
            messagebox.showerror("参数横轴",str(exc),parent=win)
            return
        win.destroy()
    bar=ttk.Frame(frame)
    bar.pack(fill="x")
    ttk.Button(bar,text="恢复采样横轴",command=lambda:choose(None)).pack(side="left")
    if choices:
        ttk.Button(bar,text="应用",command=lambda:choose(choices[picker.current()][0])).pack(side="right")
    return win
