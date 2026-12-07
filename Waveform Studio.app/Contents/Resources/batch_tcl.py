"""Local Tcl automation using Waveform Studio's independent data and measurement engines."""
from bisect import bisect_left, bisect_right
from copy import copy
import csv
from dataclasses import dataclass
import glob
import math
from pathlib import Path
import re
import tkinter as tk
from tkinter import ttk, filedialog

from analysis_tools import TIME_SCALE, calculate, clipped, measure, numeric, sample
from file_input import load_plots
from workspace_io import export_samples


@dataclass
class File:
    path: Path
    title: str
    data: object
    waves: list


class Interpreter:
    def __init__(self, viewer=None, argument=""):
        self.tk = tk.Tcl()
        self.viewer = viewer
        self.files = {}
        self.waves = {}
        self.aliases = {}
        self.family_handles={}
        self.current = None
        self.sequence = 0
        self.derived = {}
        self.complex_display = {}
        self.eq_precision = 6
        self.argument = argument
        commands = {
            "sx_open_sim_file_read": self.open, "sx_close_sim_file": self.close,
            "sx_current_sim_file": self.current_file, "sx_first_wdf": lambda: next(iter(self.files), "NULL"),
            "sx_next_wdf": lambda f: self.follow(list(self.files), f),
            "sx_find_wdf": self.find_file, "sx_wdf_info": self.info,
            "sx_get_sim_file_index": lambda f: list(self.files).index(f),
            "sx_get_num_sweeps": self.sweeps, "sx_first_wave": self.first_wave,
            "sx_next_wave": self.next_wave, "sx_find_wave_in_file": self.find,
            "sx_find_wave_in_all_files": self.find_all, "sx_signal": self.match,
            "sx_get_wave_fullname": self.fullname,
            "sx_get_name": lambda w: self.signal(w).name,
            "sx_get_wdf": lambda w: self.waves[w][0],
            "sx_get_filename": lambda w: str(self.files[self.waves[w][0]].path),
            "sx_wave_is_logic": lambda w: int(self.signal(w).kind in ("digital","bus")) if w in self.waves else 0,
            "sx_wave_is_analog": lambda w: int(self.signal(w).kind in ("analog","complex")) if w in self.waves else 0,
            "sx_wave_is_complex": lambda w: int(self.signal(w).kind=="complex") if w in self.waves else 0,
            "sx_number_of_bits": self.width, "sx_wave_to_list": self.to_list,
            "sx_get_real_at_x": self.at, "sx_get_deriv_at_x": self.slope,
            "sx_get_x_unit": lambda w: "s" if self.file_of(w).data.unit in TIME_SCALE else self.file_of(w).data.unit,
            "sx_get_cmd_arg": lambda: self.argument,
            "sx_is_obj": lambda w: int(w == "NULL" or w in self.files or w in self.waves),
            "sx_get_wave_alias": lambda w: self.aliases.get(w, ""),
            "sx_set_wave_alias": self.alias,
            "sx_equation_precision": self.set_eq_precision, "sx_equation": self.full_expression, "wvs_expr": self.expression, "wvs_export": self.export, "wvs_show": self.show,
            "wvs_version": lambda: "Waveform Studio 0.5",
        }
        for name, callback in commands.items():
            self.register(name, callback)
        from tcl_scans import ScanCommands
        self.scanner=ScanCommands(self)
        from tcl_measurements import MeasurementCommands
        self.measurements = MeasurementCommands(self)
        from tcl_sources import SourceCommands
        self.sources = SourceCommands(self)
        from tcl_views import ViewCommands
        self.charts = ViewCommands(self)
        from tcl_eye import EyeCommands
        self.eyes=EyeCommands(self)
        from stateye import register as register_stateye
        register_stateye(self)
        from bus_tracks import register as register_buses
        register_buses(self)
        from tcl_transform import register as register_transform
        register_transform(self)
        from tcl_desktop import register as register_desktop
        register_desktop(self)
        from tcl_dsp import DSPCommands
        self.dsp=DSPCommands(self)
        from tcl_interchange import ExportCommands
        self.exporter=ExportCommands(self)
        from wave_checks import register_rules
        register_rules(self)
        from interface_options import register as register_options
        register_options(self)
        from equation_library import register as register_library
        register_library(self)
        from session_history import register as register_history
        register_history(self)
        from tcl_design import DesignCommands
        self.design = DesignCommands(self)
        from tcl_results import ResultCommands
        self.results = ResultCommands(self)
        # A script's exit ends that script without terminating the host desktop.
        self.tk.eval('proc exit {{status 0}} {return -code error -errorcode [list WVS EXIT $status] "exit $status"}')
        if viewer:
            for i, (name, data, view) in enumerate(viewer.runs):
                f = self.add(Path((view or {}).get("source_path", name)), name, data)
                if i == viewer.current:
                    self.current = f

    def register(self, name, action):
        def invoke(*args):
            try:
                result = action(*args)
                return 0, "" if result is None else result
            except (OSError, KeyError, IndexError, TypeError, ValueError, ArithmeticError, tk.TclError, csv.Error) as exc:
                return 1, f"{name}: {exc}"
        self.tk.createcommand("_"+name, invoke)
        self.tk.call("proc", name, "args",
            f"lassign [_{name} {{*}}$args] code value; if {{$code}} {{error $value}}; return $value")

    @staticmethod
    def follow(handles, current):
        index = handles.index(current) + 1
        return handles[index] if index < len(handles) else "NULL"

    def add(self, path, title, data):
        self.sequence += 1
        handle = f"wvs_file_{self.sequence}"
        file = self.files[handle] = File(path, title, data, [])
        for i in range(len(data.signals)):
            w = f"{handle}_wave_{i}"
            self.waves[w] = (handle, i)
            file.waves.append(w)
        return handle

    def open(self, pattern):
        paths = [pattern] if Path(pattern).is_file() else sorted(glob.glob(pattern))
        if not paths:
            raise ValueError(f"找不到文件 {pattern}")
        loaded = []
        for name in paths:
            path = Path(name).resolve()
            matches = [f for f,v in self.files.items() if v.path==path]
            if matches:
                self.current=matches[-1]
                loaded.extend(matches)
                continue
            for title, data in self.measurements.select_analyses(load_plots(path)):
                handle = self.add(path, title or path.name, data)
                self.current = handle
                loaded.append(handle)
                if self.viewer:
                    self.viewer.load(data, path.name + (" · "+title if title else ""))
                    self.viewer.capture()
                    self.viewer.runs[self.viewer.current][2].update(source_path=str(path),source_plot=title)
        return loaded[0] if len(loaded)==1 else tuple(loaded)

    def file_of(self, w):
        return self.files[self.waves[w][0]]

    def signal(self, w):
        f, i = self.waves[w]
        return self.files[f].data.signals[i]

    def close(self, f):
        for w in self.files.pop(f).waves:
            self.waves.pop(w)
            self.aliases.pop(w, None)
            self.complex_display.pop(w,None)
            self.family_handles.pop(w,None)
        if self.current == f:
            self.current = next(reversed(self.files), None)

    def current_file(self, f=None):
        if f is not None:
            if f not in self.files:
                raise ValueError("未知的文件句柄")
            self.current = f
        return self.current or "NULL"

    def find_file(self, name):
        return next((f for f,v in self.files.items() if str(v.path)==name or v.path.name==name), "NULL")

    def sweeps(self, f):
        # Our importers expose each sweep as a separate dataset.
        if f not in self.files:
            raise ValueError("未知的文件句柄")
        return 1

    def info(self, f, option=None):
        if f == "opened" and option is None:
            return tuple(self.files)
        file = self.files[f]
        if option == "-path":
            return str(file.path)
        if option == "-title":
            return file.title
        if option == "-simulator":
            return getattr(file.data, "simulator_name", "")
        if option == "-waveforms":
            return tuple(self.fullname(w) for w in file.waves)
        raise ValueError("使用 -path、-title、-simulator 或 -waveforms")

    def first_wave(self, f):
        return next(iter(self.files[f].waves), "NULL") if f in self.files else "NULL"

    def next_wave(self, w):
        return self.follow(self.file_of(w).waves, w) if w in self.waves else "NULL"

    def fullname(self,w):
        s=self.signal(w)
        return getattr(s,"native_name",s.name)

    def find(self, f, name):
        return next((w for w in self.files[f].waves if name in (self.signal(w).name,self.fullname(w))), "NULL")

    def find_all(self, name):
        handles = [w for w in self.waves if name in (self.signal(w).name,self.fullname(w))]
        return tuple(handles) if handles else "NULL"

    def match(self, pattern):
        if self.current is None:
            return ()
        return tuple(w for w in self.files[self.current].waves
                     if pattern in (self.signal(w).name,self.fullname(w)) or any(int(self.tk.call("string","match",pattern,n))
                         for n in {self.signal(w).name,self.fullname(w)}))

    def alias(self, w, text):
        self.signal(w)
        self.aliases[w] = text

    def width(self, w):
        s = self.signal(w)
        if hasattr(self,"scanner") and w in self.scanner.widths and s.kind!="analog":
            return self.scanner.widths[w]
        return 0 if s.kind in ("analog","complex") else max(map(len, s.values), default=1)

    def scale(self, w):
        return TIME_SCALE.get(self.file_of(w).data.unit, 1.)

    def to_list(self, w, *args):
        if w in self.family_handles:
            return tuple(self.to_list(member,*args) for member in self.family_handles[w])
        s = self.signal(w)
        if len(args)%2:
            raise ValueError("选项需要值")
        opts = dict(zip(args[::2], args[1::2]))
        mode = opts.get("-out", "y")
        if opts.keys()-{"-out","-count"} or mode not in ("x","y","xy"):
            raise ValueError("支持 -out x|y|xy 和 -count all|last|序号")
        count = opts.get("-count", "all")
        if count in ("all","0"):
            indices = range(len(s.values))
        else:
            i = len(s.values)-1 if count=="last" else int(count)-1
            indices = [i] if 0<=i<len(s.values) else []
        factor = self.scale(w)
        def value(i):
            y=s.values[i]
            if s.kind=="complex":
                if not y.imag: return format(y.real,".6g")
                return f"{y.real:.6g}{y.imag:+.6g}i"
            return y
        xvalues=getattr(s,"point_ids",s.time)
        if mode=="x":
            return tuple(xvalues[i]*factor for i in indices)
        if mode=="y":
            return tuple(value(i) for i in indices)
        return tuple((xvalues[i]*factor,value(i)) for i in indices)

    def at(self, w, x):
        s = self.signal(w)
        if not s.time:
            raise ValueError("信号没有采样点")
        x = min(s.time[-1], max(s.time[0],float(x)/self.scale(w)))
        if s.kind=="complex":
            from formula_math import Wave
            value = Wave(s.time,s.values).at(x)
            return value.real if w in self.scanner.widths else abs(value)
        return sample(s, x)

    def slope(self, w, x):
        s = self.signal(w)
        x = float(x)/self.scale(w)
        i = bisect_left(s.time,x)
        if not 0<i<len(s.time):
            return 0.
        return (numeric(s,i)-numeric(s,i-1))/((s.time[i]-s.time[i-1])*self.scale(w))

    def metric(self, w, name, args):
        d = self.file_of(w).data
        bounds = (d.start,d.end)
        if args:
            if len(args)!=3 or args[0]!="-xrange":
                raise ValueError("支持 -xrange xmin xmax")
            bounds = tuple(float(x)/self.scale(w) for x in args[1:])
        return next(value for label,value,_ in measure(self.signal(w),bounds,d.unit) if label==name)

    def set_eq_precision(self,n=None):
        if n is None: return self.eq_precision
        n=int(n)
        if not 0<=n<=16: raise ValueError("方程精度范围为 0 至 16")
        self.eq_precision=n

    def full_expression(self, formula):
        from equation_builder import evaluate,indexed_sources
        from waveview import Signal,Dataset
        d=self.files[self.current].data if self.current else Dataset([],0.,0.)
        handles=indexed_sources(formula,[self.files[f].data for f in self.sources.files()])
        def operand(w):
            sig=copy(self.signal(w))
            sig.axis_unit=self.file_of(w).data.unit
            origin=self.file_of(w).data
            sig.source_end=origin.end
            sig.carrier_magnitude=getattr(sig,"carrier_magnitude",origin.carrier_magnitude)
            if hasattr(origin,"sweep_family"):sig.sweep_family=origin.sweep_family
            return sig
        for w in self.waves:
            if w in formula:
                handles[w]=operand(w)
        for name,w in self.derived.items():
            if (w in self.waves and name in formula and self.file_of(w).data is not d and
                    not getattr(self.signal(w),"implicit_expression",False)):
                handles[name]=operand(w)
        from tcl_eye import Eye
        handles.update({k:v for k,v in self.eyes.objects.items() if k in formula})
        val=evaluate(formula,d,handles,getattr(self,"equation_library",None))
        if isinstance(val,Eye):
            key=self.eyes.store(val)
            assigned=re.match(r"^\s*([\w.:-]+)\s*=(?!=)",formula)
            if assigned:self.eyes.objects[assigned[1]]=val
            return key
        if not isinstance(val,Signal):
            if isinstance(val,complex):
                return f"({val.real:15.6E}, {val.imag:15.6E})"
            return format(val,f".{self.eq_precision+1 if self.eq_precision else 16}g")
        return self.publish_computed(val,d)

    def publish_computed(self,val,d):
        from waveview import Dataset,Signal
        unit=getattr(val,"axis_unit",None) or d.unit
        val.calculated_snapshot=True
        if hasattr(val,"family_members"):
            from equation_builder import display_signals
            members=val.family_members
            lo=min(s.time[0] for s in members)
            hi=max(s.time[-1] for s in members)
            native=Dataset([val,*members],lo,hi,unit)
            f=self.add(Path("EQUATION"),val.name,native)
            w,*handles=self.files[f].waves
            self.family_handles[w]=handles
            self.derived[val.name]=w
            if self.viewer:
                self.viewer.load(Dataset(list(display_signals(val)),lo,hi,unit),val.name)
            return w
        if self.current is None or self.files[self.current].data is not d or unit!=d.unit or val.kind=="complex":
            d=Dataset([val],val.time[0],val.time[-1],unit)
            f=self.add(Path("EQUATION"),val.name,d)
            w=self.files[f].waves[0]
            if self.viewer:
                if val.kind=="complex":
                    re=Signal(val.name+" · Re",val.time,[z.real for z in val.values])
                    im=Signal(val.name+" · Im",val.time,[z.imag for z in val.values])
                    visual=Dataset([re,im],d.start,d.end,unit)
                    self.complex_display[w]=visual
                    self.viewer.load(visual,val.name)
                else:
                    self.viewer.load(d,val.name)
        else:
            f=self.current
            i=len(d.signals)
            w=f"{f}_wave_{i}"
            self.waves[w]=f,i
            self.files[f].waves.append(w)
            if self.viewer and self.viewer.data is d:
                self.viewer.add_signals([val])
            else:
                d.signals.append(val)
                if val.time:
                    d.start,d.end=min(d.start,val.time[0]),max(d.end,val.time[-1])
        self.derived[val.name]=w
        return w

    def expression(self, formula, a, b, name):
        if self.file_of(a) is not self.file_of(b):
            raise ValueError("请先将跨数据集信号加入同一个对比集合")
        f, _ = self.waves[a]
        d = self.files[f].data
        signal = calculate(self.signal(a), self.signal(b), (d.start,d.end),"表达式", formula,name,d.unit)
        i = len(d.signals)
        if self.viewer and self.viewer.data is d:
            self.viewer.add_signals([signal])
        else:
            d.signals.append(signal)
        w = f"{f}_wave_{i}"
        self.files[f].waves.append(w)
        self.waves[w] = f, i
        return w

    def export(self, path, *handles):
        if not handles:
            raise ValueError("需要一个或多个波形句柄")
        file = self.file_of(handles[0])
        if any(self.file_of(w) is not file for w in handles):
            raise ValueError("导出的信号必须属于同一数据集")
        export_samples(path, file.data, [self.signal(w) for w in handles])

    def show(self, *handles):
        if not self.viewer or not handles:
            raise ValueError("需要 GUI 和波形句柄")
        if len(handles)==1 and handles[0] in self.complex_display:
            display=self.complex_display[handles[0]]
            i=next((i for i,r in enumerate(self.viewer.runs) if r[1] is display),None)
            if i is None:
                self.viewer.load(display,self.signal(handles[0]).name)
            else:
                self.viewer.switch(i)
            return
        data = self.file_of(handles[0]).data
        if any(self.file_of(w).data is not data for w in handles):
            raise ValueError("所选轨道需要属于同一数据集")
        i = next((i for i,r in enumerate(self.viewer.runs) if r[1] is data), None)
        if i is None:
            self.viewer.load(data, self.file_of(handles[0]).title)
            i = self.viewer.current
        self.viewer.switch(i)
        self.viewer.selected = {self.waves[w][1] for w in handles}
        self.viewer.plot_order = list(dict.fromkeys(self.waves[w][1] for w in handles))
        self.viewer.filter_list()
        self.viewer.draw()

    def source(self, path):
        return self.tk.call("source","-encoding","utf-8",str(Path(path).resolve()))

    def exit_code(self):
        try:
            code = self.tk.splitlist(self.tk.getvar("errorCode"))
            return int(code[2]) if code[:2]==("WVS","EXIT") else None
        except (tk.TclError,IndexError,ValueError):
            return None


