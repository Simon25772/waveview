"""Versioned, reusable named measurements and cross-run replay."""

import bisect
import csv
import json
import math
import statistics
import tkinter as tk
from tkinter import filedialog, ttk

from analysis_tools import TIME_SCALE, clipped, measure
from timing_tools import edge_runs
from workspace_io import write_text_atomically

FREQ_SCALE = {"Hz": 1., "kHz": 1e3, "MHz": 1e6, "GHz": 1e9}
BASIC = ("最小值", "最大值", "峰峰值", "加权平均值", "有效值 RMS", "积分", "平均周期", "频率", "占空比（区间内）",
         "平均上升时间 10–90%", "平均下降时间 90–10%", "首次上升穿越位置", "首次下降穿越位置", "上升穿越次数", "下降穿越次数")
PULSES = ("最短高脉宽", "平均高脉宽", "最短低脉宽", "平均低脉宽", "高毛刺数", "低毛刺数")
STEP = ("稳定时间", "终值过冲", "初值反冲")
BAND = ("低侧 −3 dB 频率", "高侧 −3 dB 频率", "双边 −3 dB 带宽")
GROUP = "指定频率群延迟"
METRICS = (*BASIC, *PULSES, *STEP, *BAND, GROUP)


def ratio(unit, destination):
    if unit == destination:
        return 1.
    for family in (TIME_SCALE, FREQ_SCALE):
        if unit in family and destination in family:
            return family[unit] / family[destination]
    raise ValueError(f"横轴单位不兼容（{unit} 与 {destination}）。")


def finite_field(value):
    return type(value) in (float, int) and math.isfinite(value)


def validate(spec):
    fields = {"name","metric","signal","kind","unit","range","threshold","parameter","amplitude"}
    if not isinstance(spec,dict) or set(spec) != fields:
        raise ValueError("测量定义的字段不完整或不受支持。")
    if (not all(isinstance(spec[k],str) and spec[k].strip() for k in ("name","signal","unit"))
            or spec["metric"] not in METRICS or spec["kind"] not in ("analog","digital")
            or spec["amplitude"] not in ("线性幅值","dB")):
        raise ValueError("名称、指标或信号类型无效。")
    if any(v is not None and not finite_field(v) for v in (spec["threshold"],spec["parameter"])):
        raise ValueError("阈值和参数需要有限数值。")
    bounds = spec["range"]
    if bounds is not None and (not isinstance(bounds,list) or len(bounds)!=2
                                or not all(map(finite_field,bounds)) or bounds[0] > bounds[1]):
        raise ValueError("保存的区间无效。")
    metric, param = spec["metric"], spec["parameter"]
    if metric in ("高毛刺数","低毛刺数","稳定时间") and (param is None or param <= 0):
        raise ValueError("请输入正的脉宽上限或稳定误差百分比。")
    if metric == GROUP and (param is None or param < 0):
        raise ValueError("请输入要测量群延迟的非负频率。")


def write_recipes(path, recipes):
    for spec in recipes:
        validate(spec)
    with write_text_atomically(path) as stream:
        json.dump({"format":"waveform-studio-measurements","version":1,"measurements":recipes},
                  stream,ensure_ascii=False,indent=2,allow_nan=False)


def read_recipes(path):
    with open(path,encoding="utf-8-sig") as stream:
        doc = json.load(stream)
    if (not isinstance(doc,dict) or doc.get("format")!="waveform-studio-measurements"
            or type(doc.get("version")) is not int or doc["version"]!=1
            or not isinstance(doc.get("measurements"),list)):
        raise ValueError("不支持此测量定义文件。")
    specs = doc["measurements"]
    for spec in specs:
        validate(spec)
    if len({spec["name"] for spec in specs}) != len(specs):
        raise ValueError("定义名称必须唯一。")
    return specs


