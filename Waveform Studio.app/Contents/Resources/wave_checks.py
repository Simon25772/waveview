"""Sample-aligned comparison for desktop runs and a documented subset of -compare rules."""
import bisect
import csv
from dataclasses import dataclass
import fnmatch
import heapq
import itertools
import math
from pathlib import Path
import re
import shlex
import tkinter as tk
from tkinter import filedialog, ttk

from analysis_tools import TIME_SCALE, sample
from workspace_io import write_text_atomically


@dataclass
class Check:
    name: str
    status: str
    points: int = 0
    violations: int = 0
    worst: float | None = None
    first: float | None = None
    unit: str = ""
    detail: str = ""


def scalar(text):
    match=re.fullmatch(r"([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)(meg|[fpnumkMG]?)(?:[sSvVaA]|Hz)?",str(text))
    if not match:
        raise ValueError(f"无效数值 {text}")
    scale={"":1,"f":1e-15,"p":1e-12,"n":1e-9,"u":1e-6,"m":1e-3,"k":1e3,"meg":1e6,"M":1e6,"G":1e9}
    value=float(match[1])*scale[match[2]]
    if not math.isfinite(value):
        raise ValueError("数值必须有限")
    return value


def samples(a,b,start,stop,fa,fb,step):
    if step:
        count=math.floor((stop-start)/step+1e-12)+1
        if count>10_000_000:
            raise ValueError("当前采样步长超过一千万个比较点，请缩短区间或加大步长")
        return (start+i*step for i in range(count))
    def knots(sig,factor):
        i=bisect.bisect_left(sig.time,start/factor)
        j=bisect.bisect_right(sig.time,stop/factor)
        return (sig.time[k]*factor for k in range(i,j))
    return (t for t,_ in itertools.groupby(heapq.merge((start,stop),knots(a,fa),knots(b,fb))))


def logic_at(s,t):
    i=bisect.bisect_right(s.time,t)-1
    return s.values[i] if i>=0 else None


def analog_at(s,t):
    # Roundoff in converting comparable axes can otherwise move an endpoint outside support.
    if s.time and t>s.time[-1] and math.isclose(t,s.time[-1],rel_tol=2e-15):
        t=s.time[-1]
    if s.time and t<s.time[0] and math.isclose(t,s.time[0],rel_tol=2e-15):
        t=s.time[0]
    return sample(s,t)


