"""Sampled mixed-signal conversions, bus manipulation, and waveform processing."""
import bisect
import heapq
import math
from itertools import groupby
import tkinter as tk
from tkinter import filedialog, ttk

from analysis_tools import sample
from mat_exchange import read_mat, write_mat, write_m


def logic_width(signal):
    if signal.kind not in ("digital","bus"):
        raise ValueError("请选择数字信号或总线。")
    return max((len(v) for v in signal.values),default=1)


def normalized(bits,width):
    return bits.rjust(width,bits[0] if bits[0] in "xz" else "0")


def logic_at(signal,x,width):
    i=bisect.bisect_right(signal.time,x)-1
    return "x"*width if i<0 else normalized(signal.values[i],width)


def sample_grid(bounds,step):
    left,right=bounds
    if not math.isfinite(step) or step<=0 or right<left or not all(map(math.isfinite,bounds)):
        raise ValueError("采样间隔必须为正的有限数值，且区间有效。")
    intervals=(right-left)/step
    if not math.isfinite(intervals) or intervals>=2000000:
        raise ValueError("每次转换最多支持 200 万个采样点，请增大间隔。")
    count=math.floor(intervals)+1
    # Include a mathematically aligned endpoint despite division roundoff.
    if math.isclose(intervals,count,rel_tol=0,abs_tol=4*math.ulp(intervals)):
        count+=1
    grid=[min(right,left+i*step) for i in range(count)]
    if any(b<=a for a,b in zip(grid,grid[1:])):
        raise ValueError("采样间隔低于横轴数值精度。")
    return grid


def adc(signal,bounds,bits,low,high,step):
    from waveview import Signal
    if signal.kind!="analog" or not signal.time:
        raise ValueError("A/D 需要有样本的模拟信号。")
    if type(bits) is not int or not 1<=bits<=32 or not (math.isfinite(low) and math.isfinite(high) and high>low):
        raise ValueError("A/D 位数须在 1 至 32 之间，且高电平须大于低电平。")
    times=sample_grid(bounds,step)
    codes=[]
    size=1<<bits
    for t in times:
        value=sample(signal,t)
        if not math.isfinite(value):
            word="x"*bits
        else:
            if value<=low:
                code=0
            elif value>=high:
                code=size-1
            else:
                scale=max(abs(low),abs(high),abs(value)) or 1.
                code=min(size-1,math.floor(size*((value/scale-low/scale)/(high/scale-low/scale))))
            word=format(code,f"0{bits}b")
        codes.append(word)
    return Signal(f"ADC{bits}({signal.name})",times,codes,"digital" if bits==1 else "bus")


def dac(signal,bounds,gain,offset,step=None):
    from waveview import Signal
    width=logic_width(signal)
    if not math.isfinite(gain) or not math.isfinite(offset):
        raise ValueError("D/A 增益和偏置须为有限数值。")
    left,right=bounds
    points=(sample_grid(bounds,step) if step is not None else
            [left,*sorted(set(x for x in signal.time if left<x<=right))])
    times,values=[],[]
    for t in points:
        code=logic_at(signal,t,width)
        value=math.nan if any(b in "xz" for b in code) else offset+gain*int(code,2)
        if times:
            times.append(t)
            values.append(values[-1])
        times.append(t)
        values.append(value)
    if times[-1]<right:
        times.append(right)
        values.append(values[-1])
    return Signal(f"DAC({signal.name})",times,values)


def combine(signals,bounds):
    from waveview import Signal
    if len(signals)<2:
        raise ValueError("请至少选择两个数字信号或总线。")
    widths=[logic_width(s) for s in signals]
    if sum(widths)>4096:
        raise ValueError("组合总线最多 4096 位。")
    left,right=bounds
    times,values=[],[]
    axis=heapq.merge([left],*(s.time for s in signals))
    for x,_ in groupby(axis):
        if x<left:
            continue
        if x>right:
            break
        bus="".join(logic_at(s,x,width) for s,width in zip(signals,widths))
        if not values or values[-1]!=bus:
            times.append(x)
            values.append(bus)
    return Signal("{"+", ".join(s.name for s in signals)+"}",times,values,"bus")


def extract(signal,msb,lsb):
    from waveview import Signal
    width=logic_width(signal)
    if not 0<=lsb<=msb<width:
        raise ValueError(f"索引必须满足 0 ≤ LSB ≤ MSB < {width}。")
    values=[normalized(v,width)[width-1-msb:width-lsb] for v in signal.values]
    return Signal(f"{signal.name}[{msb}:{lsb}]",signal.time,values,"digital" if msb==lsb else "bus")