def complete_widths(sig, bounds, level, high):
    start, threshold = edge_runs(sig,bounds,high,level)
    if not start:
        raise ValueError("脉冲区间没有已知信号值。")
    stop, _ = edge_runs(sig,bounds,not high,threshold)
    widths = []
    for begin,end in zip(start,stop):
        for i,x in enumerate(begin.edges):
            j = bisect.bisect_right(end.edges,x)
            if j<len(end.edges) and (i+1==len(begin.edges) or end.edges[j] < begin.edges[i+1]):
                widths.append(end.edges[j]-x)
    return widths


def step_response(sig,bounds,tolerance):
    times, values = clipped(sig,bounds)
    if sig.kind != "analog" or len(times)<2 or not all(map(math.isfinite,values)):
        raise ValueError("阶跃测量需要连续有效的模拟信号。")
    step = values[-1]-values[0]
    if not step:
        raise ValueError("所选区间的首、末电平相同。")
    normalized = [(v-values[0])/step for v in values]
    overshoot = max(0.,max(normalized)-1)*100
    undershoot = max(0.,-min(normalized))*100
    low, high = 1-tolerance/100, 1+tolerance/100
    last = next((i for i in range(len(times)-1,-1,-1) if not low <= normalized[i] <= high), None)
    if last is None:
        settle = 0.
    else:
        a,b = normalized[last:last+2]
        edge = low if a<low else high
        settle = times[last]-times[0] + (times[last+1]-times[last])*((edge-a)/(b-a))
    return {"稳定时间":settle,"终值过冲":overshoot,"初值反冲":undershoot}


def band_response(sig,bounds,amplitude):
    times, values = clipped(sig,bounds)
    if (sig.kind!="analog" or len(times)<2 or not all(map(math.isfinite,values)) or
            any(a>=b for a,b in zip(times,times[1:]))):
        raise ValueError("带宽测量需要横轴严格递增且连续有效的幅频曲线。")
    peak = max(values)
    if amplitude=="线性幅值" and (peak<=0 or min(values)<0):
        raise ValueError("线性幅值须非负且峰值须大于零。")
    level = peak-3 if amplitude=="dB" else peak * 10**(-3/20)
    i=values.index(peak)
    def flank(indices):
        for j,k in indices:
            if values[j] >= level > values[k]:
                return times[j]+(times[k]-times[j])*((level-values[j])/(values[k]-values[j]))
            if values[j] > level == values[k]:
                return times[k]
        return None
    lower = flank((j,j-1) for j in range(i,0,-1))
    upper = flank((j,j+1) for j in range(i,len(times)-1))
    return {BAND[0]:lower,BAND[1]:upper,BAND[2]:None if upper is None or lower is None else upper-lower}


def group_delay(sig,bounds,frequency,unit):
    if sig.kind!="analog" or not bounds[0]<=frequency<=bounds[1]:
        raise ValueError("群延迟需要区间内的查询频率和以度为单位的相位曲线。")
    # On exact interior sample locations report the centered secant, otherwise
    # the local segment slope. Use principal adjacent phase increments.
    x = sig.time
    if len(x)<2 or frequency < x[0] or frequency>x[-1]:
        raise ValueError("查询频率超出可用相位数据。")
    index = bisect.bisect_left(x,frequency)
    i = max(0,index-1)
    j = min(len(x)-1,index+1) if x[index]==frequency else index
    if i==j:
        raise ValueError("至少需要两个频率点。")
    delta = 0.
    for k in range(i,j):
        a,b=sig.values[k:k+2]
        if not math.isfinite(a) or not math.isfinite(b) or x[k+1] <= x[k]:
            raise ValueError("群延迟附近的频率或相位数据有误。")
        angle=math.remainder(b-a,360)
        if math.isclose(abs(angle),180,abs_tol=1e-10):
            raise ValueError("相邻相位差为 180°，无法确定展开方向。")
        delta += angle
    return -delta / (360*(x[j]-x[i])*FREQ_SCALE[unit])