def compare(a,b,unit_a,unit_b,end_a,end_b,opts):
    fa,fb=TIME_SCALE.get(unit_a,1.),TIME_SCALE.get(unit_b,1.)
    if unit_a!=unit_b and not (unit_a in TIME_SCALE and unit_b in TIME_SCALE):
        return Check(a.name,"ERROR",detail="横轴单位不兼容")
    unit="s" if unit_a in TIME_SCALE else unit_a
    if not a.time or not b.time:
        return Check(a.name,"ERROR",detail="缺少采样点")
    from rule_sampling import thresholds,logic_at as value_as_logic
    digital="use_a2d_always" in opts or a.kind!="analog" or b.kind!="analog"
    limits=thresholds(opts.get("a2d_threshold",("1.5",)))
    target_limits=thresholds(opts.get("target_a2d_threshold",opts.get("a2d_threshold",("1.5",))))
    if digital and {a.kind,b.kind}=={"analog","bus"}:
        return Check(a.name,"ERROR",detail="请先将多位总线按量化比例转换为模拟波形")
    current=a.name.casefold().startswith("i(") and b.name.casefold().startswith("i(")
    prefix="i" if current else "v"
    abstol=scalar(opts.get(prefix+"_abstol",opts.get(prefix+"_tolerance",1e-9 if current else 5e-5)))
    reltext=str(opts.get(prefix+"_reltol",.01 if current else .001))
    direction=reltext[:1] if reltext.startswith(("+","-")) else ""
    reltol=abs(scalar(reltext))
    step=scalar(opts["step"]) if "step" in opts else None
    if abstol<0 or reltol<0 or (step is not None and step<=0):
        raise ValueError("容差须非负，步长须为正")
    support_a=(a.time[0]*fa,(a.time[-1] if a.kind=="analog" else end_a)*fa)
    support_b=(b.time[0]*fb,(b.time[-1] if b.kind=="analog" else end_b)*fb)
    start,stop=opts.get("time_range",(min(support_a[0],support_b[0]),max(support_a[1],support_b[1])))
    start,stop=scalar(opts.get("start",start)),scalar(opts.get("stop",stop))
    if start>stop:
        raise ValueError("比较区间起点大于终点")
    covered=all((lo<=start or math.isclose(lo,start,rel_tol=2e-15)) and
                (hi>=stop or math.isclose(hi,stop,rel_tol=2e-15)) for lo,hi in (support_a,support_b))
    start=max(start,support_a[0],support_b[0])
    stop=min(stop,support_a[1],support_b[1])
    if start>stop:
        return Check(a.name,"ERROR",unit=unit,detail="波形支持区间无交集")
    result=Check(a.name,"PASS",unit=unit)
    unknown=0
    points=opts.get("sample_points")
    if points is None:points=samples(a,b,start,stop,fa,fb,step)
    else:points=(x for x in points if start<=x<=stop)
    delay_tol=scalar(opts.get("t_tol",0))
    if delay_tol<0:raise ValueError("毛刺容差时间必须非负")
    run_start=run_end=None
    run_size=0
    def finish():
        nonlocal run_start,run_end,run_size
        if run_size and (not delay_tol or run_end-run_start>delay_tol):
            result.violations+=run_size
            if result.first is None:result.first=run_start
        run_size=0
    for x in points:
        if "when_matches" in opts and not opts["when_matches"](x):
            finish()
            continue
        if not digital:
            va,vb=analog_at(a,x/fa),analog_at(b,x/fb)
            if not math.isfinite(va) or not math.isfinite(vb):
                unknown+=1
                continue
            error=abs(va-vb)
            delta=vb-va
            deviation=delta if direction=="+" else -delta if direction=="-" else error
            failed=deviation>max(abstol,abs(va)*reltol)
            result.worst=error if result.worst is None else max(error,result.worst)
        else:
            va,vb=value_as_logic(a,x,fa,limits),value_as_logic(b,x,fb,target_limits)
            if va is None or vb is None:
                unknown+=1
                continue
            n=min(len(va),len(vb))
            failed=any(u!=v and not ("ignorex" in opts and "x" in (u,v)) and
                       not ("ignorez" in opts and "z" in (u,v)) for u,v in zip(va[-n:],vb[-n:]))
        result.points+=1
        if failed:
            if not run_size:run_start=x
            run_end=x
            run_size+=1
        else:finish()
    finish()
    if unknown or not covered:
        result.status="INCOMPLETE"
        result.detail=f"未知采样 {unknown}；区间覆盖{'完整' if covered else '不完整'}"
    if result.violations:
        result.status="FAIL"
    return result


def compare_runs(a,b,opts):
    from rule_sampling import prepare
    opts=prepare(a,b,opts)
    patterns=opts.get("signal",["*"])
    names={}
    for signal in b.signals:
        for n in {signal.name,getattr(signal,"native_name",signal.name)}:names.setdefault(n,[]).append(signal)
    rows=[]
    for s in a.signals:
        aliases={s.name,getattr(s,"native_name",s.name)}
        if not any(n==p or fnmatch.fnmatchcase(n,p) for n in aliases for p in patterns):
            continue
        mapping=opts.get("map",{})
        target=next((mapping[n] for n in aliases if n in mapping),s.name)
        matches=names.get(target,[])
        if len(matches)!=1:
            rows.append(Check(s.name,"ERROR",detail=f"目标文件中有 {len(matches)} 个匹配信号"))
        else:
            rows.append(compare(s,matches[0],a.unit,b.unit,a.end,b.end,opts))
    if not rows:
        rows.append(Check(", ".join(patterns),"ERROR",detail="参考文件未匹配到信号"))
    return rows


