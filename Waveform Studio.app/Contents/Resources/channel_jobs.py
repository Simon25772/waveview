"""Named two-port network runsets, parameter corners and cancellable local jobs."""
from dataclasses import asdict,dataclass,replace
from itertools import product
import json
import math
from pathlib import Path
from queue import Empty,Queue
import re
import shlex
from threading import Event,Thread
import tkinter as tk
from tkinter import ttk,filedialog,simpledialog

from hspice_measure import scalar
from sparam_solver import Deck,Result,frequencies,import_deck
from workspace_io import write_text_atomically


DEFAULT_DECK="""* Two-port package
.param rlead=12 cpad=1.5p lwire=2n
P1 input 0 PORT=1 Z0=50
P2 output 0 PORT=2 Z0=50
Rlead input pad rlead
Cpad pad 0 cpad
Lwire pad output lwire
.ac dec 20 1meg 10g
.lin sparcalc=1 format=touchstone dataformat=ri
.end
"""
DEFAULT_CORNERS="typical\nfast rlead=9 cpad=1.2p\nslow rlead=15 cpad=1.8p"


def corner_table(source):
    corners={}
    for row in source.splitlines():
        parts=shlex.split(row,comments=True)
        if not parts:continue
        expand=parts[0].casefold()=="sweep"
        if expand:parts=parts[1:]
        if not parts:raise ValueError("sweep 后面需要角点组名称和参数。")
        label,*fields=parts
        if len(label)>128 or expand and not fields:raise ValueError("角点名称或扫描定义无效。")
        values={}
        for field in fields:
            k,eq,expr=field.partition("=")
            k=k.casefold()
            if not eq or not re.fullmatch(r"[a-z_]\w*",k) or k in values:raise ValueError("角点参数应为 名称=数值。")
            vals=[scalar(v,{}) for v in (expr.split(",") if expand else [expr])]
            if not all(math.isfinite(v) for v in vals):raise ValueError("角点值须为有限实数。")
            values[k]=vals
        size=math.prod(len(opts) for opts in values.values())
        if size+len(corners)>256:raise ValueError("参数组合最多 256 个角点。")
        for row in product(*values.values()):
            params=dict(zip(values,row))
            coord=", ".join(f"{k}={v:.12g}" for k,v in params.items())
            name=f"{label} [{coord}]" if expand else label
            if name in corners:raise ValueError("角点条件或名称重复。")
            corners[name]=params
    if not 1<=len(corners)<=256:raise ValueError("每个运行集需要 1 至 256 个角点。")
    return corners


class SPUtility:
    """Checked single-network SPUTIL commands for real reference-impedance changes."""
    def __init__(self,text,base):
        settings={}
        for i,line in enumerate(text.splitlines(),1):
            if not line.strip() or line.lstrip().startswith(("*","!","#")):continue
            tokens=shlex.split(line)
            if not tokens:continue
            op=tokens[0].upper()
            if op not in ("NPORT","TSTONEFILE","ZREF_OUT","TSTONE_OUT","FREQ_SWEEP") or len(tokens)!=2 or op in settings:
                raise ValueError(f"SPUTIL 第 {i} 行含不支持或重复的命令。")
            settings[op]=tokens[1]
        if settings.get("NPORT","2")!="2" or "TSTONEFILE" not in settings:
            raise ValueError("本地 SPUTIL 支持带 TSTONEFILE 的双端口网络。")
        if settings.get("FREQ_SWEEP","ORG").upper()!="ORG":
            raise ValueError("此 SPUTIL 工作流保留原始频率网格（FREQ_SWEEP ORG）。")
        from touchstone_import import read_network
        from formula_rf import Network
        data=read_network(Path(base)/settings["TSTONEFILE"])
        if len(data)!=1:raise ValueError("此工作流不处理 Touchstone 噪声块。")
        self.network=Network(data[0][1])
        self.z=scalar(settings["ZREF_OUT"],{}) if "ZREF_OUT" in settings else None
        if self.z is not None and (not math.isfinite(self.z) or self.z<=0):
            raise ValueError("输出参考阻抗须为正。")
        self.output=Path(settings.get("TSTONE_OUT","network.s2p")).name

    def evaluate(self,override,cancel,tick):
        if set(override)-{"zref_out"}:raise ValueError("SPUTIL 角点仅支持 zref_out=阻抗。")
        z=override.get("zref_out",self.z)
        if z is not None and z<=0:raise ValueError("输出参考阻抗须为正。")
        refs=self.network.refs if z is None else (z,z)
        result=[]
        for i,matrix in enumerate(self.network.matrices("S",target_refs=refs)):
            if cancel.is_set():raise InterruptedError()
            values=matrix[0]+matrix[1]
            if not all(math.isfinite(v.real) and math.isfinite(v.imag) for v in values):
                raise ValueError("输入网络包含未知 S 参数。")
            result.append(values)
            if i%32==0:tick(i+1,len(self.network.x))
        return Result(list(self.network.x),result,refs,self.output)