def evaluate(spec,data,sig):
    native, saved = data.unit,spec["unit"]
    factor=ratio(saved,native)
    bounds = (data.start,data.end)
    if spec["range"] is not None:
        bounds=tuple(v*factor for v in spec["range"])
        support=(max(data.start,sig.time[0]),min(data.end,sig.time[-1]) if sig.kind=="analog" else data.end)
        for bound,edge,invalid in ((bounds[0],support[0],bounds[0]<support[0]),
                                  (bounds[1],support[1],bounds[1]>support[1])):
            if invalid and not math.isclose(bound,edge,rel_tol=1e-12):
                raise ValueError("信号未覆盖保存的完整区间。")
        bounds=(max(bounds[0],support[0]),min(bounds[1],support[1]))
    metric,param,threshold=spec["metric"],spec["parameter"],spec["threshold"]
    if metric in BASIC:
        result={key:(v,u) for key,v,u in measure(sig,bounds,native,threshold)}
        if metric not in result:
            raise ValueError("此横轴类型不支持所选指标。")
        value,unit=result[metric]
        if value is not None and unit in (native,f"幅值·{native}"):
            value=value/factor
            unit=saved if unit==native else f"幅值·{saved}"
    elif metric in PULSES:
        if native not in TIME_SCALE and native!="ticks":
            raise ValueError("脉宽测量需要时域信号。")
        widths=complete_widths(sig,bounds,threshold,"高" in metric)
        if "毛刺" in metric:
            return sum(w<param*factor for w in widths),"个"
        value=(min(widths) if "最短" in metric else statistics.fmean(widths))/factor if widths else None
        unit=saved
    elif metric in STEP:
        if native not in TIME_SCALE and native!="ticks":
            raise ValueError("阶跃响应需要时域信号。")
        value=step_response(sig,bounds,param if metric=="稳定时间" else 2)[metric]
        unit=saved if metric=="稳定时间" else "%"
        if metric=="稳定时间":
            value/=factor
    else:
        if native not in FREQ_SCALE:
            raise ValueError("此指标需要频率横轴。")
        if metric==GROUP:
            return group_delay(sig,bounds,param*factor,native),"s"
        value=band_response(sig,bounds,spec["amplitude"])[metric]
        value=value/factor if value is not None else None
        unit=saved
    if value is None:
        raise ValueError("区间内缺少所需边沿、交点或有效样本。")
    return value,unit


def replay(recipes,runs):
    rows=[]
    for index,(label,data,_) in enumerate(runs,1):
        by_name={}
        for s in data.signals:
            by_name.setdefault(s.name,[]).append(s)
        for spec in recipes:
            value,unit=None,""
            try:
                matches=by_name.get(spec["signal"],[])
                if not matches:
                    raise ValueError("缺失信号")
                if len(matches)>1:
                    raise ValueError("同名信号不唯一")
                if matches[0].kind!=spec["kind"]:
                    raise ValueError("信号类型变化")
                if not matches[0].time:
                    raise ValueError("信号没有样本")
                value,unit=evaluate(spec,data,matches[0])
                status="完成"
            except (ValueError,ArithmeticError) as exc:
                status=str(exc)
            rows.append((f"{index} · {label}",spec["name"],spec["signal"],spec["metric"],value,unit,status))
    return rows