def read_rules(path,content=None):
    rules,checks,aliases={},[],{}
    block=kind=name=None
    defaults={}
    options={"master","target","signal","step","time_range","v_abstol","i_abstol","v_tolerance",
             "i_tolerance","start","stop","upper_bound","lower_bound","bound_sig1","bound_sig2","pattern_check",
             "monotonicity_check","mapfile","report_vio_sig_only","v_reltol","i_reltol","use_sim_steps","show_diff","show_maxmin","ignorex","ignorez","map"}
    options.update(("ref_clock","ref_threshold","x_values","use_a2d_always","a2d_threshold","t_tol","when"))
    if content is None:
        content=Path(path).read_text(encoding="utf-8-sig")
    for n,line in enumerate(content.splitlines(),1):
        if not line.strip() or line.lstrip().startswith(";"):
            continue
        words=shlex.split(line)
        if "=" in words[0]:
            key,value=words[0].split("=",1)
            words=[key,*([value] if value else []),*words[1:]]
        elif len(words)>1 and words[1]=="=":
            words.pop(1)
        key=words[0].lower()
        global_option=block is None and key in options
        if block is None and not global_option:
            if key=="alias" and len(words)>=3:
                aliases[words[1]]=" ".join(words[2:])
            elif key in ("rule","check") and words[-1].lower()=="begin":
                kind=key
                name=words[1] if len(words)>2 else ""
                block={}
            else:
                raise ValueError(f"第 {n} 行需要 rule 或 check 块")
        elif key=="end":
            if kind=="rule":
                rules[name]=block
            block=None
        elif kind=="check" and key=="rule":
            source=rules.get(words[1])
            if not source:
                raise ValueError(f"第 {n} 行规则不存在")
            checks.append((words[1],{**defaults,**source,**block}))
        else:
            dest=defaults if global_option else block
            vals=[aliases.get(arg,arg) for arg in words[1:]]
            if key not in options:
                raise ValueError(f"暂不支持规则选项 {key}（第 {n} 行）")
            if key=="when" and kind=="check" and block is not None:dest["when_target"]=True
            if key=="a2d_threshold" and kind=="check" and block is not None:
                if len(vals) not in (1,2):raise ValueError("A/D 阈值需要一个或两个电平")
                dest["target_a2d_threshold"]=vals
            elif key=="when":dest[key]=" ".join(vals)
            elif key=="ref_clock" and len(vals)==2:dest[key]=(vals[0],vals[1].lower())
            elif key=="a2d_threshold" and len(vals) in (1,2):dest[key]=vals
            elif key=="map":
                if len(vals)!=2:
                    raise ValueError("map 需要源信号和目标信号")
                dest.setdefault("map",{})[vals[0]]=vals[1]
            elif key=="mapfile" and len(vals)==1:
                filename=Path(vals[0])
                if not filename.is_absolute():
                    filename=Path(path).resolve().parent/filename
                for mapping in filename.read_text(encoding="utf-8-sig").splitlines():
                    if mapping.strip() and not mapping.lstrip().startswith(";"):
                        pair=shlex.split(mapping)
                        if len(pair) not in (1,2):
                            raise ValueError("映射文件需要每行一个或两个信号")
                        dest.setdefault("map",{})[pair[0]]=pair[-1]
            elif key in ("use_a2d_always","monotonicity_check","report_vio_sig_only","show_diff","show_maxmin","use_sim_steps","ignorex","ignorez"):
                if vals:
                    raise ValueError(f"{key} 应无参数")
                dest[key]=True
            elif key in ("target","signal","time_range","x_values"):
                fields=[v.strip() for arg in vals for v in arg.split(",") if v.strip()]
                if key=="time_range" and len(fields)==1:
                    fields=fields[0].split()
                if (key=="time_range" and len(fields)!=2) or not fields:
                    raise ValueError(f"第 {n} 行参数数目不正确")
                dest[key]=fields
            elif len(vals)==1:
                dest[key]=vals[0]
            else:
                raise ValueError(f"第 {n} 行无效参数")
    if block is not None or not checks:
        raise ValueError("规则文件需要完整的规则和检查块")
    return checks


HEADER=("规则","参考","目标","信号","判定","有效点数","超差点数","最大绝对差","首个超差坐标","横轴单位","说明")


def fields(label,master,target,r):
    return (label,master,target,r.name,r.status,r.points,r.violations,r.worst,r.first,r.unit,r.detail)


