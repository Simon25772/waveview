"""Continuous folded-eye mask intersection and source-synchronous aperture timing."""
import bisect
import csv
from dataclasses import dataclass
import json
import math
from pathlib import Path
import re
import tkinter as tk
from tkinter import ttk,filedialog

from analysis_tools import TIME_SCALE,calculate,clipped
from hspice_measure import scalar
from timing_tools import edge_runs
from workspace_io import write_text_atomically


@dataclass
class Mask:
    name: str
    points: list
    closed: bool


def parse_masks(text,period_seconds,ymin,ymax):
    if not all(map(math.isfinite,(period_seconds,ymin,ymax))) or period_seconds<=0 or ymin>=ymax:
        raise ValueError("UI 和幅值上下限无效。")
    masks=[]
    title=kind=None;points=[];number=1
    def stroke():
        nonlocal points,number
        if not points:return
        if len(points)<2:raise ValueError(f"{title} 的路径少于两个顶点。")
        closed=len(points)>=4 and points[0]==points[-1]
        masks.append(Mask(f"{title}/{number}",points,closed))
        number+=1;points=[]
    for i,raw in enumerate(text.splitlines(),1):
        line=raw.strip()
        if not line or line.startswith(("#","*","//",";")):continue
        header=re.fullmatch(r'mask\s+"([^"]+)"\s+(direct|normalized)',line,re.I)
        if header:
            stroke();title,kind=header[1],header[2].lower();number=1
        elif line.strip("<>").casefold()=="newpath":
            stroke()
        else:
            if kind is None:raise ValueError(f"第 {i} 行需要 mask 定义。")
            fields=next(csv.reader([line],skipinitialspace=True))
            if len(fields)!=3:raise ValueError(f"第 {i} 行应为节点名、X、Y。")
            x,y=(scalar(v.strip(),{}) for v in fields[1:])
            x,y=(x/period_seconds,y) if kind=="direct" else (x,ymin+y*(ymax-ymin))
            if not 0<=x<=1 or not math.isfinite(y):
                raise ValueError(f"第 {i} 行超出一个 UI 的横向范围，或幅值无效。")
            if not points or points[-1]!=(x,y):points.append((x,y))
    stroke()
    if not masks:raise ValueError("请至少定义一条模板路径。")
    return masks


def _cross(x,y,u,v):
    return x*v-y*u


def _segment_t(a,b,c,d):
    """Earliest inclusive intersection on segment a-b, including collinear overlap."""
    x,y=b[0]-a[0],b[1]-a[1]
    u,v=d[0]-c[0],d[1]-c[1]
    sx,sy=c[0]-a[0],c[1]-a[1]
    den=_cross(x,y,u,v)
    eps=3e-15
    if abs(den)>eps*max(abs(x*v),abs(y*u),1e-300):
        t=_cross(sx,sy,u,v)/den
        h=_cross(sx,sy,x,y)/den
        return min(1.,max(0.,t)) if -eps<=t<=1+eps and -eps<=h<=1+eps else None
    if abs(_cross(sx,sy,x,y))>eps*max(abs(sx*y),abs(sy*x),1e-300):
        return None
    if x==y==0:
        if abs(_cross(a[0]-c[0],a[1]-c[1],u,v))>eps*max(abs((a[0]-c[0])*v),abs((a[1]-c[1])*u),1e-300):
            return None
        return 0. if min(c[0],d[0])<=a[0]<=max(c[0],d[0]) and min(c[1],d[1])<=a[1]<=max(c[1],d[1]) else None
    if abs(x)>=abs(y):
        lo,hi=sorted((sx/x,(d[0]-a[0])/x))
    else:
        lo,hi=sorted((sy/y,(d[1]-a[1])/y))
    return max(0.,lo) if max(0.,lo)<=min(1.,hi)+eps else None


