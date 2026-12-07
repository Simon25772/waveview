"""Coordinate ranges and A/B cursors across linked runs and live layout windows."""
import math
import tkinter as tk
from tkinter import ttk

from analysis_tools import TIME_SCALE

FREQ={"hz":1.,"khz":1e3,"mhz":1e6,"ghz":1e9,"thz":1e12}


def unit_info(unit):
    if unit in TIME_SCALE:
        return "time",TIME_SCALE[unit]
    if unit.casefold() in FREQ:
        return "frequency",FREQ[unit.casefold()]
    return ("unit",unit),1.


def settings(view):
    return (view or {}).get("navigation_link",{})


def valid_settings(opts):
    return isinstance(opts,dict) and isinstance(opts.get("group",""),str) and all(
        type(opts.get(k,True)) is bool for k in ("range","cursors"))


class NavigationLinks:
    def __init__(self, viewer):
        self.v=viewer
        self.applying=False
        self.last={}
        self.window=None
        self.external={}

    def state(self, source):
        if source is self.v:
            i=self.v.current
            return self.v.runs[i] if i is not None else None
        if source.runs is self.v.runs and source.run_index<len(source.runs):
            return source.runs[source.run_index]
        return None

    @staticmethod
    def coordinates(source):
        return (source.left,source.right),tuple(source.cursors)

    def prime(self, source):
        run=self.state(source)
        if run is not None:
            self.last[(id(source),id(run))]=self.coordinates(source)

    def update(self, source):
        run=self.state(source)
        if run is None:
            return
        key=(id(source),id(run))
        now=self.coordinates(source)
        before=self.last.get(key)
        self.last[key]=now
        opts=settings(run[2])
        if self.applying or not opts.get("group") or not before or now==before:
            return
        bounds=now[0] if opts.get("range",True) and now[0]!=before[0] else None
        cursors=now[1] if opts.get("cursors",True) and now[1]!=before[1] else None
        self.broadcast(opts["group"],run[1].unit,bounds,cursors,source)

    def broadcast(self, group, unit, bounds=None, cursors=None, source=None):
        if self.applying or not group or (bounds is None and cursors is None):
            return
        family,factor=unit_info(unit)
        if bounds is not None and not (all(map(math.isfinite,bounds)) and bounds[0]<bounds[1]):
            return
        self.applying=True
        try:
            for i,run in enumerate(self.v.runs):
                opts=settings(run[2])
                kind,scale=unit_info(run[1].unit)
                if kind!=family or opts.get("group")!=group:
                    continue
                ratio=factor/scale
                window=getattr(self.v,"layout_windows",{}).get(id(run))
                live=[obj for obj in (self.v if i==self.v.current else None, window) if obj is not None]
                span=tuple(x*ratio for x in bounds) if bounds is not None and opts.get("range",True) else None
                cur=[None if x is None else x*ratio for x in cursors] if cursors is not None and opts.get("cursors",True) else None
                if span and not (all(map(math.isfinite,span)) and span[0]<span[1]):
                    span=None
                if cur is not None and any(x is not None and not math.isfinite(x) for x in cur):
                    cur=None
                if span is None and cur is None:
                    continue
                state=run[2]
                book=state.get("layouts")
                if span:
                    state["left"],state["right"]=span
                    if state.get("log") and span[0]<=0:
                        state["log"]=False
                    if book:
                        book["range"]=list(span)
                        # Imported panels carry individual absolute/SI limits. Only
                        # panels whose horizontal variable is the source axis link.
                        for tab in book["tabs"]:
                            for pane in tab["panels"]:
                                if self.time_panel(pane) and "sx_panel" in pane:
                                    sx_scale=TIME_SCALE.get(run[1].unit,1.)
                                    pane["sx_panel"].update(xmin=format(span[0]*sx_scale,".16g"),xmax=format(span[1]*sx_scale,".16g"))
                if cur is not None:
                    state["cursors"]=cur.copy()
                    if book:
                        book["cursors"]=cur.copy()
                        sx_scale=TIME_SCALE.get(run[1].unit,1.)
                        for tab in book["tabs"]:
                            for pane in tab["panels"]:
                                if self.time_panel(pane) and "sx_panel" in pane:
                                    for attr,value in zip(("xcur","mcur"),cur):
                                        if value is None:
                                            pane["sx_panel"].pop(attr,None)
                                        else:
                                            pane["sx_panel"][attr]=format(value*sx_scale,".16g")
                for obj in live:
                    if span:
                        if obj is self.v and obj is not source:
                            obj.remember_range()
                        obj.left,obj.right=span
                        if obj is self.v and span[0]<=0:
                            obj.log_x.set(False)
                    if cur is not None:
                        obj.cursors=cur.copy()
                    self.prime(obj)
                    if obj is not source:
                        if obj is self.v:
                            obj.draw()
                        else:
                            obj.refresh()
            for key,callback in list(self.external.items()):
                if key!=source:
                    callback(group,family,factor,bounds,cursors)
        finally:
            self.applying=False

    @staticmethod
    def time_panel(pane):
        from chart_axes import DB_MODES
        return pane.get("sx_panel",{}).get("xaxis") not in DB_MODES and pane.get("link_enabled",True) and pane.get("sx_kind","linear") in ("linear","logic") and "x_signal" not in pane

    def configure_run(self, run, group, rang=True, cursors=True):
        if run[2] is None:
            left,right=self.v.default_range(run[1])
            run[2]=dict(left=left,right=right,selected=list(range(min(4,len(run[1].signals)))),cursors=[None,None])
        if group:
            run[2]["navigation_link"]=dict(group=group.strip(),range=bool(rang),cursors=bool(cursors))
        else:
            run[2].pop("navigation_link",None)

    def open(self):
        if self.window and self.window.winfo_exists():
            self.window.lift()
            return self.window
        self.v.capture()
        win=self.window=tk.Toplevel(self.v.root)
        win.title("视图联动")
        win.geometry("625x390")
        f=ttk.Frame(win,padding=10)
        f.pack(fill="both",expand=True)
        table=ttk.Treeview(f,columns=("unit","group","mode"),selectmode="extended",height=8)
        table.heading("#0",text="数据集")
        for key,label,width in (("unit","横轴",65),("group","联动组",95),("mode","联动内容",130)):
            table.heading(key,text=label)
            table.column(key,width=width,stretch=False)
        table.pack(fill="both",expand=True)
        tools=ttk.Frame(f)
        tools.pack(fill="x",pady=6)
        ttk.Label(tools,text="联动组").pack(side="left")
        group=tk.StringVar(win,"A")
        ttk.Entry(tools,width=9,textvariable=group).pack(side="left",padx=4)
        rang=tk.BooleanVar(win,True)
        cursors=tk.BooleanVar(win,True)
        for name,var in (("横轴范围",rang),("游标 A/B",cursors)):
            ttk.Checkbutton(tools,text=name,variable=var).pack(side="left")
        def rows():
            keep=table.selection()
            for i,run in enumerate(self.v.runs):
                opts=settings(run[2])
                mode="、".join(val for key,val in (("range","缩放与平移"),("cursors","游标")) if opts.get(key)) if opts else ""
                item=dict(text=run[0],values=(run[1].unit,opts.get("group",""),mode))
                if table.exists(str(i)):
                    table.item(str(i),**item)
                else:
                    table.insert("","end",iid=str(i),**item)
            table.selection_set([k for k in keep if table.exists(k)])
        def assign(which):
            self.v.capture()
            ids=list(map(int,table.selection()))
            current=self.v.current
            if which=="all" and current is not None:
                family=unit_info(self.v.runs[current][1].unit)[0]
                ids=[i for i,run in enumerate(self.v.runs) if unit_info(run[1].unit)[0]==family]
            label=group.get().strip()
            if which!="off" and (not label or not (rang.get() or cursors.get())):
                return
            for i in ids:
                self.configure_run(self.v.runs[i],"" if which=="off" else label,rang.get(),cursors.get())
            if which!="off" and ids:
                first=current if current in ids else ids[0]
                _,data,state=self.v.runs[first]
                self.broadcast(label,data.unit,(state["left"],state["right"]) if rang.get() else None,
                               state["cursors"] if cursors.get() else None)
            rows()
        buttons=ttk.Frame(f)
        buttons.pack(fill="x")
        for label,mode in (("联动所选","add"),("联动当前单位的全部数据集","all"),("取消所选联动","off")):
            ttk.Button(buttons,text=label,command=lambda m=mode:assign(m)).pack(side="left",padx=2)
        rows()
        if self.v.current is not None:
            table.selection_set(str(self.v.current))
        return win