def check_target(data,opts,master=None):
    patterns=opts.get("signal",["*"])
    envelope="bound_sig1" in opts or "bound_sig2" in opts
    bounds="upper_bound" in opts or "lower_bound" in opts
    pattern=opts.get("pattern_check")
    monotonic=opts.get("monotonicity_check",False)
    if sum((envelope,bounds,pattern is not None,monotonic))!=1:
        raise ValueError("一个规则只能指定一种检查")
    if envelope:
        if master is None or not {"bound_sig1","bound_sig2"}<=opts.keys():
            raise ValueError("包络检查需要参考文件和两条边界信号")
        if master.unit!=data.unit and not (master.unit in TIME_SCALE and data.unit in TIME_SCALE):
            raise ValueError("包络与待检波形的横轴不兼容")
        edges=[]
        for key in ("bound_sig1","bound_sig2"):
            found=[s for s in master.signals if s.name==opts[key] and s.kind=="analog"]
            if len(found)!=1:
                raise ValueError("边界信号需要唯一的模拟轨道 "+opts[key])
            edges.append(found[0])
    if pattern is not None and not re.fullmatch(r"[01xz]+",pattern,re.IGNORECASE):
        raise ValueError("逻辑模式由 0、1、X 和 Z 组成")
    lo=scalar(opts["lower_bound"]) if "lower_bound" in opts else -math.inf
    hi=scalar(opts["upper_bound"]) if "upper_bound" in opts else math.inf
    if lo>hi:
        raise ValueError("下限超过上限")
    factor=TIME_SCALE.get(data.unit,1.)
    start,stop=opts.get("time_range",(data.start*factor,data.end*factor))
    start,stop=scalar(opts.get("start",start)),scalar(opts.get("stop",stop))
    if start>stop:
        raise ValueError("检查范围无效")
    rows=[]
    for s in data.signals:
        aliases={s.name,getattr(s,"native_name",s.name)}
        if not any(n==p or fnmatch.fnmatchcase(n,p) for n in aliases for p in patterns):
            continue
        r=Check(s.name,"PASS",unit="s" if data.unit in TIME_SCALE else data.unit)
        rows.append(r)
        if (pattern is not None and s.kind!="digital") or (pattern is None and s.kind!="analog"):
            r.status,r.detail="ERROR","信号类型与规则不符"
            continue
        unknown=0
        matches=[]
        window=[]
        last=None
        initial=0
        candidate=None
        for i in range(bisect.bisect_left(s.time,start/factor),bisect.bisect_right(s.time,stop/factor)):
            t=s.time[i]*factor
            val=s.values[i]
            if pattern is not None:
                window.append((t,val.lower()))
                if len(window)>len(pattern):
                    del window[0]
                if len(window)==len(pattern) and "".join(v for _,v in window)==pattern.lower():
                    matches.append(window[0][0])
                    window.clear()
                r.points+=1
                continue
            if not math.isfinite(val):
                unknown+=1
                last=candidate=None
                initial=0
                continue
            if envelope:
                t_master=t/TIME_SCALE.get(master.unit,1.)
                limits=[analog_at(edge,t_master) for edge in edges]
                if not all(map(math.isfinite,limits)):
                    unknown+=1
                    continue
                lo,hi=sorted(limits)
            r.points+=1
            if monotonic:
                if last is not None and val!=last:
                    direction=1 if val>last else -1
                    if not initial:
                        initial=direction
                    elif direction!=initial and candidate is None:
                        candidate=t
                    elif direction==initial and candidate is not None:
                        matches.append(candidate)
                        candidate=None
                last=val
            elif val<lo or val>hi:
                matches.append(t)
                r.worst=max(r.worst or 0.,lo-val,val-hi)
        r.first=matches[0] if matches else None
        if pattern is not None:
            r.detail="匹配位置 "+", ".join(format(t,".9g") for t in matches) if matches else "未找到模式"
        elif matches:
            r.status,r.violations="FAIL",len(matches)
        if (unknown or not r.points) and r.status=="PASS":
            r.status,r.detail="INCOMPLETE",f"有效点 {r.points}，未知点 {unknown}"
    return rows or [Check(", ".join(patterns),"ERROR",detail="未匹配到信号")]