def add_replay_tab(book,viewer,data,context,scope):
    page=ttk.Frame(book,padding=7)
    book.add(page,text="测量重放")
    if not hasattr(viewer,"measurement_recipes"):
        viewer.measurement_recipes=[]
    recipes=viewer.measurement_recipes
    form=ttk.Frame(page)
    form.pack(fill="x")
    status=tk.StringVar(page)
    guidance=tk.StringVar(page)
    parameter_title=tk.StringVar(page)
    name=tk.StringVar(page)
    ttk.Label(form,text="定义名称").grid(row=0,column=0,sticky="w")
    ttk.Entry(form,textvariable=name,width=19).grid(row=0,column=1,sticky="ew",padx=(3,6))
    metric=ttk.Combobox(form,values=METRICS,state="readonly",width=18)
    metric.current(0)
    metric.grid(row=0,column=2,columnspan=2,sticky="ew")
    ttk.Label(form,text="判定阈值").grid(row=1,column=0,sticky="w")
    level=ttk.Entry(form,width=10)
    level.grid(row=1,column=1,sticky="w",padx=3)
    ttk.Label(form,textvariable=parameter_title).grid(row=1,column=2,sticky="e")
    param=ttk.Entry(form,width=10)
    param.grid(row=1,column=3,padx=3)
    amplitude=ttk.Combobox(form,values=("线性幅值","dB"),width=10,state="readonly")
    amplitude.current(0)
    amplitude.grid(row=0,column=4,padx=3)
    ttk.Label(page,textvariable=guidance,wraplength=575).pack(fill="x",pady=4)
    manage=ttk.Frame(page)
    manage.pack(fill="x")
    picker=ttk.Combobox(page,state="readonly")
    picker.pack(fill="x",pady=3)
    actions=ttk.Frame(page)
    actions.pack(fill="x")
    ttk.Label(page,textvariable=status,wraplength=585).pack(fill="x",pady=4)
    holder=ttk.Frame(page)
    holder.pack(fill="both",expand=True)
    table=ttk.Treeview(holder,columns=("run","definition","value","unit","status"),
                       show="headings",height=5)
    for col,title,width in (("run","数据集",145),("definition","定义",110),("value","数值",85),
                            ("unit","单位",49),("status","状态",160)):
        table.heading(col,text=title)
        table.column(col,width=width,minwidth=30,anchor="w")
    scroll=ttk.Scrollbar(holder,command=table.yview)
    scroll.pack(side="right",fill="y")
    table.configure(yscrollcommand=scroll.set)
    table.pack(side="left",fill="both",expand=True)

    def metric_changed(event=None):
        label=metric.get()
        use_threshold=label in PULSES or label in (
            "平均周期","频率","占空比（区间内）","首次上升穿越位置","首次下降穿越位置","上升穿越次数","下降穿越次数")
        level.configure(state="normal" if use_threshold else "disabled")
        param.configure(state="normal")
        param.delete(0,"end")
        amplitude.configure(state="readonly" if label in BAND else "disabled")
        text="每次按信号 A 的完整名称匹配所有已打开数据集。全范围随数据更新，可见或 A/B 区间保存为固定坐标。"
        title="参数"
        if "毛刺" in label:
            title=f"脉宽上限 ({data.unit})"
            text="只统计起、止边沿完整且宽度严格小于上限的脉冲。留空的阈值按当前运行取中点。"
        elif label in PULSES:
            text="只统计同一段有效数据中起、止边沿完整的脉冲。"
            param.configure(state="disabled")
        elif label in STEP:
            text="区间首值和末值分别作为初始、目标电平。过冲按阶跃方向计算，初值反冲统计跨过初值的反向偏移。"
            if label=="稳定时间":
                title="误差带 ±%"
                param.insert(0,"2")
                text+=" 稳定时间从区间起点计至最后一次进入目标带。"
            else:
                param.configure(state="disabled")
        elif label in BAND:
            text="请选择线性幅值或 dB。以选区最高峰为参考，沿峰两侧按曲线插值寻找最近的 −3 dB 交点。"
            param.configure(state="disabled")
        elif label==GROUP:
            title=f"查询频率 ({data.unit})"
            text="A 须为角度相位。按相邻采样点的主值相位差展开，采样须足够密以保持真实相邻变化小于 180°。结果单位为秒。"
        else:
            param.configure(state="disabled")
        parameter_title.set(title)
        guidance.set(text)
    metric.bind("<<ComboboxSelected>>",metric_changed)

    def sync(selected=None):
        picker.configure(values=[f"{s['name']} · {s['signal']} · {s['metric']}" for s in recipes])
        if recipes:
            picker.current(len(recipes)-1 if selected is None else selected)
        else:
            picker.set("")
        table.delete(*table.get_children())

    def optional(entry):
        raw=entry.get().strip()
        if not raw or entry.instate(("disabled",)):
            return None
        return float(raw)

    def add():
        try:
            (signal,_),bounds=context()
            key=name.get().strip() or f"{signal.name} · {metric.get()}"
            recipe=dict(name=key,metric=metric.get(),signal=signal.name,kind=signal.kind,
                        unit=data.unit,range=None if scope.get()=="全部数据" else list(bounds),
                        threshold=optional(level),parameter=optional(param),amplitude=amplitude.get())
            validate(recipe)
            if any(s["name"]==key for s in recipes):
                raise ValueError("名称已存在。请使用新名称，或先移除原定义。")
            # Guard against saving an intrinsically incompatible metric on this axis.
            if metric.get() in (*BAND,GROUP) and data.unit not in FREQ_SCALE:
                raise ValueError("该指标需要频率横轴。")
            recipes.append(recipe)
            sync()
            status.set(f"已添加 {key}。")
        except (ValueError,ArithmeticError) as exc:
            status.set(str(exc))

    def remove():
        i=picker.current()
        if i>=0:
            del recipes[i]
            sync()
            status.set("已移除所选定义。")

    def run():
        table.delete(*table.get_children())
        rows=replay(recipes,viewer.runs)
        for run,key,signal,label,value,unit,note in rows:
            table.insert("","end",values=(run,key,"—" if value is None else f"{value:.9g}",unit,note))
        status.set(f"{len(viewer.runs)} 个数据集 · {len(recipes)} 个定义 · "
                   f"{sum(r[-1]=='完成' for r in rows)} 项完成")
        return rows

    def save():
        if not recipes:
            status.set("请先添加至少一个测量定义。")
            return
        path=filedialog.asksaveasfilename(parent=page,defaultextension=".json",filetypes=[("JSON","*.json")])
        if path:
            try:
                write_recipes(path,recipes)
                status.set(f"已保存 {len(recipes)} 个定义。")
            except (ValueError,OSError) as exc:
                status.set(str(exc))

    def load():
        path=filedialog.askopenfilename(parent=page,filetypes=[("JSON","*.json")])
        if path:
            try:
                items=read_recipes(path)
                by_name={s["name"]:s for s in recipes}
                for s in items:
                    if s["name"] in by_name and s!=by_name[s["name"]]:
                        raise ValueError(f"同名设置冲突：{s['name']}。请先移除当前同名定义。")
                recipes.extend(s for s in items if s["name"] not in by_name)
                sync()
                run()
            except (ValueError,OSError) as exc:
                status.set(str(exc))

    def export():
        rows=run()
        if not rows:
            return
        path=filedialog.asksaveasfilename(parent=page,defaultextension=".csv",filetypes=[("CSV","*.csv")])
        if path:
            try:
                with write_text_atomically(path,encoding="utf-8-sig") as stream:
                    writer=csv.writer(stream)
                    writer.writerow(["数据集","定义","信号","指标","值","单位","状态"])
                    writer.writerows(rows)
            except OSError as exc:
                status.set(str(exc))
    for frame,text,cmd in ((manage,"添加当前定义",add),(manage,"移除所选定义",remove),
                           (manage,"读取定义…",load),(manage,"保存定义…",save),
                           (actions,"对所有数据集重放",run),(actions,"导出对比 CSV…",export)):
        ttk.Button(frame,text=text,command=cmd).pack(side="left",padx=(0,4))
    # Replay targets the live run list; reload can replace the active Dataset.
    binding = viewer.root.bind("<<WaveformDataReloaded>>", lambda event: run(), add="+")
    def cleanup(event):
        if event.widget is page:
            viewer.root.unbind("<<WaveformDataReloaded>>", binding)
    page.bind("<Destroy>", cleanup, add="+")
    sync(0)
    metric_changed()
