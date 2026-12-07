"""Waveform arithmetic with signal-name operands, piecewise-linear alignment and scalar reductions."""
import ast
import math
import re
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, ttk

from formula_math import Wave,WaveFamily,compute
from workspace_io import write_text_atomically

QUALIFIED=re.compile(r"""['"](\d+)\|([^'"]+)['"]""")


def indexed_sources(formula,datasets):
    from copy import copy
    from frequency_metrics import complex_pairs,complex_signal
    refs={}
    for match in QUALIFIED.finditer(formula):
        index,name=int(match[1]),match[2]
        if index>=len(datasets):raise ValueError(f"找不到第 {index} 号波形文件")
        data=datasets[index]
        found=[s for s in data.signals if s.name==name]
        if not found and (pair:=complex_pairs(data).get(name)) is not None:
            found=[complex_signal(name,pair)]
        if len(found)!=1:raise ValueError(f"文件 {index} 中 {name} 有 {len(found)} 个匹配项")
        sig=copy(found[0])
        sig.axis_unit=data.unit
        sig.source_end=data.end
        sig.carrier_magnitude=getattr(sig,"carrier_magnitude",data.carrier_magnitude)
        if hasattr(data,"sweep_family"):sig.sweep_family=data.sweep_family
        refs[f"{index}|{name}"]=sig
    return refs


def normalize_math(source):
    source=source.replace("&&"," and ").replace("||"," or ").replace("^","**")
    # SPICE engineering suffixes in numeric literals use SI seconds on time axes.
    prefix={"f":1e-15,"p":1e-12,"n":1e-9,"u":1e-6,"m":1e-3,"k":1e3,"meg":1e6,"g":1e9,"t":1e12}
    source=re.sub(r"(?<![\w.])(\d+(?:\.\d*)?|\.\d+)(meg|[fpnumkgt])\b",
                  lambda m:str(float(m[1])*prefix[m[2].lower()]),source,flags=re.I)
    return source


def evaluate(formula, dataset, handles=None,library=None):
    from waveview import Signal
    if not formula.strip() or len(formula)>4096:
        raise ValueError("请输入 1 至 4096 字符的方程")
    assignment=re.fullmatch(r"\s*([\w.:-]+)\s*=(?!=)\s*(.+)",formula,flags=re.S)
    name,source=assignment.groups() if assignment else (formula.strip(),formula.strip())
    by_name={}
    for sig in dataset.signals:
        by_name.setdefault(sig.name,[]).append(sig)
    from frequency_metrics import complex_pairs,complex_signal
    pairs=complex_pairs(dataset)
    for label in pairs:
        if label in source:
            by_name.setdefault(label,[])
    for handle, sig in (handles or {}).items():
        by_name[handle]=[sig]
    operands=[]
    def reference(label):
        found=by_name.get(label,[])
        if not found and label in pairs:
            found=by_name[label]=[complex_signal(label,pairs[label])]
        if len(found)!=1:
            raise ValueError(f"信号 {label} 有 {len(found)} 个匹配项")
        for i,s in enumerate(operands):
            if s is found[0]:
                return f"__w{i}"
        operands.append(found[0])
        return f"__w{len(operands)-1}"
    # Protect explicit references from the subsequent bare-name replacement.
    source=re.sub(r"@\{([^{}]+)\}",lambda m:reference(m[1]),source)
    source=QUALIFIED.sub(lambda m:reference(m[1]+"|"+m[2]),source)
    candidates=sorted((s for s in by_name if s and s in source and not s.startswith("__w")
                      and (s in (handles or {}) or not any(getattr(v,"implicit_expression",False) for v in by_name[s]))),
                      key=len,reverse=True)
    if candidates:
        pattern=r"(?<![\w.])(?:"+"|".join(re.escape(s) for s in candidates)+r")(?![\w.])"
        # Quoted options such as rf('sp',…) must survive a same-named signal.
        pieces=re.split(r"""('[^']*'|"[^"]*")""",source)
        for i in range(0,len(pieces),2):
            pieces[i]=re.sub(pattern,lambda m:reference(m[0]),pieces[i])
        source="".join(pieces)
    source=normalize_math(source)
    try:
        tree=ast.parse(source.strip(),mode="eval").body
    except SyntaxError as e:
        raise ValueError("方程语法错误") from e
    result=compute(tree,{f"__w{i}":v for i,v in enumerate(operands)},dataset.unit,dataset.end,dataset,library)
    result=result_signal(result,name,dataset.unit,not assignment)
    if isinstance(result,Signal) and not assignment and re.search(r"[^\w.:\-]",result.name):
        result.implicit_expression=True
    return result


def result_signal(result,name,unit,honor_label=False):
    from waveview import Signal
    if isinstance(result,WaveFamily):
        members=[result_signal(w,name+" · "+label,unit) for label,w in zip(result.labels,result.members)]
        if not members or len({part.axis_unit for part in members})!=1:
            raise ValueError("多条曲线须共享同一横轴量纲")
        first=members[0]
        group=Signal(name,first.time,first.values,first.kind)
        group.axis_unit=first.axis_unit
        group.family_labels=result.labels
        group.family_members=members
        return group
    if isinstance(result,Wave):
        if result.logic is not None:
            source=result.logic
            if honor_label:
                name=getattr(source,"formula_label",name)
            if getattr(source,"compress_display",False):
                indices=[i for i,v in enumerate(source.values)
                         if i==0 or i==len(source.values)-1 or source.values[i-1]!=v]
                trace=Signal(name,[source.time[i] for i in indices],[source.values[i] for i in indices],source.kind)
                trace.full_logic=source
            else:
                trace=Signal(name,source.time,source.values,source.kind)
            trace.axis_unit=result.axis_unit or unit
            return trace
        complex_output=any(isinstance(y,complex) for y in result.values)
        trace=Signal(name,result.time,result.values if complex_output else [float(y) for y in result.values],
                     "complex" if complex_output else "analog")
        trace.axis_unit=result.axis_unit or unit
        for prop in ("point_ids","parameter_names","y_label","y_unit"):
            if hasattr(result,prop):setattr(trace,prop,getattr(result,prop))
        if (carrier:=getattr(result,"carrier_magnitude",None)) is not None:
            trace.carrier_magnitude=carrier
        return trace
    return result