def run_file(path,out,content=None):
    from file_input import load_plots
    cache={}
    def load(name):
        p=Path(name)
        if not p.is_absolute() and not p.exists():
            p=Path(path).resolve().parent/p
        p=p.resolve()
        if p not in cache:
            plots=load_plots(p)
            if len(plots)!=1:
                raise ValueError(f"{p.name} 含有多组数据，请在桌面选择要比较的组")
            cache[p]=plots[0][1]
        return cache[p]
    writer=csv.writer(out)
    writer.writerow(HEADER)
    ok=True
    for label,opts in read_rules(path,content):
        master=opts.get("master")
        unary=any(k in opts for k in ("upper_bound","lower_bound","bound_sig1","bound_sig2","monotonicity_check","pattern_check"))
        if (not master and not unary) or not opts.get("target"):
            raise ValueError("规则缺少参考或目标文件")
        for target in opts["target"]:
            data=load(target)
            ref=load(master) if master else None
            rows=check_target(data,opts,ref) if unary else compare_runs(ref,data,opts)
            for row in rows:
                if opts.get("report_vio_sig_only") and row.status=="PASS":
                    continue
                writer.writerow(fields(label,master,target,row))
                ok=ok and row.status=="PASS"
    return ok


def open_checks(viewer):
    runs=list(viewer.runs)
    if len(runs)<2:
        from tkinter import messagebox
        messagebox.showinfo("波形回归比较","请打开两个数据集，作为参考与目标。",parent=viewer.root)
        return
    win=tk.Toplevel(viewer.root)
    win.title("波形回归比较")
    win.geometry("820x460")
    box=ttk.Frame(win,padding=10)
    box.pack(fill="both",expand=True)
    names=[f"{i+1} · {r[0]}" for i,r in enumerate(runs)]
    choices=[]
    for caption,i in (("参考",viewer.current),("目标",(viewer.current+1)%len(runs))):
        row=ttk.Frame(box)
        row.pack(fill="x")
        ttk.Label(row,text=caption,width=7).pack(side="left")
        choice=ttk.Combobox(row,state="readonly",values=names)
        choice.current(i)
        choice.pack(side="left",fill="x",expand=True)
        choices.append(choice)
    controls=ttk.Frame(box)
    controls.pack(fill="x",pady=7)
    options={}
    for key,label,value in (("signal","信号","*"),("v_abstol","绝对容差","5e-5"),("v_reltol","相对容差","0.001")):
        ttk.Label(controls,text=label).pack(side="left")
        v=tk.StringVar(win,value)
        ttk.Entry(controls,textvariable=v,width=11).pack(side="left",padx=3)
        options[key]=v
    table=ttk.Treeview(box,columns=("name","status","n","bad","error","first","unit"),show="headings")
    for col,text in zip(table["columns"],HEADER[3:-1]):
        table.heading(col,text=text)
        table.column(col,width=95,minwidth=35)
    table.pack(fill="both",expand=True)
    status=tk.StringVar(win)
    ttk.Label(box,textvariable=status).pack(anchor="w")
    rows=[]
    def run():
        table.delete(*table.get_children())
        rows.clear()
        a,b=[runs[w.current()] for w in choices]
        opts={k:v.get() for k,v in options.items()}
        opts.update(signal=[opts["signal"]],i_abstol=opts["v_abstol"],i_reltol=opts["v_reltol"])
        try:
            for r in compare_runs(a[1],b[1],opts):
                record=fields("GUI",a[0],b[0],r)
                rows.append(record)
                table.insert("","end",values=tuple("" if v is None else v for v in record[3:-1]))
            status.set(f"{len(rows)} 个信号，{sum(row[4]=='PASS' for row in rows)} 个通过")
        except (ValueError,ArithmeticError) as exc:
            status.set(str(exc))
    def export():
        run()
        if not rows:
            return
        p=filedialog.asksaveasfilename(parent=win,defaultextension=".csv",filetypes=[("CSV","*.csv")])
        if p:
            try:
                with write_text_atomically(p) as out:
                    writer=csv.writer(out)
                    writer.writerow(HEADER)
                    writer.writerows(rows)
            except OSError as exc:
                status.set(str(exc))
    ttk.Button(controls,text="比较",command=run).pack(side="left",padx=4)
    ttk.Button(controls,text="导出",command=export).pack(side="left")
    run()
    return win