def shift(signal,dt,dy):
    from waveview import Signal
    if not math.isfinite(dt) or not math.isfinite(dy) or (dy!=0 and signal.kind!="analog"):
        raise ValueError("请输入有限位移。数字信号只支持横轴平移。")
    times=[x+dt for x in signal.time]
    if not all(map(math.isfinite,times)):
        raise ValueError("平移超出横轴有限范围。")
    return Signal(f"Shift({signal.name})",times,[v+dy for v in signal.values] if dy else list(signal.values),signal.kind)


def smooth(signal,window):
    from waveview import Signal
    if signal.kind!="analog" or type(window) is not int or window<1 or window%2==0:
        raise ValueError("中心移动平均需要模拟信号和正奇数点窗宽。")
    values=[math.nan]*len(signal.values)
    half=window//2
    for finite,items in groupby(enumerate(signal.values),key=lambda row: math.isfinite(row[1])):
        if finite:
            run=list(items)
            scale=max(abs(y) for _,y in run) or 1.
            prefix=[0.]
            for _,y in run:
                prefix.append(prefix[-1]+y/scale)
            for i,(index,_) in enumerate(run):
                lo,hi=max(0,i-half),min(len(run),i+half+1)
                values[index]=(prefix[hi]-prefix[lo])/(hi-lo)*scale
    return Signal(f"Mean{window}({signal.name})",signal.time,values)


def reduce_signal(signal,tolerance):
    """Keep original knots whose chords satisfy every original vertical error bound."""
    from waveview import Signal
    if signal.kind!="analog" or not math.isfinite(tolerance) or tolerance<0:
        raise ValueError("误差限压缩需要模拟信号以及非负的有限绝对误差。")
    times,values=signal.time,signal.values
    keep=[]
    anchor=None
    low,high=-math.inf,math.inf
    for i,(x,y) in enumerate(zip(times,values)):
        # Independent finite increasing segments preserve discontinuities and gaps.
        if not math.isfinite(y) or anchor is None or x==times[i-1]:
            if anchor is not None and keep[-1]!=i-1:
                keep.append(i-1)
            keep.append(i)
            anchor=i if math.isfinite(y) else None
            low,high=-math.inf,math.inf
            continue
        delta=x-times[anchor]
        change=y-values[anchor]
        slope=change/delta
        if not math.isfinite(slope) or not low<=slope<=high:
            if keep[-1]!=i-1:
                keep.append(i-1)
            anchor=i-1
            delta=x-times[anchor]
            change=y-values[anchor]
            low,high=-math.inf,math.inf
        low=max(low,(change-tolerance)/delta)
        high=min(high,(change+tolerance)/delta)
    if times and keep[-1]!=len(times)-1:
        keep.append(len(times)-1)
    return Signal(f"Reduce({signal.name})",[times[i] for i in keep],[values[i] for i in keep])


