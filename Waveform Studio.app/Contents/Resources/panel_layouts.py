"""Named waveform layouts stored on each run in the workspace."""

from copy import deepcopy
import math
import tkinter as tk
from tkinter import messagebox, simpledialog, ttk

from comparison import COLORS, Comparison


def new_panel(name, traces=()):
    return {"name": name, "mode": "overlay", "traces": list(traces)}


def new_layouts(traces, left, right, cursors):
    return {"active": 0, "range": [left, right], "cursors": list(cursors),
            "tabs": [{"name": "波形视图", "panels": [new_panel("波形", traces)]}]}


def validate_layouts(book, signal_count):
    """Validate saved layout references before replacing an open workspace."""
    def finite(x):
        return type(x) in (float, int) and math.isfinite(x)

    def require(condition):
        if not condition:
            raise ValueError("工作区的多面板布局无效。")

    def named(items):
        require(isinstance(items, list) and items)
        names = [item["name"] for item in items]
        require(all(isinstance(name, str) and name.strip() for name in names))
        require(len(set(names)) == len(names))

    try:
        require(isinstance(book, dict))
        tabs = book["tabs"]
        named(tabs)
        require(type(book["active"]) is int and 0 <= book["active"] < len(tabs))
        left, right = book["range"]
        require(finite(left) and finite(right) and left < right and math.isfinite(right - left))
        require(isinstance(book["cursors"], list) and len(book["cursors"]) == 2 and
                all(t is None or finite(t) for t in book["cursors"]))
        for tab in tabs:
            named(tab["panels"])
            seen = set()
            for panel in tab["panels"]:
                if "x_signal" in panel:
                    require(type(panel["x_signal"]) is int and 0<=panel["x_signal"]<signal_count)
                if "sx_kind" in panel or "parameters" in panel:
                    from chart_axes import valid_parameters
                    require(valid_parameters(panel.get("sx_kind","linear"),panel.get("parameters",{})))
                if "complex_lines" in panel:
                    from complex_charts import MODES
                    for k,spec in panel["complex_lines"].items():
                        require(k.isdecimal() and int(k) in panel["traces"] and isinstance(spec["name"],str) and spec["mode"] in MODES)
                        require(all(type(spec[t]) is int and 0<=spec[t]<signal_count for t in ("real","imag")))
                if "graph_measures" in panel:
                    from complex_charts import RF_METRICS
                    from graph_measure import EXTRA
                    from tcl_views import MEASURES
                    for metric in panel["graph_measures"]:
                        require(metric["trace"] in panel["traces"] and metric["op"] in EXTRA|MEASURES.keys()|RF_METRICS)
                        if "ref_trace" in metric:
                            require(metric["ref_trace"] in panel["traces"])
                        options=metric.get("options",[])
                        require(isinstance(options,list) and
                                all(isinstance(v,str) or finite(v) for v in options))
                        from power_measure import options_dict
                        options_dict(options)
                if "drawings" in panel:
                    from plot_notes import valid_notes
                    require(valid_notes(panel["drawings"]))
                if "sx_panel" in panel:
                    native = panel["sx_panel"]
                    require(isinstance(native,dict))
                    for attr in ("ridx","cidx"):
                        require(str(native.get(attr,"0")).isdecimal() and 0<=int(native.get(attr,0))<100000)
                    for axis in ("x","y","ux","uy"):
                        lo,hi = (native.get(axis+k) for k in ("min","max"))
                        if lo is not None and hi is not None:
                            require(math.isfinite(float(lo)) and math.isfinite(float(hi)) and float(lo)<float(hi))
                if "sx_attrs" in panel:
                    from tcl_views import native_style
                    require(isinstance(panel["sx_attrs"],dict))
                    for index,attrs in panel["sx_attrs"].items():
                        require(isinstance(attrs,dict))
                        native_style(attrs,int(index))
                require(panel["mode"] in ("overlay", "stack"))
                require(isinstance(panel["traces"], list))
                for i in panel["traces"]:
                    require(type(i) is int and 0 <= i < signal_count and i not in seen)
                    seen.add(i)
    except (KeyError, TypeError, OverflowError, ValueError) as exc:
        raise ValueError("工作区的多面板布局无效。") from exc