def display_signals(signal):
    from waveview import Signal
    for trace in getattr(signal,"family_members",[signal]):
        if trace.kind!="complex":
            yield trace
            continue
        for suffix,component in (("Re","real"),("Im","imag")):
            part=Signal(trace.name+" · "+suffix,trace.time,[getattr(y,component) for y in trace.values])
            part.axis_unit=trace.axis_unit
            yield part


def open_equations(viewer):
    from equation_library import shared_library
    library=shared_library(viewer)
    win=tk.Toplevel(viewer.root)
    win.title("方程与宏")
    win.geometry("670x440")
    frame=ttk.Frame(win,padding=10)
    frame.pack(fill="both",expand=True)
    ttk.Label(frame,text="每行一个方程。可写名称 = 表达式，后续行可引用已生成的曲线。").pack(anchor="w")
    editor=tk.Text(frame,height=9,undo=True)
    editor.pack(fill="both",expand=True)
    def insert_signal():
        indices=viewer.browser.rows() or viewer.selected_indices()
        if indices:
            editor.insert("insert","@{"+viewer.data.signals[indices[0]].name+"}")
    note=tk.StringVar(win)
    def run():
        from waveview import Signal,Dataset
        from copy import copy
        working=copy(viewer.data)
        working.signals=list(viewer.data.signals)
        lines=[l.strip() for l in editor.get("1.0","end-1c").splitlines() if l.strip()]
        from tcl_eye import Eye
        from batch_tcl import Interpreter
        eye_engine=None
        eye_names={}
        outputs=[]
        summaries=[]
        try:
            for i,line in enumerate(lines,1):
                refs=indexed_sources(line,[d for _,d,_ in viewer.runs])
                refs.update(eye_names)
                result=evaluate(line,working,refs,getattr(viewer,"equation_library",None))
                if isinstance(result,Eye):
                    if eye_engine is None:eye_engine=Interpreter(viewer)
                    key=eye_engine.eyes.store(result)
                    assignment=re.match(r"^\s*([\w.:-]+)\s*=(?!=)",line)
                    if assignment:eye_names[assignment[1]]=result
                    eye_engine.eyes.display(key)
                    summaries.append(f"眼图 {sum(map(len,result.paths.values()))} 段")
                elif isinstance(result,Signal):
                    if any(s.name==result.name for s in working.signals):
                        raise ValueError(f"曲线名称已存在 {result.name}")
                    working.signals.append(result)
                    for part in display_signals(result):
                        if part is not result:
                            if any(s.name==part.name for s in working.signals):
                                raise ValueError(f"曲线名称已存在 {part.name}")
                            working.signals.append(part)
                        outputs.append(part)
                else:
                    summaries.append(f"{line} = {result:.9g}")
            groups={}
            for signal in outputs:
                groups.setdefault(signal.axis_unit,[]).append(signal)
            same_domain=groups.pop(working.unit,[])
            if same_domain:
                viewer.add_signals(same_domain)
            for unit,signals in groups.items():
                lo=min(s.time[0] for s in signals)
                hi=max(s.time[-1] for s in signals)
                viewer.load(Dataset(signals,lo,hi,unit),f"方程 · {unit}")
            note.set("；".join(summaries+[f"添加 {len(outputs)} 条派生轨道"]))
        except (ValueError,ArithmeticError,RecursionError) as exc:
            note.set(f"第 {i} 行：{exc}")
    def save():
        p=filedialog.asksaveasfilename(parent=win,defaultextension=".wveq",filetypes=[("方程宏","*.wveq")])
        if p:
            try:
                with write_text_atomically(p) as stream: stream.write(editor.get("1.0","end-1c"))
            except OSError as exc: note.set(str(exc))
    def load():
        p=filedialog.askopenfilename(parent=win,filetypes=[("方程宏","*.wveq")])
        if p:
            try:
                content=Path(p).read_text(encoding="utf-8")
                editor.delete("1.0","end"); editor.insert("1.0",content)
            except (OSError,ValueError) as exc: note.set(str(exc))
    actions=ttk.Frame(frame)
    actions.pack(fill="x")
    for label,cmd in (("插入高亮信号",insert_signal),("计算",run),("打开宏",load),("保存宏",save),("定义函数…",lambda:library.dialog(win))):
        ttk.Button(actions,text=label,command=cmd).pack(side="left")
    ttk.Label(frame,text="示例：risetime(A,0.1,0.9)、dutycycle(A,0.5,1)、bw3db(A)、mag(fft(A,0,1u,1024,hann))、histo(A,32)。A 可用「插入高亮信号」替换。",wraplength=620).pack(anchor="w",pady=5)
    ttk.Label(frame,textvariable=note,wraplength=620).pack(anchor="w")
    return win