def open_processing(viewer):
    from waveview import Dataset
    data=viewer.data
    win=tk.Toplevel(viewer.root)
    win.title("波形处理与 MATLAB")
    win.geometry("680x635")
    frame=ttk.Frame(win,padding=12)
    frame.pack(fill="both",expand=True)
    ttk.Label(frame,text="输入信号（可多选）").pack(anchor="w")
    listing=ttk.Frame(frame)
    listing.pack(fill="both",expand=True)
    box=tk.Listbox(listing,selectmode="extended",exportselection=False,height=8)
    box.pack(side="left",fill="both",expand=True)
    scroll=ttk.Scrollbar(listing,command=box.yview)
    scroll.pack(side="right",fill="y")
    box.configure(yscrollcommand=scroll.set)
    chosen=viewer.browser.rows() or viewer.selected_indices()
    for i,s in enumerate(data.signals):
        box.insert("end",f"{i+1}   {s.name}   ({s.kind})")
        if i in chosen:
            box.selection_set(i)
    interval=(data.end-data.start)/100
    dt=f"{interval:.9g}" if interval>0 else "1"
    methods={
        "采样 A/D":("按均匀时钟线性采样。量化步长为 (上限−下限)/2^位数，超量程时饱和，未知样本输出 x。",
                    (("位数","8"),("下限","0"),("上限","1"),(f"间隔 ({data.unit})",dt))),
        "D/A":("按无符号码计算 偏置 + 增益 × 码值，采用零阶保持。采样间隔留空时跟随原始事件。",
               (("每码增益","1"),("偏置","0"),(f"间隔 ({data.unit})",""))),
        "组合总线":("按从最高位到最低位拼接数字信号。可填写列表中的信号编号指定顺序，留空时按选中行顺序。",
                   (("编号，以逗号分隔",""),)),
        "提取位段":("最低位索引为 0，MSB 与 LSB 相等时提取单比特，保留 x 和 z。",
                   (("MSB","0"),("LSB","0"))),
        "平移":("保留采样次序，同时移动横轴和模拟幅值。",((f"横轴位移 ({data.unit})","0"),("幅值偏移","0"))),
        "平滑":("中心移动平均按采样点计数。边界缩短窗口，未知区间分段处理。",(("奇数窗宽","5"),)),
        "误差限压缩":("保留原始采样点，使线性重建在每个原始时间点的纵向误差不超过给定值。保留跳变和未知区间。",
                     (("最大绝对误差","0.001"),)),
        "导出 MAT v4":("每个选中信号写入独立数值矩阵。首列为横轴，数字列按 MSB 到 LSB 写入，x/z 分别编码为 2/3。",()),
        "导出 MATLAB .m":("生成可在 MATLAB 中运行的数值矩阵脚本，格式与 MAT v4 导出一致。",())}
    op=ttk.Combobox(frame,values=list(methods),state="readonly")
    op.current(0)
    op.pack(anchor="w",pady=6)
    guide=tk.StringVar(win)
    ttk.Label(frame,textvariable=guide,wraplength=595).pack(fill="x",pady=3)
    options=ttk.Frame(frame)
    options.pack(fill="x",pady=2)
    entries=[]
    crop=tk.BooleanVar(win,False)
    cursor=ttk.Checkbutton(frame,text="在 A/B 游标区间采样（否则使用数据集全范围）",variable=crop)
    cursor.pack(anchor="w")
    status=tk.StringVar(win)
    def changed(event=None):
        for widget in options.winfo_children():
            widget.destroy()
        entries.clear()
        hint,fields=methods[op.get()]
        guide.set(hint)
        for i,(label,default) in enumerate(fields):
            ttk.Label(options,text=label).grid(row=i,column=0,sticky="w")
            entry=ttk.Entry(options,width=20)
            entry.insert(0,default)
            entry.grid(row=i,column=1,sticky="w",padx=5)
            entries.append(entry)
        cursor.configure(state="normal" if op.get() in ("采样 A/D","D/A","组合总线") else "disabled")
        status.set("")
    def execute():
        try:
            if viewer.data is not data:
                raise ValueError("数据集已切换，请重新打开波形处理窗口。")
            method=op.get()
            args=[e.get().strip() for e in entries]
            indexes=list(box.curselection())
            if method=="组合总线" and args[0]:
                indexes=[int(word.strip())-1 for word in args[0].replace("，",",").split(",")]
                if any(i<0 or i>=len(data.signals) for i in indexes):
                    raise ValueError("信号编号超出范围。")
            inputs=[data.signals[i] for i in indexes]
            if not inputs:
                raise ValueError("请先选择输入信号。")
            bounds=(data.start,data.end)
            if crop.get() and method in ("采样 A/D","D/A","组合总线"):
                if any(x is None for x in viewer.cursors):
                    raise ValueError("请先设置两个游标。")
                a,b=sorted(viewer.cursors)
                bounds=(max(a,data.start),min(b,data.end))
                if bounds[1]<bounds[0]:
                    raise ValueError("游标区间与数据范围没有交集。")
            if method.startswith("导出"):
                is_mat=method=="导出 MAT v4"
                ext=".mat" if is_mat else ".m"
                path=filedialog.asksaveasfilename(parent=win,defaultextension=ext,
                                               filetypes=[("MATLAB","*"+ext)])
                if path:
                    (write_mat if is_mat else write_m)(path,data,inputs)
                    status.set(f"已导出 {len(inputs)} 条信号。")
                return
            if method=="采样 A/D":
                bits,low,high,step=int(args[0]),*map(float,args[1:])
                output=[adc(s,bounds,bits,low,high,step) for s in inputs]
            elif method=="D/A":
                gain,offset=map(float,args[:2])
                step=float(args[2]) if args[2] else None
                output=[dac(s,bounds,gain,offset,step) for s in inputs]
            elif method=="组合总线":
                output=[combine(inputs,bounds)]
            elif method=="提取位段":
                msb,lsb=map(int,args)
                output=[extract(s,msb,lsb) for s in inputs]
            elif method=="平移":
                dx,dy=map(float,args)
                output=[shift(s,dx,dy) for s in inputs]
                bounds=tuple(v+dx for v in bounds)
                if not all(map(math.isfinite,bounds)):
                    raise ValueError("平移超出横轴有限范围。")
            elif method=="平滑":
                output=[smooth(s,int(args[0])) for s in inputs]
            else:
                output=[reduce_signal(s,float(args[0])) for s in inputs]
            viewer.load(Dataset(output,*bounds,data.unit),method+" · "+inputs[0].name)
            win.destroy()
        except (ValueError,ArithmeticError,OSError) as exc:
            status.set(str(exc))
    ttk.Button(frame,text="执行",command=execute).pack(anchor="w",pady=6)
    ttk.Label(frame,textvariable=status,wraplength=600).pack(anchor="w")
    op.bind("<<ComboboxSelected>>",changed)
    changed()
    return win