@dataclass
class Runset:
    name: str="通道"
    mode: str="SPICE"
    source: str=DEFAULT_DECK
    corners: str=DEFAULT_CORNERS
    start: str="1meg"
    stop: str="10g"
    count: int=81
    spacing: str="log"
    base: str="."
    backend: str="builtin"
    host: str=""

    def validate(self):
        if not isinstance(self.name,str) or not self.name.strip() or len(self.name)>128:
            raise ValueError("运行集名称不能为空，最多 128 个字符。")
        if self.mode not in ("SPICE","SPUTIL") or not isinstance(self.source,str) or not self.source.strip():
            raise ValueError("请选择 SPICE 或 SPUTIL，并输入完整源文本。")
        if len(self.source)>2_000_000 or not isinstance(self.corners,str) or len(self.corners)>262144:
            raise ValueError("运行集文本过大。")
        if not isinstance(self.base,str):raise ValueError("输入文件目录无效。")
        if self.backend not in ("builtin","vendor","ssh"):raise ValueError("求解后端无效。")
        if self.backend=="ssh" and not re.fullmatch(r"(?:[A-Za-z0-9_][A-Za-z0-9_.-]*@)?[A-Za-z0-9][A-Za-z0-9_.-]*",self.host):
            raise ValueError("请填写已授权的 SSH 主机名。")
        if self.mode=="SPICE":frequencies(scalar(self.start,{}),scalar(self.stop,{}),self.count,self.spacing)
        corner_table(self.corners)


def save_project(path,sets,selected):
    if not sets or selected not in sets:raise ValueError("缺少当前运行集。")
    for item in sets.values():item.validate()
    target=Path(path).resolve()
    rows=[]
    import os
    for item in sets.values():
        row=asdict(item)
        row["base"]=os.path.relpath(Path(item.base).resolve(),target.parent)
        rows.append(row)
    with write_text_atomically(target) as out:
        json.dump({"format":"Waveform Studio channel jobs","version":1,"active":selected,"runsets":rows},
                  out,ensure_ascii=False,indent=2)


def load_project(path):
    target=Path(path).resolve()
    try:
        with target.open(encoding="utf-8") as stream:doc=json.load(stream)
        if doc["format"]!="Waveform Studio channel jobs" or doc["version"]!=1 or not 1<=len(doc["runsets"])<=256:
            raise ValueError("运行集文件版本或数量无效。")
        sets={}
        for row in doc["runsets"]:
            item=Runset(**row)
            item.base=str((target.parent/item.base).resolve())
            item.validate()
            if item.name in sets:raise ValueError("运行集重名。")
            sets[item.name]=item
        if doc["active"] not in sets:raise ValueError("缺少当前运行集。")
        return sets,doc["active"]
    except (TypeError,AttributeError,KeyError) as err:raise ValueError("运行集格式无效。") from err


