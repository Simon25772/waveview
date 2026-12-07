"""Render source-linked SX panel grids in the native named-layout editor."""
import math
from types import SimpleNamespace
import tkinter as tk

from analysis_tools import TIME_SCALE
from chart_axes import DB_MODES
from complex_charts import PLANES, pair_for, plane_menu
from cursor_tools import hit_cursor
from plot_notes import DrawingLayer, edit_panel, pick_x_signal
from graph_anchors import hit as hit_anchor, move as move_anchor
from tcl_views import number, ChartDrawing, Line, Marker, Measurement, Panel, View, native_style


class SourceGrid(ChartDrawing):
    def __init__(self, editor):
        self.editor = editor
        self.scale = TIME_SCALE.get(editor.unit,1.)
        self.file = SimpleNamespace(data=editor.runs[editor.run_index][1])
        self.hits,self.cache,self.monitors,self.measures = {},{},{},{}
        self.images = {}
        self.probes = {}
        self.drag = None
        self.measure_drag=None
        self.notes = DrawingLayer(editor.canvas,editor.refresh)
        self.notes.edit_panel = self.edit_panel
        self.notes.graph_actions = self.graph_actions

    def render(self):
        editor = self.editor
        v = "workspace"
        view = View(editor.tab["name"],editor.tab.get("sx_title",""),canvas=editor.canvas)
        view.notes_layer = self.notes
        self.views,self.panels,self.lines,self.cursors,self.aliases = {v:view},{},{},{},{}
        self.members = {}
        self.measures = {}
        self.measure_specs={}
        selected = []
        for i,s in enumerate(editor.signals):
            editor.table.item(str(i),text=s.name,image=editor.swatches[i%len(editor.swatches)])
        row_counts = {}
        panel_specs = []
        for i,pane in enumerate(editor.panels):
            attrs = pane.get("sx_panel",{})
            r,c = int(attrs.get("ridx",i)),int(attrs.get("cidx",0))
            groups = [[idx] for idx in pane["traces"]] if pane["mode"]=="stack" else [pane["traces"]]
            groups = groups or [[]]
            row_counts[r] = max(row_counts.get(r,1),len(groups))
            panel_specs.append((r,c,pane,groups))
        for r,c,pane,groups in panel_specs:
            for j,indices in enumerate(groups):
                p = f"panel_{len(view.panels)}"
                row = 1+sum(count for index,count in row_counts.items() if index<r)+j
                panel = Panel(v,pane.get("sx_kind","linear"),row,c+1,pane["name"])
                panel.options = dict(pane.get("parameters",{}))
                if "x_signal" in pane:
                    idx=pane["x_signal"]
                    panel.xline=Line(p,f"signal_{idx}",editor.signals[idx],self.file,self.scale,(0,0,0))
                panel.drawings = pane.setdefault("drawings",[])
                meta = pane.get("sx_panel",{})
                panel.axis_options={k:meta[k] for k in ("xaxis","yaxis","xgrid","ygrid","axis2") if k in meta}
                panel.labels = {a:meta[a+"label"] for a in ("x","y","y2") if a+"label" in meta}
                self.members[p] = pane
                self.panels[p] = panel
                view.panels.append(p)
                attrs = pane.get("sx_panel",{})
                for axis in ("x","y","ux","uy"):
                    if axis+"min" in attrs and axis+"max" in attrs:
                        limits = tuple(float(attrs[axis+t]) for t in ("min","max"))
                        if all(map(math.isfinite,limits)) and limits[0]<limits[1]:
                            panel.limits[axis] = limits
                for n,idx in enumerate(indices):
                    s = editor.signals[idx]
                    key = f"signal_{idx}"
                    style = pane.get("sx_attrs",{}).get(str(idx),{})
                    rgb,dash,width = native_style(style,n)
                    self.lines[key] = Line(p,key,s,self.file,self.scale,rgb,dash,width)
                    spec=pane.get("complex_lines",{}).get(str(idx))
                    if spec:
                        self.lines[key].pair=editor.signals[spec["real"]],editor.signals[spec["imag"]]
                        self.lines[key].base=spec["name"]
                        self.lines[key].projection=spec["mode"]
                    else:
                        self.lines[key].base,self.lines[key].pair=pair_for(self.file.data,s)
                        if self.lines[key].pair:
                            self.lines[key].projection={"Re":"real","Im":"imag","幅值":"mag","相位 °":"phase"}.get(s.name.rpartition(" · ")[2],"mag")
                    self.lines[key].sigtype=style.get("sigtype","")
                    self.lines[key].points = style.get("attr","").split(":")[4:5]==["1"]
                    panel.lines.append(key)
                    for spec in pane.get("graph_measures",[]):
                        if spec["trace"]==idx:
                            self.measure_specs[len(self.measures)]=spec
                            self.measures[len(self.measures)] = Measurement(key,spec["op"],tuple(spec.get("options",())),
                                    f"signal_{spec['ref_trace']}" if "ref_trace" in spec else None)
                    alias = style.get("alias") or s.name
                    self.aliases[key] = alias
                    selected.append(idx)
                    if rgb not in self.images:
                        swatch = tk.PhotoImage(master=editor.window,width=11,height=11)
                        swatch.put("#%02x%02x%02x"%rgb,to=(0,0,11,11))
                        self.images[rgb] = swatch
                    editor.table.item(str(idx),text=alias,image=self.images[rgb])
                for i,x in enumerate(editor.cursors):
                    if x is not None and panel.kind in ("linear","logic") and panel.xline is None and panel.axis_options.get("xaxis") not in DB_MODES:
                        self.cursors[(p,i)] = Marker(p,x*self.scale)
        editor.canvas.configure(scrollregion=(0,0,editor.canvas.winfo_width(),editor.canvas.winfo_height()))
        self.draw(v)
        editor.readouts(selected)
        for p,panel in self.panels.items():
            if panel.xline is None and panel.kind not in ("histogram","eyediag",*PLANES) and panel.axis_options.get("xaxis") not in DB_MODES:
                continue
            for l in panel.lines:
                idx=l.removeprefix("signal_")
                for name in ("a","b","delta"):
                    editor.table.set(idx,name,"—")
            if p in self.probes:
                x,y=self.probes[p]
                xa,ya=self.axis_maps[p]
                if xa.low<=x<=xa.high and ya.low<=y<=ya.high:
                    xx,yy=xa.pixel(x),ya.pixel(y)
                    editor.canvas.create_oval(xx-3,yy-3,xx+3,yy+3,outline="#ffdc7c",width=2)
                    editor.canvas.create_text(xx+5,yy-4,text=f"X {x:.5g}  Y {y:.5g}",anchor="sw",fill="#ffdc7c")

    def graph_actions(self,menu,p,x,y):
        pane=self.members[p]
        if self.panels[p].kind in PLANES:
            def save(options):
                pane["parameters"]=options
                self.editor.refresh()
            plane_menu(menu,self.panels[p],save)
        if self.panels[p].kind=="linear":
            def choose():
                def apply(idx):
                    if idx is None:
                        pane.pop("x_signal",None)
                    else:
                        pane["x_signal"]=idx
                    for key in ("xmin","xmax"):
                        pane.setdefault("sx_panel",{}).pop(key,None)
                    self.editor.refresh()
                return pick_x_signal(self.editor.window,[(i,s.name) for i,s in enumerate(self.editor.signals) if s.kind!="bus"],apply)
            menu.add_command(label="选择参数图横轴…",command=choose)
        for l in self.panels[p].lines:
            if self.lines[l].signal.kind=="bus":
                continue
            actions=tk.Menu(menu,tearoff=False)
            self.measure_commands(actions,p,l,x,y)
            menu.add_cascade(label="测量 · "+self.lines[l].signal.name,menu=actions)
        if pane.get("graph_measures"):
            def clear():
                pane["graph_measures"]=[]
                self.editor.refresh()
            menu.add_command(label="移除此面板的图形测量",command=clear)

    def measure(self,l,op,options):
        ref=None
        if "-refline" in options:
            pos=options.index("-refline")
            ref=options[pos+1]
            options=options[:pos]+options[pos+2:]
        self.measure_text(l,op,options=options,reference=ref)
        pane=self.members[self.lines[l].panel]
        idx=int(l.removeprefix("signal_"))
        pane.setdefault("graph_measures",[]).append(dict(trace=idx,op=op,options=list(options),**({"ref_trace":int(ref.removeprefix("signal_"))} if ref else {})))
        self.editor.refresh()

    def edit_panel(self, p):
        pane = self.members[p]
        panel = self.panels[p]
        def apply(title,labels,limits,kind,axis_options,options):
            if kind in PLANES:
                if any(not self.lines[l].pair for l in panel.lines):
                    raise ValueError("复平面需要包含实部和虚部的源信号")
                positions={id(sig):i for i,sig in enumerate(self.editor.signals)}
                for l in panel.lines:
                    line=self.lines[l]
                    if all(id(sig) in positions for sig in line.pair):
                        idx=l.removeprefix("signal_")
                        pane.setdefault("complex_lines",{})[idx]={"name":line.base,"mode":line.projection or "mag",
                            "real":positions[id(line.pair[0])],"imag":positions[id(line.pair[1])]}
            if kind in ("eyediag","histogram") and any(self.lines[l].signal.kind=="bus" for l in panel.lines):
                raise ValueError("所选图表不接受总线信号")
            if title.strip():
                if any(other is not pane and other["name"]==title for other in self.editor.panels):
                    raise ValueError("重复的面板名称")
                pane["name"] = title
            attrs = pane.setdefault("sx_panel",{})
            attrs.update({axis+"label":text for axis,text in labels.items()})
            attrs.update(axis_options)
            pane["sx_kind"],pane["parameters"]=kind,options
            for axis in ("x","y"):
                for i,attribute in enumerate(("min","max")):
                    key = axis+attribute
                    if axis in limits:
                        attrs[key] = format(limits[axis][i],".16g")
                    else:
                        attrs.pop(key,None)
            if kind!="linear":
                pane.pop("x_signal",None)
            if pane is self.editor.panels[0] and kind in ("linear","logic") and "x_signal" not in pane:
                bounds=limits.get("x",self.limits(p,"x",True))
                if bounds[0]<bounds[1]:
                    self.editor.left,self.editor.right = (x/self.scale for x in bounds)
            self.editor.sync_panel()
        return edit_panel(self.editor.window,pane["name"],panel.labels,panel.limits,panel.kind,panel.axis_options,panel.options,apply)

    def hit(self, event):
        for p,(box,limits) in self.hits.get("workspace",{}).items():
            if box[0]<=event.x<=box[2] and box[1]<=event.y<=box[3]:
                return p,box,limits
        return None

    def press(self, event):
        self.measure_drag=hit_anchor(self.editor.canvas,event,self.measures,self.lines,self.axis_maps,number)
        if self.measure_drag:
            return
        if self.notes.press(event):
            return
        hit = self.hit(event)
        if hit:
            p,box,limits = hit
            cursor_px = lambda x: self.axis_maps[p][0].pixel(x*self.scale)
            selected = hit_cursor(self.editor.cursors,event.x,limits[0]/self.scale,limits[1]/self.scale,
                                  cursor_px,self.editor.active.get())
            self.drag = p,box,limits,event.x,selected,self.axis_maps[p][0]

    def move(self, event, finish=False):
        if self.measure_drag:
            key,opt,offset=self.measure_drag
            if finish:
                self.measure_drag=None
            if key not in self.measures:
                return
            g=self.measures[key]
            line=self.lines[g.line]
            xa,ya=self.axis_maps[line.panel]
            anchor_line=self.lines.get(g.reference,line) if opt=="-x2" else line
            new=move_anchor(g,opt,xa.value(event.x),ya.value(event.y),anchor_line,number,offset)
            try:
                self.measure_text(g.line,g.op,options=new,reference=g.reference)
            except ValueError:
                return
            self.forget_readout(g)
            self.measure_specs[key]["options"]=list(new)
            self.editor.refresh()
            return
        if self.notes.move(event,finish):
            return
        if not self.drag:
            return
        p,box,limits,start,cursor,axis = self.drag
        dx = event.x-start
        if finish and abs(dx)<=3 and (self.panels[p].xline is not None or self.panels[p].axis_options.get("xaxis") in DB_MODES or self.panels[p].kind in ("eyediag","histogram",*PLANES)):
            self.probes[p]=(axis.value(event.x),self.axis_maps[p][1].value(event.y))
            self.drag=None
            self.editor.refresh()
            return
        if cursor is not None or (finish and abs(dx)<=3):
            fraction = max(0,min(1,(event.x-box[0])/(box[2]-box[0])))
            if cursor is None:
                cursor = self.editor.active.get()
            self.editor.active.set(cursor)
            self.editor.cursors[cursor] = axis.value(box[0]+fraction*(box[2]-box[0]))/self.scale
            self.editor.refresh()
        elif abs(dx)>3:
            self.set_bounds(p,(axis.value(box[0]-dx),axis.value(box[2]-dx)))
        if finish:
            self.drag = None

    def set_bounds(self, p, limits):
        if not all(map(math.isfinite,limits)) or limits[0]>=limits[1]:
            return
        pane = self.members[p]
        meta = pane.setdefault("sx_panel",{})
        meta["xmin"],meta["xmax"] = (format(x,".16g") for x in limits)
        linked=self.editor.runs[self.editor.run_index][2].get("navigation_link",{}).get("range",False)
        if (linked or pane is self.editor.panels[0]) and self.panels[p].kind in ("linear","logic") and not self.panels[p].xline and self.panels[p].axis_options.get("xaxis") not in DB_MODES:
            self.editor.left,self.editor.right = [x/self.scale for x in limits]
        self.editor.refresh()

    def zoom(self, factor, event=None):
        hits=self.hits.get("workspace",{})
        target=self.hit(event) if event else None
        if event and not target:
            return
        for p in ([target[0]] if target else hits):
            axis=self.axis_maps[p][0]
            if self.panels[p].kind in PLANES:
                self.members[p].setdefault("parameters",{})["radius"]=max(1e-12,min(1e12,axis.high*factor))
                self.editor.refresh()
                continue
            center=event.x if event else (axis.first+axis.last)/2
            self.set_bounds(p,tuple(axis.value(center+(end-center)*factor) for end in (axis.first,axis.last)))

    def fit(self):
        for p in self.members:
            if self.panels[p].kind in PLANES:
                self.members[p].setdefault("parameters",{}).pop("radius",None)
                self.editor.refresh()
                continue
            limits = self.limits(p,"x",True)
            if limits[0]<limits[1]:
                self.set_bounds(p,limits)