def run_script(path, arg="", viewer=None,log=None,prefs=None):
    interp = Interpreter(viewer, arg)
    try:
        if log:interp.journal.configure(log)
        if prefs:interp.tk.call("sx_load_preference",str(prefs))
        if interp.journal.path:
            interp.journal.command("wvs_replay_script",str(Path(path).resolve()),arg)
        interp.source(path)
        return 0
    except OSError as exc:
        import sys
        print(str(exc),file=sys.stderr)
        return 1
    except tk.TclError:
        code = interp.exit_code()
        if code is not None:
            return code
        import sys
        print(interp.tk.getvar("errorInfo"), file=sys.stderr)
        return 1


def console(viewer):
    win = tk.Toplevel(viewer.root)
    win.title("Tcl 脚本工作台")
    win.geometry("720x520")
    interp = Interpreter(viewer)
    editor = tk.Text(win, height=10, undo=True)
    editor.pack(fill="both", expand=True, padx=8, pady=6)
    editor.insert("1.0","set f [sx_current_sim_file]\nsx_wdf_info $f -waveforms")
    output = tk.Text(win, height=8, state="disabled")
    def append(text):
        output.configure(state="normal")
        output.insert("end",str(text)+"\n")
        output.see("end")
        output.configure(state="disabled")
        return ""
    interp.tk.createcommand("wvs_print",append)
    interp.tk.eval('rename puts wvs_puts; proc puts {args} {if {[llength $args] == 1} {wvs_print [lindex $args 0]} else {wvs_puts {*}$args}}')
    def run(script):
        try:
            viewer.journal.write(script)
            with viewer.journal.mute():value=interp.tk.eval(script)
            if value:
                append(value)
        except tk.TclError as exc:
            append(str(exc))
    def load():
        path=filedialog.askopenfilename(parent=win,filetypes=[("Tcl","*.tcl"),("所有文件","*")])
        if path:
            try:
                editor.delete("1.0","end")
                editor.insert("1.0",Path(path).read_text(encoding="utf-8"))
            except (OSError,UnicodeError) as exc:
                append(str(exc))
    bar=ttk.Frame(win)
    bar.pack(fill="x",padx=8)
    ttk.Button(bar,text="打开脚本…",command=load).pack(side="left")
    ttk.Button(bar,text="执行",command=lambda: run(editor.get("1.0","end-1c"))).pack(side="left")
    ttk.Button(bar,text="操作记录…",command=viewer.journal.dialog).pack(side="left")
    output.pack(fill="both",expand=True,padx=8,pady=6)
    return win