def _inside(point,poly):
    x,y=point;inside=False
    for (x0,y0),(x1,y1) in zip(poly,poly[1:]):
        if (y0>y)!=(y1>y) and x < x0+(y-y0)*(x1-x0)/(y1-y0):
            inside=not inside
    return inside


def first_hit(path,mask):
    vertices=mask.points
    minx,maxx=min(p[0] for p in vertices),max(p[0] for p in vertices)
    miny,maxy=min(p[1] for p in vertices),max(p[1] for p in vertices)
    for i,a in enumerate(path):
        if math.isfinite(a[1]) and (i==0 or not math.isfinite(path[i-1][1])) and (
                i==len(path)-1 or not math.isfinite(path[i+1][1])):
            if ((mask.closed and _inside(a,vertices)) or
                    any(_segment_t(a,a,c,d) is not None for c,d in zip(vertices,vertices[1:]))):
                return a
    for a,b in zip(path,path[1:]):
        if not math.isfinite(a[1]) or not math.isfinite(b[1]):continue
        if max(a[0],b[0])<minx or min(a[0],b[0])>maxx or max(a[1],b[1])<miny or min(a[1],b[1])>maxy:continue
        if mask.closed and _inside(a,vertices):
            return a
        t=min((v for c,d in zip(vertices,vertices[1:]) if (v:=_segment_t(a,b,c,d)) is not None),default=None)
        if t is not None:
            return (a[0]+t*(b[0]-a[0]),a[1]+t*(b[1]-a[1]))
    return None


def cycle_origins(bounds,period,offset,phase,clock=None,edge="双沿",clock_threshold=None):
    start,end=bounds
    if not all(map(math.isfinite,(start,end,period,offset,phase))) or period<=0 or start>=end or not 0<=phase<=1:
        raise ValueError("测试范围、UI、偏移或采样相位无效。")
    if period<=4*math.ulp(max(abs(start),abs(end),abs(offset))):
        raise ValueError("UI 小于时间轴数值精度。")
    if clock is None:
        lo=math.ceil((start-offset)/period-1e-12)
        hi=math.floor((end-offset)/period+1e-12)-1
        if hi-lo+1>250000:raise ValueError("单次最多分析 250000 个 UI，请缩小时间区间。")
        cycles=[(i,offset+i*period) for i in range(lo,hi+1)]
        unknown_clock=False
    else:
        left=start+phase*period-offset
        right=end-(1-phase)*period-offset
        if right<left:raise ValueError("测试区间短于一个完整 UI。")
        directions=(True,False) if edge=="双沿" else (edge=="上升沿",)
        edges=[]
        for rising in directions:
            runs,_=edge_runs(clock,(left,right),rising,clock_threshold)
            edges.extend(t for segment in runs for t in segment.edges)
        unknown_clock=not any(seg.start<=left and seg.end>=right for seg in runs)
        edges.sort()
        if len(edges)>250000:raise ValueError("选区内触发边沿过多，请缩小时间区间。")
        cycles=[(i,t+offset-phase*period) for i,t in enumerate(edges)]
    if not cycles:raise ValueError("所选范围没有完整 UI 或可用触发边沿。")
    return cycles,unknown_clock


def _path(signal,left,right):
    if not signal.time:
        return [(0,math.nan),(1,math.nan)]
    tol=4*max(math.ulp(left),math.ulp(right),math.ulp(right-left))
    if abs(left-signal.time[0])<=tol:left=signal.time[0]
    if abs(right-signal.time[-1])<=tol:right=signal.time[-1]
    begin=max(left,signal.time[0])
    end=min(right,signal.time[-1]) if signal.kind=="analog" else right
    if end<begin:return [(0,math.nan),(1,math.nan)]
    times,values=clipped(signal,(begin,end))
    points=[(0,math.nan)] if begin>left else []
    for i,(x,y) in enumerate(zip(times,values)):
        phase=min(1.,max(0.,(x-left)/(right-left)))
        if signal.kind=="digital" and i:
            points.append((phase,values[i-1]))
        points.append((phase,y))
    if end<right:points.append((1,math.nan))
    return points