def execute(item,cancel,post):
    """Never touch Tk in this worker. Publish each complete corner as an atomic result."""
    try:
        item.validate()
        corners=corner_table(item.corners)
        if item.mode=="SPICE":
            engine=Deck(item.source)
            f=frequencies(scalar(item.start,{}),scalar(item.stop,{}),item.count,item.spacing)
        else:
            engine=SPUtility(item.source,item.base)
            f=None
        for name,params in corners.items():
            if cancel.is_set():break
            post(("start",name))
            def tick(done,total):
                post(("progress",name,done,total))
            try:
                if item.backend!="builtin":
                    from channel_backend import run_vendor
                    result=run_vendor(item,engine,params,f,cancel,lambda:post(("native",name,item.mode)))
                elif item.mode=="SPICE":
                    circuit=engine.compile(params)
                    values=[]
                    for i,x in enumerate(f):
                        if cancel.is_set():raise InterruptedError()
                        values.append(circuit.at(x))
                        if i%max(1,len(f)//25)==0:tick(i+1,len(f))
                    result=Result(f,values,circuit.refs)
                else:
                    result=engine.evaluate(params,cancel,tick)
                if cancel.is_set():raise InterruptedError()
                post(("result",name,result,params))
            except InterruptedError:break
            except (ValueError,ArithmeticError,OSError) as exc:
                post(("error",name,str(exc)))
    except (ValueError,ArithmeticError,OSError) as exc:
        post(("failed",str(exc)))
    finally:
        post(("finished",cancel.is_set()))


def channel_deck(bench):
    source=["* CSA channel without source or receiver termination",
            f".param source_ohm={bench.source_ohm:.14g} load_ohm={bench.load_ohm:.14g}",
            "P1 input 0 PORT=1 Z0=source_ohm","P2 output 0 PORT=2 Z0=load_ohm"]
    last="input"
    for i,stage in enumerate(bench.stages,1):
        node="output" if i==len(bench.stages) else f"node{i}"
        source.append(f".param r{i}={stage.resistance:.14g} c{i}={stage.capacitance_pf:.14g}p")
        source.append(f"R{i} {last} {node} r{i}")
        source.append(f"C{i} {node} 0 c{i}")
        last=node
    return "\n".join([*source,".lin sparcalc=1",".end",""])


class JobsWindow:
    def __init__(self,viewer,bench=None):
        self.viewer=viewer
        self.window=w=tk.Toplevel(viewer.root)
        w.title("双端口网络与角点作业")
        w.geometry("875x700")
        self.sets={}
        self.results={}
        self.snapshots={}
        self.queue=Queue()
        self.cancel=Event()
        self.thread=None
        self.after_id=None
        self.project=None
        top=ttk.Frame(w,padding=6);top.pack(fill="x")
        self.name=tk.StringVar(w)
        self.choose=ttk.Combobox(top,textvariable=self.name,state="readonly",width=16)
        self.choose.pack(side="left")
        self.choose.bind("<<ComboboxSelected>>",self.switch)
        for label,cmd in (("新建",self.new),("改名",self.rename),("打开运行集…",self.open),("保存运行集…",self.save)):
            ttk.Button(top,text=label,command=cmd).pack(side="left",padx=2)
        tab=ttk.Notebook(w);tab.pack(fill="both",expand=True,padx=6)
        self.tabs=tab
        config=ttk.Frame(tab,padding=6);tab.add(config,text="运行集")
        report=ttk.Frame(tab,padding=6);tab.add(report,text="作业结果")
        row=ttk.Frame(config);row.pack(fill="x")
        self.mode=tk.StringVar(w)
        ttk.Combobox(row,textvariable=self.mode,values=("SPICE","SPUTIL"),state="readonly",width=10).pack(side="left")
        ttk.Button(row,text="导入网表或 SPU…",command=self.import_source).pack(side="left",padx=4)
        ttk.Button(row,text="导出源文本…",command=self.export_source).pack(side="left",padx=2)
        ttk.Label(row,text="SPICE 支持双端口 RLC、E/G 和理想传输线。SPUTIL 支持读取、转换阻抗及输出。").pack(side="left")
        self.editor=tk.Text(config,height=12,font="TkFixedFont",undo=True)
        self.editor.pack(fill="both",expand=True,pady=4)
        bar=ttk.LabelFrame(config,text="SPICE 频率扫描",padding=4);bar.pack(fill="x")
        self.start=tk.StringVar(w);self.stop=tk.StringVar(w);self.count=tk.StringVar(w);self.spacing=tk.StringVar(w)
        for title,var in (("起点 (Hz)",self.start),("终点 (Hz)",self.stop),("总点数",self.count)):
            ttk.Label(bar,text=title).pack(side="left")
            ttk.Entry(bar,textvariable=var,width=9).pack(side="left",padx=(2,9))
        ttk.Combobox(bar,textvariable=self.spacing,values=("log","linear"),state="readonly",width=8).pack(side="left")
        launcher=ttk.Frame(config);launcher.pack(fill="x",pady=4)
        ttk.Label(launcher,text="求解器").pack(side="left")
        self.backend=ttk.Combobox(launcher,values=("本地独立求解","原厂本机程序","原厂 SSH 程序"),width=15,state="readonly")
        self.backend.pack(side="left",padx=3)
        ttk.Label(launcher,text="SSH 主机").pack(side="left",padx=(7,0))
        self.host=tk.StringVar(w)
        ttk.Entry(launcher,textvariable=self.host,width=22).pack(side="left",padx=3)
        ttk.Label(launcher,text="原厂后端使用该环境 PATH 中的 hspice 或 sputil。").pack(side="left")
        cornerbar=ttk.Frame(config);cornerbar.pack(fill="x",pady=(8,2))
        ttk.Label(cornerbar,text="角点按名称及顶层参数定义，例如 fast rlead=9 cpad=1.2p。SPUTIL 使用 zref_out=75。").pack(side="left")
        ttk.Button(cornerbar,text="生成参数组合…",command=self.sweep).pack(side="right")
        self.corners=tk.Text(config,height=4,font="TkFixedFont",undo=True)
        self.corners.pack(fill="x")
        self.table=ttk.Treeview(report,columns=("corner","status","info"),show="headings",selectmode="browse")
        for col,title,width in (("corner","运行集 / 角点",180),("status","状态",85),("info","详情",420)):
            self.table.heading(col,text=title);self.table.column(col,width=width)
        self.table.pack(fill="both",expand=True)
        self.table.bind("<Double-1>",lambda event:self.plot())
        buttons=ttk.Frame(report);buttons.pack(fill="x",pady=4)
        ttk.Button(buttons,text="打开 S 参数波形",command=self.plot).pack(side="left")
        ttk.Button(buttons,text="导出 Touchstone…",command=self.export).pack(side="left",padx=5)
        ttk.Button(buttons,text="重新运行选中角点",command=self.retry).pack(side="left")
        actions=ttk.Frame(w,padding=6);actions.pack(fill="x")
        self.run_btn=ttk.Button(actions,text="运行全部角点",command=self.run);self.run_btn.pack(side="left")
        self.stop_btn=ttk.Button(actions,text="停止",command=self.cancel.set,state="disabled");self.stop_btn.pack(side="left",padx=3)
        self.info=tk.StringVar(w);ttk.Label(actions,textvariable=self.info,wraplength=660).pack(side="left")
        initial=Runset()
        if bench is not None:
            initial=Runset(name="CSA 通道",source=channel_deck(bench),corners="typical")
        self.sets[initial.name]=initial
        self.active=initial.name
        self.display(initial)
        w.protocol("WM_DELETE_WINDOW",self.close)

    def display(self,item):
        self.active=item.name;self.name.set(item.name)
        self.choose.configure(values=list(self.sets))
        self.backend.current(("builtin","vendor","ssh").index(item.backend))
        self.host.set(item.host)
        for var,key in ((self.mode,"mode"),(self.start,"start"),(self.stop,"stop"),(self.count,"count"),(self.spacing,"spacing")):
            var.set(getattr(item,key))
        for widget,value in ((self.editor,item.source),(self.corners,item.corners)):
            widget.delete("1.0","end");widget.insert("1.0",value)
        self.base=item.base

    def current(self):
        return Runset(self.active,self.mode.get(),self.editor.get("1.0","end-1c"),self.corners.get("1.0","end-1c"),
                      self.start.get(),self.stop.get(),int(self.count.get()),self.spacing.get(),self.base,
                      ("builtin","vendor","ssh")[self.backend.current()],self.host.get().strip())

    def switch(self,event=None):
        target=self.name.get()
        try:self.sets[self.active]=self.current()
        except ValueError as err:
            self.name.set(self.active);self.info.set(str(err));return
        self.display(self.sets[target])

    def new(self):
        label=simpledialog.askstring("新建运行集","运行集名称",parent=self.window)
        if not label:return
        try:
            if label in self.sets:raise ValueError("名称已使用。")
            self.sets[self.active]=self.current()
            item=Runset(name=label);item.validate()
            self.sets[label]=item;self.display(item)
        except ValueError as err:self.info.set(str(err))

    def rename(self):
        label=simpledialog.askstring("重命名运行集","新名称",initialvalue=self.active,parent=self.window)
        if not label or label==self.active:return
        try:
            if label in self.sets:raise ValueError("名称已使用。")
            item=self.current();item.name=label;item.validate()
            del self.sets[self.active];self.sets[label]=item;self.display(item)
        except ValueError as err:self.info.set(str(err))

    def open(self):
        path=filedialog.askopenfilename(parent=self.window,filetypes=[("运行集","*.wvrun"),("所有文件","*")])
        if not path:return
        try:
            sets,name=load_project(path)
            self.sets=sets;self.project=path;self.display(sets[name])
        except (ValueError,OSError) as err:self.info.set(str(err))

    def save(self):
        try:
            item=self.current();self.sets[self.active]=item
            path=filedialog.asksaveasfilename(parent=self.window,defaultextension=".wvrun",filetypes=[("运行集","*.wvrun")])
            if path:save_project(path,self.sets,self.active);self.project=path;self.info.set("运行集已保存。")
        except (ValueError,OSError) as err:self.info.set(str(err))

    def import_source(self):
        path=filedialog.askopenfilename(parent=self.window,filetypes=[("电路 / SPUTIL",("*.sp","*.cir","*.ckt","*.spu","*.s2p")),("所有文件","*")])
        if not path:return
        try:
            p=Path(path)
            if p.suffix.lower() in (".spu",".s2p"):
                source=p.read_text(encoding="utf-8-sig") if p.suffix.lower()==".spu" else (
                       "NPORT 2\nTSTONEFILE "+shlex.quote(p.name)+"\nTSTONE_OUT network.s2p\n")
                SPUtility(source,p.parent)
                self.mode.set("SPUTIL");corners="original"
            else:
                source=import_deck(p)
                deck=Deck(source)
                self.mode.set("SPICE");corners="typical"
                if deck.sweep:
                    kind,density,lo,hi=deck.sweep
                    a,b=scalar(lo,{}),scalar(hi,{})
                    n=int(density)
                    if kind.lower() in ("dec","oct") and 0<a<b:
                        n=math.ceil(n*math.log(b/a,10 if kind.lower()=="dec" else 2)-1e-10)+1
                    if kind.lower() in ("dec","oct","lin"):
                        self.start.set(lo);self.stop.set(hi);self.count.set(n)
                        self.spacing.set("linear" if kind.lower()=="lin" else "log")
            self.editor.delete("1.0","end");self.editor.insert("1.0",source)
            self.corners.delete("1.0","end");self.corners.insert("1.0",corners)
            self.base=str(p.resolve().parent)
            self.info.set(p.name)
        except (ValueError,ArithmeticError,OSError) as err:self.info.set(str(err))

    def export_source(self):
        extension=".spu" if self.mode.get()=="SPUTIL" else ".sp"
        path=filedialog.asksaveasfilename(parent=self.window,defaultextension=extension,
                                          filetypes=[("源文本","*"+extension)])
        if path:
            try:
                with write_text_atomically(path) as out:out.write(self.editor.get("1.0","end-1c"))
                self.info.set("已导出编辑器中的源文本。")
            except OSError as err:self.info.set(str(err))

    def sweep(self):
        spec=simpledialog.askstring("参数组合","输入组名和各维取值，例如 load rlead=9,12,15 cpad=1p,2p",
                                    parent=self.window)
        if not spec:return
        try:
            line="sweep "+spec
            planned=corner_table(line)
            text=self.corners.get("1.0","end-1c").rstrip()+"\n"+line
            corner_table(text)
            self.corners.delete("1.0","end");self.corners.insert("1.0",text.lstrip("\n"))
            self.info.set(f"已添加 {len(planned)} 个参数组合。")
        except (ArithmeticError,ValueError) as err:self.info.set(str(err))

    def run(self):
        if self.thread is not None:return
        try:
            item=self.current();item.validate()
        except ValueError as err:self.info.set(str(err));return
        self.sets[self.active]=item
        self.launch(item)

    def launch(self,item):
        self.ids={}
        for name,params in corner_table(item.corners).items():
            key=self.table.insert("","end",values=(f"{item.name} / {name}","排队",""))
            self.ids[name]=key
            self.snapshots[key]=(item,name,params)
        self.tabs.select(1)
        self.cancel=Event()
        self.run_btn.configure(state="disabled");self.stop_btn.configure(state="normal")
        self.thread=Thread(target=execute,args=(item,self.cancel,self.queue.put),daemon=True)
        self.thread.start();self.poll()

    def retry(self):
        if self.thread is not None:
            self.info.set("请等当前作业结束，或先停止作业。");return
        keys=self.table.selection()
        if not keys:return
        item,name,params=self.snapshots[keys[0]]
        source=shlex.quote(name)+" "+" ".join(f"{k}={v:.17g}" for k,v in params.items())
        self.launch(replace(item,corners=source))

    def poll(self):
        while True:
            try:event=self.queue.get_nowait()
            except Empty:break
            kind,*values=event
            if kind=="finished":
                self.thread=None
                for key in self.ids.values():
                    if self.table.set(key,"status") in ("运行","排队"):
                        self.table.set(key,"status","已取消" if values[0] else "失败")
                self.info.set("作业已停止。" if values[0] else "作业结束。")
                self.run_btn.configure(state="normal");self.stop_btn.configure(state="disabled")
            elif kind=="failed":
                for key in self.ids.values():
                    self.table.set(key,"status","失败");self.table.set(key,"info",values[0])
            else:
                name=values[0];key=self.ids[name]
                if kind=="start":self.table.set(key,"status","运行")
                elif kind=="native":self.table.set(key,"info","正在执行 "+("HSPICE" if values[1]=="SPICE" else "SPUTIL"))
                elif kind=="progress":self.table.set(key,"info",f"{values[1]} / {values[2]} 个频点")
                elif kind=="error":
                    self.table.set(key,"status","失败");self.table.set(key,"info",values[1])
                elif kind=="result":
                    result,overrides=values[1:]
                    self.results[key]=(result,overrides)
                    self.table.set(key,"status","完成")
                    self.table.set(key,"info",f"{len(result.frequency)} 个频点，参考阻抗 {result.refs[0]:g} / {result.refs[1]:g} Ω")
                    self.table.selection_set(key);self.table.see(key)
        self.after_id=self.window.after(65,self.poll) if self.thread is not None else None

    def selection(self):
        ids=self.table.selection()
        if not ids or ids[0] not in self.results:
            self.info.set("请选择已完成的角点。");return None
        return ids[0]

    def plot(self):
        key=self.selection()
        if key:
            result,overrides=self.results[key]
            data=result.dataset();data.sweep_parameters=dict(overrides)
            self.viewer.load(data,self.table.set(key,"corner")+" · S 参数")

    def export(self):
        key=self.selection()
        if key:
            result=self.results[key][0]
            path=filedialog.asksaveasfilename(parent=self.window,defaultextension=".s2p",
                                              initialfile=result.filename or "network.s2p",filetypes=[("Touchstone","*.s2p")])
            if path:
                try:self.results[key][0].write(path)
                except OSError as err:self.info.set(str(err))

    def close(self):
        self.cancel.set()
        if self.after_id is not None:self.window.after_cancel(self.after_id)
        self.window.destroy()