def rule_window(viewer):
    import io
    win=tk.Toplevel(viewer.root)
    win.title("波形回归规则")
    win.geometry("950x620")
    top=ttk.Frame(win,padding=6)
    top.pack(fill="x")
    options=("波形比较","上下界","包络","单调性","逻辑模式")
    kind=ttk.Combobox(top,values=options,width=10,state="readonly")
    kind.current(0)
    kind.pack(side="left")
    root=Path.cwd()
    path=root/"waveforms.rule"
    split=ttk.Panedwindow(win,orient="vertical")
    split.pack(fill="both",expand=True,padx=6)
    editor=tk.Text(split,undo=True,height=12,wrap="none")
    split.add(editor,weight=1)
    lower=ttk.Frame(split)
    split.add(lower,weight=1)
    cols=("信号","判定","点数","超差数","首次坐标","说明")
    table=ttk.Treeview(lower,columns=cols,show="headings")
    for col,w in zip(cols,(150,80,60,70,120,330)):
        table.column(col,width=w,minwidth=40)
        table.heading(col,text=col)
    table.pack(fill="both",expand=True)
    status=tk.StringVar(win)
    ttk.Label(win,textvariable=status,padding=(8,4)).pack(fill="x")
    def template(event=None):
        active=viewer.runs[viewer.current]
        def source(run,default):
            return str((run[2] or {}).get("source_path",default))
        others=[r for r in viewer.runs if r is not active and (r[2] or {}).get("source_path")]
        master=source(others[-1],"reference.raw") if others else "reference.raw"
        target=source(active,"target.raw")
        spec={
            "波形比较":[f'master "{master}"',"use_sim_steps","v_abstol 50u","v_reltol 0.001"],
            "上下界":["upper_bound 1.2","lower_bound 0"],
            "包络":[f'master "{master}"','bound_sig1 "upper"','bound_sig2 "lower"'],
            "单调性":["monotonicity_check"],"逻辑模式":["pattern_check 101"],
        }[kind.get()]
        block="rule inspect begin\n  "+"\n  ".join(spec)+'\nend\ncheck begin\n  target "'+target+'"\n  signal *\n  rule inspect\nend\n'
        editor.insert("insert",block)
    def open_file():
        nonlocal path
        name=filedialog.askopenfilename(parent=win,filetypes=[("检查规则","*.rule"),("所有文件","*")])
        if name:
            try:
                content=Path(name).read_text(encoding="utf-8-sig")
                editor.delete("1.0","end")
                editor.insert("1.0",content)
                path=Path(name)
                win.title("波形回归规则 · "+path.name)
            except OSError as e:status.set(str(e))
    def save():
        nonlocal path
        name=filedialog.asksaveasfilename(parent=win,initialfile=path.name,defaultextension=".rule",filetypes=[("检查规则","*.rule")])
        if name:
            try:
                content=editor.get("1.0","end-1c")
                read_rules(name,content)
                with write_text_atomically(name) as f:f.write(content)
                path=Path(name)
                status.set("已保存 "+str(path))
            except (OSError,ValueError) as e:status.set(str(e))
    records=[]
    def run():
        table.delete(*table.get_children())
        records.clear()
        output=io.StringIO()
        try:
            run_file(path,output,editor.get("1.0","end-1c"))
            records.extend(list(csv.reader(io.StringIO(output.getvalue())))[1:])
            for i,row in enumerate(records):
                table.insert("","end",iid=str(i),values=[row[j] for j in (3,4,5,6,8,10)])
            status.set(f"{len(records)} 条结果，{sum(r[4]=='FAIL' for r in records)} 条失败")
        except (OSError,ValueError,ArithmeticError,csv.Error) as e:status.set(str(e))
    def jump(event=None):
        sel=table.selection()
        if not sel:return
        row=records[int(sel[0])]
        if not row[8]:
            status.set("此结果没有可定位的坐标")
            return
        source=Path(row[2])
        if not source.is_absolute() and not source.exists():source=path.parent/source
        source=str(source.resolve())
        index=next((i for i,r in enumerate(viewer.runs) if (r[2] or {}).get("source_path")==source),None)
        if index is None:
            if not viewer.open_path(source):return
        else:viewer.switch(index)
        hits=[i for i,s in enumerate(viewer.data.signals) if s.name==row[3]]
        if len(hits)==1:
            viewer.selected.add(hits[0])
            viewer.highlighted=set(hits)
            viewer.filter_list()
        x=float(row[8])/TIME_SCALE.get(viewer.data.unit,1.)
        viewer.cursors[viewer.active_cursor.get()]=x
        if not viewer.left<=x<=viewer.right:viewer.fit()
        viewer.draw()
    def export():
        if not records:return
        dest=filedialog.asksaveasfilename(parent=win,defaultextension=".csv",filetypes=[("CSV","*.csv")])
        if dest:
            try:
                with write_text_atomically(dest) as f:
                    writer=csv.writer(f)
                    writer.writerow(HEADER)
                    writer.writerows(records)
            except OSError as e:status.set(str(e))
    for label,fn in (("插入规则",template),("打开…",open_file),("保存…",save),("运行",run),("定位波形",jump),("导出结果…",export)):
        ttk.Button(top,text=label,command=fn).pack(side="left",padx=2)
    table.bind("<Double-Button-1>",jump)
    template()
    return win