def mask_test(signals,cycles,period,masks,phase,bounds,dq_threshold=None,unknown_clock=False):
    if len(cycles)*len(signals)>1000000:raise ValueError("单次最多检查 100 万个信号 UI。")
    hits=[];summaries=[];preview=[]
    stride=max(1,math.ceil(len(cycles)*len(signals)/180))
    for lane,signal in enumerate(signals):
        try:
            rising,level=edge_runs(signal,bounds,True,dq_threshold)
            falling,_=edge_runs(signal,bounds,False,level)
        except ValueError:
            if dq_threshold is not None:
                raise
            # Entirely unknown analog data has no threshold; classify its UIs.
            if signal.time and any(math.isfinite(v) for v in signal.values):
                raise
            rising,falling,level=[],[],None
        runs=[(up.start,up.end,sorted((*up.edges,*down.edges))) for up,down in zip(rising,falling)]
        starts=[r[0] for r in runs]
        failed=unknown=0;setup=hold=None
        for j,(cycle,origin) in enumerate(cycles):
            path=_path(signal,origin,origin+period)
            if (j*len(signals)+lane)%stride==0:preview.append((lane,path))
            indeterminate=any(not math.isfinite(y) for _,y in path)
            hit=False
            for mask in masks:
                point=first_hit(path,mask)
                if point is not None:
                    x,y=point
                    hits.append((signal.name,cycle,mask.name,origin,origin+x*period,x,y))
                    hit=True
            failed+=int(hit);unknown+=int(indeterminate and not hit)
            trigger=origin+phase*period
            i=bisect.bisect_right(starts,trigger)-1
            if i>=0 and trigger<=runs[i][1]:
                transitions=runs[i][2]
                before=bisect.bisect_right(transitions,trigger)-1
                after=bisect.bisect_left(transitions,trigger)
                if before>=0:
                    dt=trigger-transitions[before];setup=dt if setup is None else min(dt,setup)
                if after<len(transitions):
                    dt=transitions[after]-trigger;hold=dt if hold is None else min(dt,hold)
        verdict="FAIL" if failed else "INDETERMINATE" if unknown or unknown_clock else "PASS"
        summaries.append((signal.name,verdict,len(cycles),failed,unknown,level,setup,hold))
    return summaries,hits,preview


DEFAULT_MASK='''mask "center aperture" normalized
"ll", 0.35, 0.30
"lr", 0.65, 0.30
"ur", 0.65, 0.70
"ul", 0.35, 0.70
"ll", 0.35, 0.30
'''