def move_traces(panels, indices, target):
    """Move each chosen trace to one panel, or detach it when target is None."""
    indices = list(dict.fromkeys(indices))
    chosen = set(indices)
    style = {str(i):p["sx_attrs"][str(i)] for p in panels for i in indices
             if str(i) in p.get("sx_attrs",{})}
    planes={str(i):p["complex_lines"][str(i)] for p in panels for i in indices if str(i) in p.get("complex_lines",{})}
    metrics = [m for p in panels for m in p.get("graph_measures",[]) if m["trace"] in chosen]
    for panel in panels:
        panel["traces"] = [i for i in panel["traces"] if i not in chosen]
        if "complex_lines" in panel:
            panel["complex_lines"]={k:v for k,v in panel["complex_lines"].items() if int(k) not in chosen}
        if "graph_measures" in panel:
            panel["graph_measures"] = [m for m in panel["graph_measures"] if m["trace"] not in chosen and m.get("ref_trace") not in chosen]
    if target is not None:
        panels[target]["traces"].extend(dict.fromkeys(indices))
        if metrics:
            panels[target].setdefault("graph_measures",[]).extend(m for m in metrics if m.get("ref_trace",m["trace"]) in panels[target]["traces"])
        if planes:
            panels[target].setdefault("complex_lines",{}).update(planes)
        if style:
            panels[target].setdefault("sx_attrs",{}).update(style)


def reuse_tab(tab, source, destination):
    """Match names and waveform kinds, keeping duplicate-name occurrences distinct."""
    by_name = {}
    for i, trace in enumerate(destination):
        by_name.setdefault((trace.name, trace.kind), []).append(i)
    match = {}
    occurrences = {}
    for i, trace in enumerate(source):
        key = trace.name, trace.kind
        occurrence = occurrences.get(key, 0)
        candidates = by_name.get(key, ())
        if occurrence < len(candidates):
            match[i] = candidates[occurrence]
        occurrences[key] = occurrence + 1
    copied = deepcopy(tab)
    skipped = 0
    for panel in copied["panels"]:
        indices = panel["traces"]
        panel["traces"] = [match[i] for i in indices if i in match]
        if "x_signal" in panel:
            horizontal=panel.pop("x_signal")
            if horizontal in match:
                panel["x_signal"]=match[horizontal]
        if "graph_measures" in panel:
            panel["graph_measures"] = [dict(m,trace=match[m["trace"]],**({"ref_trace":match[m["ref_trace"]]} if "ref_trace" in m else {}))
                                       for m in panel["graph_measures"] if m["trace"] in match and m.get("ref_trace",m["trace"]) in match]
        if "complex_lines" in panel:
            panel["complex_lines"]={str(match[int(i)]):dict(spec,real=match[spec["real"]],imag=match[spec["imag"]])
                                    for i,spec in panel["complex_lines"].items() if all(k in match for k in (int(i),spec["real"],spec["imag"]))}
        if "sx_attrs" in panel:
            panel["sx_attrs"] = {str(match[i]):panel["sx_attrs"][str(i)] for i in indices
                                 if i in match and str(i) in panel["sx_attrs"]}
        skipped += len(indices) - len(panel["traces"])
    return copied, skipped


def unique_name(base, items):
    used = {item["name"] for item in items}
    if base not in used:
        return base
    index = 2
    while f"{base} {index}" in used:
        index += 1
    return f"{base} {index}"


