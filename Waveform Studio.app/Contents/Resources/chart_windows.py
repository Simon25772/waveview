"""Window docking, chart navigation and source-domain linking for Tk waveform views."""
import math
from dataclasses import replace
from types import SimpleNamespace
import tkinter as tk
from tkinter import messagebox, ttk

from analysis_tools import TIME_SCALE
from chart_axes import DB_MODES
from navigation_links import unit_info
from plot_notes import DrawingLayer


class ChartWindows:
    def setup_windows(self):
        self.axis_maps = {}
        self.publishing = None
        self.navigation_drag = None
        self.tab_drag = None
        self.pick_request=None
        self.trace_drag=None
        self.selected_lines={}

    def setup_tabs(self):
        self.tabs.bind("<<NotebookTabChanged>>", self.changed)
        self.tabs.bind("<ButtonPress-1>", self.tab_press, add="+")
        self.tabs.bind("<B1-Motion>", self.tab_move, add="+")
        self.tabs.bind("<ButtonRelease-1>", lambda e: setattr(self, "tab_drag", None), add="+")
        self.tabs.bind("<Button-3>", self.tab_menu)
        self.tabs.bind("<Control-Button-1>", self.tab_menu)
        if self.tabs.tk.call("tk", "windowingsystem") == "aqua":
            self.tabs.bind("<Button-2>", self.tab_menu)
        hub = self.viewer.navigation
        hub.external[self] = self.receive_navigation
        def cleanup(event):
            if event.widget is self.window:
                hub.external.pop(self, None)
        self.window.bind("<Destroy>", cleanup, add="+")

    def mount_canvas(self, v, parent):
        view = self.views[v]
        c = view.canvas = tk.Canvas(parent, background="#18232e", highlightthickness=0)
        c.pack(fill="both", expand=True)
        layer = view.notes_layer = DrawingLayer(c, self.schedule)
        layer.edit_panel, layer.graph_actions = self.edit_panel, self.graph_actions
        c.bind("<Button-3>", layer.popup)
        c.bind("<Control-Button-1>", layer.popup)
        if c.tk.call("tk", "windowingsystem") == "aqua":
            c.bind("<Button-2>", layer.popup)
        c.bind("<Escape>",lambda e:self.cancel_pick())
        c.bind("<Configure>", lambda e: self.schedule())
        c.bind("<Button-1>", lambda e: self.click(v,e))
        c.bind("<B1-Motion>", lambda e: self.motion(v,e))
        c.bind("<ButtonRelease-1>", lambda e: self.release(v,e))
        c.bind("<Shift-Button-1>", lambda e: self.begin_navigation(v,e,"zoom"))
        c.bind("<Alt-Button-1>", lambda e: self.begin_navigation(v,e,"pan"))
        c.bind("<MouseWheel>", lambda e: self.wheel(v,e,.8 if e.delta>0 else 1.25))
        c.bind("<Button-4>", lambda e: self.wheel(v,e,.8))
        c.bind("<Button-5>", lambda e: self.wheel(v,e,1.25))

    def detach(self, v):
        view = self.views[v]
        if view.floating:
            view.floating.lift()
            return
        view.canvas.destroy()
        floating = view.floating = tk.Toplevel(self.viewer.root)
        floating.title(view.name)
        floating.geometry("780x475")
        floating.protocol("WM_DELETE_WINDOW",lambda:self.dock(v))
        bar = ttk.Frame(floating, padding=4)
        bar.pack(fill="x")
        ttk.Button(bar,text="停靠",command=lambda:self.dock(v)).pack(side="right")
        ttk.Button(bar,text="设置联动组…",command=lambda:self.link_dialog(v)).pack(side="right")
        ttk.Button(view.page,text="显示独立窗口",command=floating.lift).pack(pady=(16,4))
        ttk.Button(view.page,text="停靠到此标签",command=lambda:self.dock(v)).pack()
        self.mount_canvas(v,floating)
        if self.tabs.select()==str(view.page):
            other=next((o for o in self.views.values() if o is not view and not o.floating),None)
            if other:
                self.tabs.select(other.page)
                self.tabs.update_idletasks()
        floating.bind("<FocusIn>",lambda e:self.activate(v))
        self.activate(v)

    def dock(self, v):
        view = self.views[v]
        if not view.floating:
            return
        if self.pick_request and self.pick_request[0]==v:
            self.cancel_pick()
        window,view.floating = view.floating,None
        window.destroy()
        for child in view.page.winfo_children():
            child.destroy()
        self.mount_canvas(v,view.page)
        self.current(v)

    def cancel_pick(self):
        if self.pick_request:
            self.pick_request[1].set("NULL")

    def select_line(self,v):
        if not any(self.panels[p].lines for p in self.views[v].panels):
            raise ValueError("视图没有可选择的轨道")
        if self.pick_request:
            raise ValueError("正在选择另一条轨道")
        self.current(v)
        c=self.views[v].canvas
        win=c.winfo_toplevel()
        value=tk.StringVar(c,"")
        self.pick_request=v,value
        title=win.title()
        win.title(title+" · 点击波形或图例以选取轨道，Esc 取消")
        c.configure(cursor="crosshair")
        c.focus_set()
        destroyed=c.bind("<Destroy>",lambda e:self.cancel_pick(),add="+")
        try:
            win.wait_variable(value)
            return value.get()
        finally:
            self.pick_request=None
            if c.winfo_exists():
                c.unbind("<Destroy>",destroyed)
                c.configure(cursor="")
            if win.winfo_exists():
                win.title(title)

    def get_selected_line(self,p):
        if p not in self.panels and p not in self.views:
            raise ValueError("需要面板句柄")
        return self.selected_lines.get(p,"")

    def hit_trace(self,view,event):
        canvas=view.canvas
        for item in reversed(canvas.find_overlapping(event.x-3,event.y-3,event.x+3,event.y+3)):
            tags=canvas.gettags(item)
            l=next((t for t in tags if t in self.lines),None)
            if l:
                return l,"legend" in tags
        return None,False

    def trace_press(self,v,event):
        l,legend=self.hit_trace(self.views[v],event)
        if self.pick_request:
            if l and self.pick_request[0]==v:
                self.pick_request[1].set(l)
            return True
        if l:
            p=self.lines[l].panel
            self.selected_lines[p]=l
            self.views[v].selected=self.views[v].focus=p
            if legend:
                self.trace_drag=(l,event.x_root,event.y_root)
                self.schedule()
                return True
        return False

    def trace_release(self,event):
        if not self.trace_drag:
            return False
        l,x,y=self.trace_drag
        self.trace_drag=None
        if abs(event.x_root-x)+abs(event.y_root-y)<5:
            return True
        widget=self.window.winfo_containing(event.x_root,event.y_root)
        for v,view in self.views.items():
            if widget==view.canvas:
                e=SimpleNamespace(x=event.x_root-widget.winfo_rootx(),y=event.y_root-widget.winfo_rooty())
                p=self.hit_panel(v,e)
                if p and p!=self.lines[l].panel:
                    self.transfer_with_feedback(l,p,bool(event.state & 4))
                break
        return True

    def transfer_with_feedback(self,l,p,copy):
        try:
            self.transfer(l,p,copy)
        except ValueError as exc:
            messagebox.showerror("移动或复制轨道",str(exc),parent=self.views[self.panels[p].view].canvas)

    def transfer(self,l,p,copy=False):
        src=self.panels[self.lines[l].panel]
        dest=self.panels[p]
        if src is dest:
            return
        keyset={l}
        # Keep a differential measurement attached to its two anchors on transfer.
        while True:
            linked={key for m in self.measures.values() if m.reference and (m.line in keyset or m.reference in keyset)
                    for key in (m.line,m.reference)}
            if linked<=keyset:
                break
            keyset|=linked
        keys=[key for key in src.lines if key in keyset]
        all_keys=dest.lines+keys
        if dest.xline:
            units={dest.xline.file.data.unit}
        else:
            units=set()
        units.update(self.lines[key].file.data.unit for key in all_keys)
        if len(units)>1 and not units.issubset(TIME_SCALE):
            raise ValueError("目标面板的横轴单位不兼容")
        if dest.kind in ("polar","smith") and any(not self.lines[key].pair for key in all_keys):
            raise ValueError("复平面需要完整的复数信号")
        if dest.kind in ("histogram","eyediag") and any(self.lines[key].signal.kind=="bus" for key in keys):
            raise ValueError("目标面板需要数值信号")
        if any(dest.axis_options.get(k) in DB_MODES for k in ("xaxis","yaxis")) and any(self.lines[key].signal.kind!="analog" for key in keys):
            raise ValueError("分贝轴需要模拟信号")
        if copy:
            mapping={key:self.put(self.lines,replace(self.lines[key],panel=p)) for key in keys}
            dest.lines.extend(mapping.values())
            for metric in list(self.measures.values()):
                if metric.line in mapping:
                    self.put(self.measures,replace(metric,line=mapping[metric.line],reference=mapping.get(metric.reference)))
            selected=mapping[l]
        else:
            old=self.lines[l].panel
            self.selected_lines.pop(old,None)
            for key in keys:
                src.lines.remove(key)
                self.lines[key].panel=p
            dest.lines.extend(keys)
            selected=l
        self.selected_lines[p]=selected
        self.views[dest.view].selected=self.views[dest.view].focus=p
        self.schedule()

    def activate(self, v):
        if v in self.views:
            self.active = v
            self.schedule()

    def tab_at(self, event):
        try:
            idx = self.tabs.index(f"@{event.x},{event.y}")
            page = self.tabs.tabs()[idx]
        except tk.TclError:
            return None
        return next((k for k,view in self.views.items() if str(view.page)==page),None)

    def tab_press(self,event):
        self.tab_drag=(self.tab_at(event),event.x)

    def tab_move(self,event):
        if self.tab_drag:
            v,start=self.tab_drag
            target=self.tab_at(event)
            if v and target and target!=v and abs(event.x-start)>7:
                self.tabs.insert(self.tabs.index(self.views[target].page), self.views[v].page)
                order={str(obj.page):key for key,obj in self.views.items()}
                self.views={order[page]:self.views[order[page]] for page in self.tabs.tabs()}
                self.tabs.select(self.views[v].page)
                self.tab_drag=(v,event.x)

    def tab_menu(self,event):
        v=self.tab_at(event)
        if not v:
            return
        self.current(v)
        view=self.views[v]
        menu=tk.Menu(self.tabs,tearoff=False)
        menu.add_command(label="停靠窗口" if view.floating else "独立窗口",command=lambda:self.dock(v) if view.floating else self.detach(v))
        menu.add_command(label="设置联动组…",command=lambda:self.link_dialog(v))
        menu.add_command(label="全部视图联动",command=lambda:self.link_all(v,view.group or "A"))
        menu.add_command(label="取消全部视图联动",command=lambda:self.link_all(v,""))
        modes=tk.Menu(menu,tearoff=False)
        for label,mode in (("纵向堆叠，共享横轴","stack"),("单行","row"),("单列","column"),("平铺","tile")):
            modes.add_command(label=label,command=lambda m=mode:self.wv_mode(v,m))
        menu.add_cascade(label="排列面板",menu=modes)
        try:
            menu.tk_popup(event.x_root,event.y_root)
        finally:
            menu.grab_release()
        return "break"

    def link_dialog(self,v):
        view=self.views[v]
        dialog=tk.Toplevel(view.floating or self.window)
        dialog.title("设置视图联动")
        body=ttk.Frame(dialog,padding=13)
        body.pack(fill="both",expand=True)
        ttk.Label(body,text="联动组名称").pack(anchor="w")
        group=tk.StringVar(dialog,view.group or "A")
        entry=ttk.Entry(body,textvariable=group)
        entry.pack(fill="x",pady=4)
        entry.focus_set()
        rang=tk.BooleanVar(dialog,view.link_range)
        cursors=tk.BooleanVar(dialog,view.link_cursors)
        for label,var in (("平移与缩放",rang),("游标 A/B",cursors)):
            ttk.Checkbutton(body,text=label,variable=var).pack(anchor="w")
        def finish(enabled):
            view.group=group.get().strip() if enabled else ""
            view.link_range,view.link_cursors=rang.get(),cursors.get()
            self.publish_current(v)
            dialog.destroy()
        bar=ttk.Frame(body)
        bar.pack(fill="x",pady=(6,0))
        ttk.Button(bar,text="取消联动",command=lambda:finish(False)).pack(side="left")
        ttk.Button(bar,text="应用",command=lambda:finish(True)).pack(side="left")
        return dialog

    def link_all(self, v, group):
        for view in self.views.values():
            view.group=group
        self.publish_current(v)

    def publish_current(self,v):
        view=self.views[v]
        p=view.focus if view.focus else next(iter(view.panels),None)
        if p and view.group:
            self.propagate(p,self.limits(p,"x"),self.marker_pair(p))

    def navigation_unit(self,p):
        panel=self.panels[p]
        if not panel.lines or panel.xline or panel.axis_options.get("xaxis") in DB_MODES or panel.kind not in ("linear","logic"):
            return None
        unit=self.lines[panel.lines[0]].file.data.unit
        return "s" if unit in TIME_SCALE else unit

    def marker_pair(self,p):
        return [next((c.x for c in self.cursors.values() if c.parent==p and c.slot==i),None)
                for i in (0,1)]

    def apply_navigation(self,p,ratio,bounds,cursors):
        from tcl_views import Marker
        if bounds is not None:
            scaled=tuple(x*ratio for x in bounds)
            if all(map(math.isfinite,scaled)) and scaled[0]<scaled[1]:
                self.panels[p].limits["x"]=scaled
        if cursors is not None:
            keys={c.slot:k for k,c in self.cursors.items() if c.parent==p and c.slot in (0,1)}
            for i,x in enumerate(cursors):
                if x is None:
                    self.cursors.pop(keys.get(i),None)
                elif math.isfinite(x*ratio):
                    if i in keys:
                        self.cursors[keys[i]].x=x*ratio
                    else:
                        self.put(self.cursors,Marker(p,x*ratio,i))

    def propagate(self,p,bounds=None,cursors=None):
        unit=self.navigation_unit(p)
        if unit is None:
            return
        view=self.views[self.panels[p].view]
        family,factor=unit_info(unit)
        if view.mode=="stack":
            for target in view.panels:
                other=self.navigation_unit(target)
                if target!=p and other and unit_info(other)[0]==family:
                    self.apply_navigation(target,factor/unit_info(other)[1],bounds,cursors)
        if view.group and self.panels[p].link_enabled:
            bounds=bounds if view.link_range else None
            cursors=cursors if view.link_cursors else None
            self.publishing=p
            try:
                self.viewer.navigation.broadcast(view.group,unit,bounds,cursors)
            finally:
                self.publishing=None

    def receive_navigation(self,group,family,factor,bounds,cursors):
        for view in self.views.values():
            if view.group==group:
                for p in view.panels:
                    unit=self.navigation_unit(p)
                    if p!=self.publishing and self.panels[p].link_enabled and unit and unit_info(unit)[0]==family:
                        self.apply_navigation(p,factor/unit_info(unit)[1],bounds if view.link_range else None,
                                              cursors if view.link_cursors else None)
        self.schedule()

    def current_panel(self,p=None):
        if p is not None:
            panel=self.panels[p]
            self.current(panel.view)
            self.views[panel.view].focus=p
        view=self.views.get(self.active)
        return (view.focus or (view.panels[-1] if view.panels else "NULL")) if view else "NULL"

    def deselect(self,v):
        view=self.views[v]
        view.selected=""
        for p in view.panels:
            self.selected_lines.pop(p,None)
            for l in self.panels[p].lines:
                self.lines[l].highlighted=False
        self.schedule()

    def wv_mode(self,v,mode):
        view=self.views[v]
        if mode not in ("stack","row","column","tile","rowcolumn"):
            raise ValueError("使用 stack、row、column、tile 或 rowcolumn")
        view.mode=mode
        if mode!="rowcolumn":
            cols=math.ceil(math.sqrt(len(view.panels))) if mode=="tile" else max(1,len(view.panels)) if mode=="row" else 1
            for i,p in enumerate(view.panels):
                row,col=divmod(i,cols)
                self.panels[p].row,self.panels[p].col=row+1,col+1
        if mode=="stack" and view.panels:
            p=view.panels[0]
            self.propagate(p,self.limits(p,"x"),self.marker_pair(p))
        self.schedule()

    def hit_panel(self,v,event):
        return next((p for p,(box,_) in self.hits.get(v,{}).items()
                     if box[0]<=event.x<=box[2] and box[1]<=event.y<=box[3]),None)

    def wheel(self,v,event,factor):
        p=self.hit_panel(v,event)
        if p:
            self.remember_zoom(p)
        if p and self.panels[p].kind in ("polar","smith"):
            limit=self.axis_maps[p][0].high
            self.panels[p].options["radius"]=max(1e-12,min(1e12,limit*factor))
            self.schedule()
        elif p:
            axis=self.axis_maps[p][0]
            self.set_range(p,"x",*(axis.value(event.x+(end-event.x)*factor) for end in (axis.first,axis.last)))
        return "break"

    def begin_navigation(self,v,event,kind):
        self.activate(v)
        p=self.hit_panel(v,event)
        if p:
            self.remember_zoom(p)
            self.navigation_drag=(p,self.axis_maps[p][0],event.x,kind)
        return "break"

    def drag_navigation(self,v,event,finish=False):
        if not self.navigation_drag:
            return False
        p,axis,start,kind=self.navigation_drag
        if p not in self.hits.get(v,{}):
            self.navigation_drag=None
            return True
        canvas=self.views[v].canvas
        dx=event.x-start
        if kind=="pan" and abs(dx)>=2:
            self.set_range(p,"x",axis.value(axis.first-dx),axis.value(axis.last-dx))
        elif kind=="zoom":
            canvas.delete("zoom_box")
            box=self.hits[v][p][0]
            x=min(max(event.x,box[0]),box[2])
            if finish and abs(x-start)>=4:
                self.set_range(p,"x",*sorted((axis.value(x),axis.value(start))))
            elif not finish:
                canvas.create_rectangle(start,box[1],x,box[3],outline="#e2b77c",dash=(4,3),tags="zoom_box")
        if finish:
            self.navigation_drag=None
        return True