def open_eye_mask(viewer):
    data=viewer.data
    win=tk.Toplevel(viewer.root);win.title("眼图模板与 DDR 采样窗口")
    win.geometry("980x740");win.minsize(770,580)
    frame=ttk.Frame(win,padding=7);frame.pack(fill="both",expand=True)
    book=ttk.Notebook(frame);book.pack(fill="both",expand=True)
    config=ttk.Frame(book,padding=7);plot=ttk.Frame(book,padding=4);report=ttk.Frame(book,padding=4)
    for page,title in ((config,"信号与模板"),(plot,"眼图与汇总"),(report,"违规明细")):book.add(page,text=title)
    group=ttk.Frame(config);group.pack(fill="x")
    sigs=[s for s in data.signals if s.kind in ("analog","digital")]
    labels=[s.name for s in sigs]
    ttk.Label(group,text="DQ / 数据（可多选）").grid(row=0,column=0,sticky="w")
    dq=tk.Listbox(group,selectmode="extended",exportselection=False,height=5,width=27)
    dq.grid(row=1,column=0,rowspan=4,sticky="nsew",padx=(0,8))
    selected={id(data.signals[i]) for i in viewer.browser.rows() or viewer.selected_indices()}
    for i,s in enumerate(sigs):
        dq.insert("end",s.name)
        if id(s) in selected:dq.selection_set(i)
    if not dq.curselection() and sigs:dq.selection_set(0)
    def dropdown(row,label,options):
        ttk.Label(group,text=label).grid(row=row,column=1,sticky="w")
        box=ttk.Combobox(group,values=options,width=24,state="readonly")
        box.current(0);box.grid(row=row,column=2,sticky="w");return box
    strobe=dropdown(1,"触发参考",["固定 UI",*labels])
    inverse=dropdown(2,"差分 DQS 负端",["无",*labels])
    edge=dropdown(3,"触发边沿",["双沿","上升沿","下降沿"])
    feedback=tk.StringVar(win)
    entries={}
    form=ttk.Frame(config);form.pack(fill="x",pady=4)
    defaults=(("起点",max(data.start,viewer.left)),("终点",min(data.end,viewer.right)),("UI 周期",(viewer.right-viewer.left)/10),
              ("起始偏移 / DQS 延迟",0),("采样相位 (UI)",.5),("DQ 判定阈值",""),("DQS 判定阈值",""),
              ("模板 Y 下限",0),("模板 Y 上限",1))
    for i,(label,val) in enumerate(defaults):
        r,c=divmod(i,3)
        ttk.Label(form,text=label).grid(row=r,column=2*c,sticky="w",padx=2,pady=2)
        var=tk.StringVar(win,f"{val:.12g}" if isinstance(val,(int,float)) else val)
        ttk.Entry(form,textvariable=var,width=11).grid(row=r,column=2*c+1,sticky="w",padx=(2,9))
        entries[label]=var
    ttk.Label(config,text=f"时间单位 {data.unit}。归一化模板使用指定 Y 范围和一个 UI；direct 的 X 单位为秒。"
              "首尾重合的路径测试整个内部区域，开放路径测试边界相交。触碰也算违规。",wraplength=895).pack(fill="x",pady=3)
    editor=tk.Text(config,height=7,wrap="none")
    editor.insert("1.0",DEFAULT_MASK);editor.pack(fill="both",expand=True)
    controls=ttk.Frame(config);controls.pack(fill="x",pady=4)
    state={}
    def settings():
        return dict(format="waveform-studio-eye",version=1,unit=data.unit,
                    data=[labels[i] for i in dq.curselection()],clock=strobe.get() if strobe.current()>0 else None,
                    negative=inverse.get() if inverse.current()>0 else None,edge=edge.get(),
                    fields={k:v.get() for k,v in entries.items()},mask=editor.get("1.0","end-1c"))
    def save():
        p=filedialog.asksaveasfilename(parent=win,defaultextension=".json",filetypes=[("眼图设置","*.json")])
        if p:
            try:
                with write_text_atomically(p) as out:json.dump(settings(),out,ensure_ascii=False,indent=2)
            except (ValueError,OSError) as exc:feedback.set(str(exc))
    def load():
        p=filedialog.askopenfilename(parent=win,filetypes=[("模板 / 设置",("*.json","*.mask","*.txt","*.msk")),("所有文件","*")])
        if not p:return
        try:
            raw=Path(p).read_text(encoding="utf-8-sig")
            if raw.lstrip().startswith("{"):
                s=json.loads(raw)
                if (not isinstance(s,dict) or s.get("format")!="waveform-studio-eye" or s.get("version")!=1 or
                    s.get("unit")!=data.unit or not isinstance(s.get("fields"),dict) or set(s["fields"])!=set(entries) or
                    not all(isinstance(v,str) for v in s["fields"].values()) or s.get("edge") not in edge["values"] or
                    not isinstance(s.get("mask"),str) or not isinstance(s.get("data"),list)):
                    raise ValueError("不支持的设置或原始横轴单位不匹配。")
                names=[*s["data"],*(n for n in (s["clock"],s["negative"]) if n is not None)]
                if any(labels.count(name)!=1 for name in names):raise ValueError("设置中有缺失或重名的信号。")
                for k,v in s["fields"].items():entries[k].set(v)
                strobe.current(0 if s["clock"] is None else labels.index(s["clock"])+1)
                inverse.current(0 if s["negative"] is None else labels.index(s["negative"])+1)
                edge.set(s["edge"]);dq.selection_clear(0,"end")
                for n in s["data"]:dq.selection_set(labels.index(n))
                raw=s["mask"]
            editor.delete("1.0","end");editor.insert("1.0",raw)
            feedback.set("已载入模板，点击「测试」更新结果。")
        except (OSError,ValueError,TypeError,KeyError) as exc:feedback.set(str(exc))
    def tree(page,columns):
        box=ttk.Frame(page);box.pack(fill="both",expand=True)
        table=ttk.Treeview(box,columns=[str(i) for i in range(len(columns))],show="headings",height=4)
        for i,(label,width) in enumerate(columns):
            table.heading(str(i),text=label);table.column(str(i),width=width,minwidth=40)
        scroll=ttk.Scrollbar(box,command=table.yview);scroll.pack(side="right",fill="y")
        table.configure(yscrollcommand=scroll.set);table.pack(fill="both",expand=True)
        return table
    canvas=tk.Canvas(plot,bg="#14202d",height=320,highlightthickness=0);canvas.pack(fill="both",expand=True)
    table=tree(plot,[
        ("DQ",110),("结果",80),("UI 数",60),("违规 UI",65),("未知 UI",65),("阈值",68),("最小 setup",88),("最小 hold",88)])
    hits_view=tree(report,[("DQ",110),("UI 序号",75),("模板",125),("UI 起点",100),("首次命中时刻",110),("相位",75),("幅值",75)])
    def draw(event=None):
        canvas.delete("all")
        if not state:return
        masks,preview,hits=state["masks"],state["preview"],state["hits"]
        ys=[v for m in masks for x,v in m.points]
        for _,path in preview:ys.extend(y for x,y in path if math.isfinite(y))
        lo,hi=min(ys),max(ys)
        if lo==hi:lo-=.5;hi+=.5
        w,h=max(260,canvas.winfo_width()),max(150,canvas.winfo_height())
        def xy(x,y):return 55+(w-80)*x,h-32-(h-52)*(y-lo)/(hi-lo)
        for i in range(5):
            phase=i/4;x,y=xy(phase,lo)
            canvas.create_line(x,12,x,y,fill="#344455")
            canvas.create_text(x,y+14,text=f"{phase:g} UI",fill="#c3d0db")
        colors=("#71dabc","#ddb77e","#a7b9f8","#e198b5")
        for lane,path in preview:
            pts=[]
            for x,y in path:
                if not math.isfinite(y):
                    if len(pts)>=4:canvas.create_line(*pts,fill=colors[lane%4])
                    pts=[]
                else:pts.extend(xy(x,y))
            if len(pts)>=4:canvas.create_line(*pts,fill=colors[lane%4])
        for m in masks:
            coords=[v for x,y in m.points for v in xy(x,y)]
            canvas.create_line(*coords,fill="#ff7181",width=3)
        for name,i,mask,origin,t,x,y in hits[:150]:
            px,py=xy(x,y);canvas.create_oval(px-2,py-2,px+2,py+2,fill="#ff384f",outline="")
        for y in (lo,hi):
            canvas.create_text(51,xy(0,y)[1],text=f"{y:.4g}",anchor="e",fill="white")
    canvas.bind("<Configure>",draw)
    def run(switch=True):
        table.delete(*table.get_children());hits_view.delete(*hits_view.get_children());state.clear()
        try:
            if data.unit not in TIME_SCALE:raise ValueError("模板测试需要物理时间轴。")
            def value(key):
                raw=entries[key].get().strip()
                return scalar(raw,{}) if raw else None
            lo,hi=value("起点"),value("终点")
            if lo is None or hi is None or lo<data.start or hi>data.end:raise ValueError("起止范围超出数据集。")
            period,offset,phase=(value(k) for k in ("UI 周期","起始偏移 / DQS 延迟","采样相位 (UI)"))
            if None in (period,offset,phase,value("模板 Y 下限"),value("模板 Y 上限")):raise ValueError("请填写必要的 UI、偏移、采样相位和幅值上下限。")
            masks=parse_masks(editor.get("1.0","end-1c"),period*TIME_SCALE[data.unit],value("模板 Y 下限"),value("模板 Y 上限"))
            signals=[sigs[i] for i in dq.curselection()]
            if not signals:raise ValueError("请选择 DQ 信号。")
            clk=sigs[strobe.current()-1] if strobe.current()>0 else None
            clk_threshold=value("DQS 判定阈值")
            if inverse.current()>0:
                if clk is None:raise ValueError("差分参考需同时指定 DQS 正端。")
                clk=calculate(clk,sigs[inverse.current()-1],(lo,hi),"表达式","A-B","DQS 差分",data.unit)
                if clk_threshold is None:clk_threshold=0.
            cycles,incomplete=cycle_origins((lo,hi),period,offset,phase,clk,edge.get(),clk_threshold)
            sums,hits,preview=mask_test(signals,cycles,period,masks,phase,(lo,hi),value("DQ 判定阈值"),incomplete)
            state.update(masks=masks,preview=preview,hits=hits,sums=sums,config=settings(),clock_unknown=incomplete)
            fmt=lambda v:"—" if v is None else f"{v:.8g}" if isinstance(v,float) else v
            for row in sums:table.insert("","end",values=list(map(fmt,row)))
            for row in hits[:2000]:hits_view.insert("","end",values=list(map(fmt,row)))
            verdict="FAIL" if any(r[1]=="FAIL" for r in sums) else "INDETERMINATE" if any(r[1]!="PASS" for r in sums) else "PASS"
            feedback.set(f"{verdict} · 完整检查 {len(cycles)} 个 UI × {len(signals)} 条 DQ · "
                         f"{len(hits)} 次路径命中 · 图中抽取 {len(preview)} 条轨迹，明细显示前 2000 条"+
                         (" · 触发时钟有未知区间" if incomplete else ""))
            if switch:book.select(plot)
            draw()
        except (ValueError,ArithmeticError) as exc:feedback.set(str(exc));draw()
    def export():
        run(False)
        if not state:return
        p=filedialog.asksaveasfilename(parent=win,defaultextension=".csv",filetypes=[("CSV","*.csv")])
        if p:
            try:
                with write_text_atomically(p,encoding="utf-8-sig") as out:
                    wr=csv.writer(out);wr.writerow(["设置",json.dumps(state["config"],ensure_ascii=False)])
                    wr.writerow(["触发时钟含未知区间",state["clock_unknown"]])
                    wr.writerow(["DQ","结果","UI 数","违规 UI","未知 UI","判定阈值","最小 setup","最小 hold"])
                    wr.writerows(state["sums"])
                    wr.writerow(["DQ","UI 序号","模板路径","UI 起点","首次命中时刻","相位 (UI)","幅值"])
                    wr.writerows(state["hits"])
            except OSError as exc:feedback.set(str(exc))
    for label,fn in (("读取模板 / 设置…",load),("保存设置…",save)):
        ttk.Button(controls,text=label,command=fn).pack(side="left",padx=3)
    actions=ttk.Frame(frame);actions.pack(fill="x",pady=4)
    ttk.Button(actions,text="测试全部 UI",command=run).pack(side="left",padx=3)
    ttk.Button(actions,text="导出检查 CSV…",command=export).pack(side="left",padx=3)
    ttk.Label(frame,textvariable=feedback,wraplength=920).pack(fill="x")
    return win