def difference_intervals(a,b,fa,fb,tolerance,dump_all=False):
    """Intervals where the absolute difference of two PWL traces exceeds tolerance."""
    if tolerance<0 or not math.isfinite(tolerance):
        raise ValueError("差值阈值需要非负有限数")
    if a.kind!="analog" or b.kind!="analog" or not a.time or not b.time:
        raise ValueError("请选择两条有采样点的模拟信号")
    start=max(a.time[0]*fa,b.time[0]*fb)
    stop=min(a.time[-1]*fa,b.time[-1]*fb)
    if stop<start:
        raise ValueError("信号没有共同区间")
    runs=[]
    quiet=[]
    last_x=last_y=None
    for x in samples(a,b,start,stop,fa,fb,None):
        sides=[False]
        for sig,f in ((a,fa),(b,fb)):
            t=x/f
            if bisect.bisect_right(sig.time,t)-bisect.bisect_left(sig.time,t)>1:
                sides=[True,False]
                break
        for left in sides:
            raw=sample(a,x/fa,left_limit=left)-sample(b,x/fb,left_limit=left)
            if not math.isfinite(raw):
                raise ValueError("比较区间含缺失或未知值")
            if last_x is not None and x>last_x:
                cuts=[last_x,x]
                if raw!=last_y:
                    for bound in (-tolerance,tolerance):
                        u=(bound-last_y)/(raw-last_y)
                        if 0<u<1:cuts.append(last_x+u*(x-last_x))
                cuts.sort()
                for l,r in zip(cuts,cuts[1:]):
                    y=last_y+(raw-last_y)*((l-last_x+r-last_x)/(2*(x-last_x)))
                    if r>l and abs(y)>tolerance:
                        if runs and runs[-1][1]==l:
                            runs[-1]=(runs[-1][0],r)
                        else:runs.append((l,r))
            if dump_all and not left and abs(raw)<=tolerance:
                quiet.append((x,0.))
            last_x,last_y=x,raw
    return sorted(quiet+[(l,r-l) for l,r in runs])


def register_rules(engine):
    def check_file(rule,path):
        with write_text_atomically(path) as stream:
            run_file(rule,stream)
    def difference(wa,wb,*options):
        tol=0.
        all_points=False
        for option in options:
            if option=="-dumpall":
                all_points=True
            elif option.startswith("tol="):
                tol=scalar(option.split("=",1)[1])
            else:raise ValueError("支持 tol=<阈值> 和 -dumpall")
        wa,wb=engine.scanner.resolve(wa),engine.scanner.resolve(wb)
        ua,ub=engine.file_of(wa).data.unit,engine.file_of(wb).data.unit
        if ua!=ub and not (ua in TIME_SCALE and ub in TIME_SCALE):
            raise ValueError("比较轨道的横轴单位不同")
        rows=difference_intervals(engine.signal(wa),engine.signal(wb),engine.scale(wa),engine.scale(wb),tol,all_points)
        handle=engine.scanner.new_signal("diff_"+wa+"_"+wb,"analog")
        for x,y in rows:
            engine.scanner.append_real(handle,x,y)
        return handle
    engine.register("sx_compare_waveform",difference)
    engine.register("sx_check_waveform",check_file)