class NamedComparison(Comparison):
    def __init__(self, viewer, book):
        self.viewer = viewer
        self.runs = viewer.runs
        self.run_index = viewer.current
        self.book = book
        self.source_grid = None
        self.ready = False
        self.target = 0
        super().__init__(viewer)
        for button in ("<Button-3>","<Control-Button-1>"):
            self.canvas.bind(button,self.notes_menu)
        if self.canvas.tk.call("tk","windowingsystem")=="aqua":
            self.canvas.bind("<Button-2>",self.notes_menu)
        self.window.title(f"多面板布局 · {self.runs[self.run_index][0]}")
        self.table.configure(columns=("a", "b", "delta", "panel"))
        self.table.heading("panel", text="所属面板", anchor="w")
        self.table.column("panel", width=120, minwidth=60)
        self.left, self.right = book["range"]
        self.cursors = list(book["cursors"])
        self.ready = True
        self.viewer.navigation.prime(self)
        self.sync_tabs()
        self.refresh()

    @property
    def tab(self):
        return self.book["tabs"][self.book["active"]]

    @property
    def panels(self):
        return self.tab["panels"]

    def mode_controls(self, tools):
        bar = ttk.Frame(self.window, padding=(6, 3))
        bar.pack(fill="x", before=tools)
        self.notebook = ttk.Notebook(bar, height=1)
        self.notebook.pack(side="left", fill="x", expand=True)
        self.notebook.bind("<<NotebookTabChanged>>", self.choose_tab)
        ttk.Button(bar,text="视图联动…",command=self.viewer.navigation.open).pack(side="right")
        self.menu(bar, "视图", (("新建空白视图…", lambda: self.edit_name("tab", "add")),
                               ("复制当前视图…", lambda: self.edit_name("tab", "copy")),
                               ("从其它数据集套用…", self.pick_template),
                               ("重命名视图…", lambda: self.edit_name("tab", "rename")),
                               ("删除当前视图", self.delete_tab)))
        ttk.Label(tools, text="共享横轴").pack(side="left", padx=(0, 8))

    @staticmethod
    def menu(parent, label, actions):
        button = ttk.Menubutton(parent, text=label)
        menu = tk.Menu(button, tearoff=False)
        for name, command in actions:
            menu.add_command(label=name, command=command)
        button.configure(menu=menu)
        button.pack(side="left", padx=3)

    def legend_controls(self, legend):
        bar = ttk.Frame(legend)
        bar.pack(fill="x", pady=(0, 3))
        ttk.Label(bar, text="目标面板").pack(side="left")
        self.picker = ttk.Combobox(bar, state="readonly", width=15)
        self.picker.pack(side="left")
        self.picker.bind("<<ComboboxSelected>>", self.choose_panel)
        self.menu(bar, "面板", (("新建面板…", lambda: self.edit_name("panel", "add")),
                               ("重命名…", lambda: self.edit_name("panel", "rename")),
                               ("上移", lambda: self.shift_panel(-1)),
                               ("下移", lambda: self.shift_panel(1)),
                               ("删除面板", self.delete_panel)))
        self.mode = tk.StringVar(bar)
        for label, mode in (("叠加模拟信号", "overlay"), ("分轨", "stack")):
            ttk.Radiobutton(bar, text=label, variable=self.mode, value=mode,
                            command=self.set_mode).pack(side="left", padx=(4, 0))
        ttk.Button(bar, text="将所选移入", command=lambda: self.move_selected(self.target)).pack(side="left", padx=3)
        ttk.Button(bar, text="移出绘图", command=lambda: self.move_selected(None)).pack(side="left")

    def sync_tabs(self):
        tabs = self.book["tabs"]
        ids = self.notebook.tabs()
        for frame in ids[len(tabs):]:
            self.notebook.nametowidget(frame).destroy()
        for i, tab in enumerate(tabs):
            if i < len(ids):
                self.notebook.tab(i, text=tab["name"])
            else:
                self.notebook.add(ttk.Frame(self.notebook), text=tab["name"])
        self.notebook.select(self.book["active"])
        self.sync_panel()

    def choose_tab(self, event=None):
        if not self.ready:
            return
        index = self.notebook.index("current")
        if index != self.book["active"]:
            self.book["active"] = index
            self.target = 0
            self.sync_panel()
            self.canvas.yview_moveto(0)

    def choose_panel(self, event=None):
        self.target = self.picker.current()
        self.mode.set(self.panels[self.target]["mode"])

    def sync_panel(self):
        self.target = min(self.target, len(self.panels) - 1)
        self.picker.configure(values=[p["name"] for p in self.panels])
        self.picker.current(self.target)
        self.mode.set(self.panels[self.target]["mode"])
        self.refresh()

    def edit_name(self, group, action):
        is_tab = group == "tab"
        items = self.book["tabs"] if is_tab else self.panels
        item = self.tab if is_tab else self.panels[self.target]
        label = "视图" if is_tab else "面板"
        initial = item["name"] if action == "rename" else unique_name(
            item["name"] if action == "copy" else label, items)
        name = simpledialog.askstring(label, f"{label}名称", initialvalue=initial, parent=self.window)
        if name is None:
            return
        name = name.strip()
        if name == item["name"] and action == "rename":
            return
        if not name or any(x["name"] == name for x in items):
            messagebox.showerror(label, "请输入未使用的名称。", parent=self.window)
            return
        if action == "rename":
            item["name"] = name
        elif is_tab:
            panels = deepcopy(item["panels"]) if action == "copy" else [new_panel("波形")]
            items.append({"name": name, "panels": panels})
            self.book["active"] = len(items) - 1
            self.target = 0
        else:
            items.append(new_panel(name))
            self.target = len(items) - 1
        self.sync_tabs()

    def delete_tab(self):
        tabs = self.book["tabs"]
        if len(tabs) == 1:
            messagebox.showinfo("删除视图", "请保留至少一个视图。", parent=self.window)
            return
        del tabs[self.book["active"]]
        self.book["active"] = min(self.book["active"], len(tabs) - 1)
        self.target = 0
        self.sync_tabs()

    def delete_panel(self):
        if len(self.panels) == 1:
            messagebox.showinfo("删除面板", "请保留至少一个面板。", parent=self.window)
            return
        del self.panels[self.target]
        self.sync_panel()

    def shift_panel(self, delta):
        index = self.target + delta
        if 0 <= index < len(self.panels):
            panel = self.panels.pop(self.target)
            self.panels.insert(index, panel)
            self.target = index
            self.sync_panel()

    def set_mode(self):
        self.panels[self.target]["mode"] = self.mode.get()
        self.refresh()

    def move_selected(self, index):
        move_traces(self.panels, [int(i) for i in self.table.selection()], index)
        self.refresh()

    def selection_changed(self, event=None):
        # Table selection identifies signals to move. Membership controls drawing.
        pass

    def draw(self):
        if self.ready and any("sx_panel" in pane for pane in self.panels):
            from sx_layout import SourceGrid
            if self.source_grid is None:
                self.source_grid = SourceGrid(self)
            self._redraw = None
            self.source_grid.render()
            return
        if self.source_grid is not None:
            self.source_grid = None
            for i,signal in enumerate(self.signals):
                self.table.item(str(i),text=signal.name,image=self.swatches[i%len(self.swatches)])
        super().draw()

    def press(self, event):
        if self.source_grid:
            return self.source_grid.press(event)
        return super().press(event)

    def pan(self, event):
        if self.source_grid:
            return self.source_grid.move(event)
        return super().pan(event)

    def release(self, event):
        if self.source_grid:
            return self.source_grid.move(event,True)
        return super().release(event)

    def wheel(self, event):
        if self.source_grid:
            return self.source_grid.zoom(.8 if event.num==4 or event.delta>0 else 1.25,event)
        return super().wheel(event)

    def zoom(self, factor, center=None):
        if self.source_grid:
            return self.source_grid.zoom(factor)
        return super().zoom(factor,center)

    def fit(self):
        if self.source_grid:
            return self.source_grid.fit()
        return super().fit()

    def notes_menu(self,event):
        if self.source_grid is None:
            for i,pane in enumerate(self.panels):
                pane.setdefault("sx_panel",{"ridx":str(i),"cidx":"0"})
            self.draw()
        return self.source_grid.notes.popup(event)

    def panel_rows(self):
        rows = []
        for panel in self.panels:
            indices = panel["traces"]
            if panel["mode"] == "stack":
                groups = [[i] for i in indices]
            else:
                analog = [i for i in indices if self.signals[i].kind == "analog"]
                groups = ([analog] if analog else []) + [
                    [i] for i in indices if self.signals[i].kind != "analog"]
            rows.extend((panel["name"], group) for group in groups)
        return rows

    def readouts(self, selected):
        super().readouts(selected)
        for panel in self.panels:
            for i in panel["traces"]:
                self.table.set(str(i), "panel", panel["name"])

    def refresh(self, event=None):
        if self.ready:
            self.viewer.navigation.update(self)
            self.book["range"] = [self.left, self.right]
            self.book["cursors"] = self.cursors.copy()
        super().refresh(event)

    def refresh_traces(self):
        signals = self.runs[self.run_index][1].signals
        for i in range(len(self.signals), len(signals)):
            self.table.insert("", "end", iid=str(i), text=signals[i].name,
                              image=self.swatches[i % len(COLORS)])
        self.signals = tuple(signals)
        self.refresh()

    def pick_template(self):
        sources = []
        for index, (name, dataset, state) in enumerate(self.runs):
            if index != self.run_index:
                for tab in (state or {}).get("layouts", {}).get("tabs", []):
                    sources.append((f"{index+1} · {name} / {tab['name']}", dataset, tab))
        if not sources:
            messagebox.showinfo("套用视图", "请先在另一个数据集中建立面板布局。", parent=self.window)
            return
        dialog = tk.Toplevel(self.window)
        dialog.title("套用面板布局")
        dialog.transient(self.window)
        frame = ttk.Frame(dialog, padding=12)
        frame.pack(fill="both", expand=True)
        ttk.Label(frame, text="按信号全名与类型匹配").pack(anchor="w")
        picker = ttk.Combobox(frame, state="readonly", width=44, values=[s[0] for s in sources])
        picker.pack(fill="x", pady=6)
        picker.current(0)

        def apply():
            _, dataset, tab = sources[picker.current()]
            copied, skipped = reuse_tab(tab, dataset.signals, self.signals)
            copied["name"] = unique_name(copied["name"], self.book["tabs"])
            self.book["tabs"].append(copied)
            self.book["active"] = len(self.book["tabs"]) - 1
            self.target = 0
            self.sync_tabs()
            dialog.destroy()
            if skipped:
                messagebox.showinfo("套用视图", f"已略过 {skipped} 条未找到的信号。", parent=self.window)

        ttk.Button(frame, text="套用", command=apply).pack(anchor="e")


def open_layouts(viewer):
    viewer.capture()
    run = viewer.runs[viewer.current]
    windows = getattr(viewer, "layout_windows", None)
    if windows is None:
        windows = viewer.layout_windows = {}
    key = id(run)
    current = windows.get(key)
    if current is not None and current.window.winfo_exists():
        current.refresh_traces()
        current.window.deiconify()
        current.window.lift()
        return current
    if "layouts" not in run[2]:
        run[2]["layouts"] = new_layouts(viewer.selected_indices(), viewer.left, viewer.right, viewer.cursors)
    window = NamedComparison(viewer, run[2]["layouts"])
    windows[key] = window

    def close(event):
        if event.widget == window.window:
            windows.pop(key, None)

    window.window.bind("<Destroy>", close, add="+")
    return window
