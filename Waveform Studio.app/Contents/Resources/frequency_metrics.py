"""Bode stability margins and loaded two-port S-parameter measurements."""
import cmath
import csv
import math
import tkinter as tk
from tkinter import filedialog, ttk
from analysis_tools import sample
from workspace_io import write_text_atomically

FREQ={"Hz":1.,"kHz":1e3,"MHz":1e6,"GHz":1e9}


def complex_pairs(data):
    im={s.name[:-5]:s for s in data.signals if s.name.endswith(" · Im")}
    return {s.name[:-5]:(s,im[s.name[:-5]]) for s in data.signals
            if s.name.endswith(" · Re") and s.name[:-5] in im}


def complex_signal(name,pair):
    """Reconstruct the source phasor from its two display components on demand."""
    from waveview import Signal
    real,imag=pair
    if real.time is imag.time or real.time==imag.time:
        return Signal(name,real.time,[complex(a,b) for a,b in zip(real.values,imag.values)],"complex")
    from formula_math import Wave,combine
    points=combine(complex,Wave(real.time,real.values),Wave(imag.time,imag.values))
    return Signal(name,points.time,points.values,"complex")


def crossing_fraction(first,second,level,rising=None):
    above=first<level<=second
    below=first>level>=second
    if (above and rising is not False) or (below and rising is not True):
        return (level-first)/(second-first)
    return None


def first_margin(values,name,base):
    """First loop crossing with linear magnitude and unwrapped phase interpolation."""
    previous=None
    for value in values:
        magnitude=abs(value)
        if not cmath.isfinite(value) or not magnitude:
            previous=None
            continue
        phase=math.degrees(cmath.phase(value))
        if previous is not None:
            old_magnitude,old_phase=previous
            phase=old_phase+math.remainder(phase-old_phase,360)
            if name=="phase_m":
                position=crossing_fraction(old_magnitude,magnitude,1)
                if position is not None:return old_phase+position*(phase-old_phase)-base
            else:
                position=crossing_fraction(old_phase,phase,base)
                if position is not None:return -20*math.log10(old_magnitude+position*(magnitude-old_magnitude))
        previous=magnitude,phase
    return None


def bode_margins(times,values,branch=0):
    if len(times)!=len(values) or len(times)<2 or any(not math.isfinite(x) or x<0 for x in times) or any(
            a>=b for a,b in zip(times,times[1:])):
        raise ValueError("环路裕度需要非负、严格递增的频率点和复数环路增益。")
    if type(branch) is not int:
        raise ValueError("相位分支须为整数周。")
    rows=[]
    prev=None
    for x,z in zip(times,values):
        if not math.isfinite(z.real) or not math.isfinite(z.imag) or abs(z)==0:
            prev=None
            continue
        g=20*math.log10(abs(z))
        angle=math.degrees(cmath.phase(z))
        if prev is None:
            phase=angle+360*branch
            if abs(g)<1e-12:
                rows.append(("相位裕度",x,180+phase,"°"))
            if math.isclose((phase+180)%360,0.,abs_tol=1e-10):
                rows.append(("增益裕度",x,-g,"dB"))
        else:
            xp,gp,pp,last_angle=prev
            increment=math.remainder(angle-last_angle,360.)
            if math.isclose(abs(increment),180.,abs_tol=1e-9):
                raise ValueError("相邻相位方向无法唯一展开，请使用更密的频率采样。")
            phase=pp+increment
            def position(frac):
                return (math.exp(math.log(xp)*(1-frac)+math.log(x)*frac) if xp>0 else
                        xp+(x-xp)*frac)
            # Include the right edge only, avoiding duplicate exact samples.
            if gp<0<=g or gp>0>=g:
                frac=-gp/(g-gp)
                rows.append(("相位裕度",position(frac),180+pp+(phase-pp)*frac,"°"))
            low,high=sorted((pp,phase))
            for m in range(math.ceil((low-180)/360),math.floor((high-180)/360)+1):
                critical=180+360*m
                if pp==phase or critical==pp:
                    continue
                frac=(critical-pp)/(phase-pp)
                rows.append(("增益裕度",position(frac),-(gp+(g-gp)*frac),"dB"))
        prev=x,g,phase,angle
    return rows


def two_port(s11,s12,s21,s22):
    if any(not (math.isfinite(z.real) and math.isfinite(z.imag)) for z in (s11,s12,s21,s22)):
        raise ValueError("所选频率处的网络参数未知。")
    from formula_rf import standard_invariants
    delta,k,ratio,mag=standard_invariants(s11,s12,s21,s22)
    coupling=abs(s12*s21)
    den_src=abs(s22-delta*s11.conjugate())+coupling
    den_load=abs(s11-delta*s22.conjugate())+coupling
    def mu(numerator,den):
        if den:
            return numerator/den
        return math.copysign(math.inf,numerator) if numerator else None
    def loss(z):
        return -20*math.log10(abs(z)) if z else math.inf
    def vswr(z):
        return (1+abs(z))/(1-abs(z)) if abs(z)<1 else math.inf if abs(z)==1 else None
    rows=[("输入回波损耗",loss(s11),"dB"),("输出回波损耗",loss(s22),"dB"),
          ("正向插入损耗",loss(s21),"dB"),("输入 VSWR",vswr(s11),""),
          ("输出 VSWR",vswr(s22),""),("|Δ|",abs(delta),""),("Rollett K",k,""),
          ("μ 源端",mu(1-abs(s11)**2,den_src),""),("μ 负载端",mu(1-abs(s22)**2,den_load),"")]
    if k is not None and k>1 and abs(delta)<1:
        rows.append(("最大可用增益 MAG",10*math.log10(mag) if mag>0 else -math.inf,"dB"))
    return rows


def open_frequency_metrics(viewer):
    win=tk.Toplevel(viewer.root);win.title("环路裕度与双端口网络")
    win.geometry("790x520")
    data=viewer.data
    pairs=complex_pairs(data)
    frame=ttk.Frame(win,padding=8);frame.pack(fill="both",expand=True)
    bar=ttk.Frame(frame);bar.pack(fill="x")
    mode=ttk.Combobox(bar,values=("复数环路增益","双端口 S 参数"),state="readonly",width=15)
    mode.current(1 if all(n in pairs for n in ("S(1,1)","S(1,2)","S(2,1)","S(2,2)")) else 0)
    mode.pack(side="left")
    channel=ttk.Combobox(bar,values=list(pairs),state="readonly",width=20)
    if pairs:channel.current(0)
    channel.pack(side="left",padx=3)
    prompt=tk.StringVar(win)
    ttk.Label(bar,textvariable=prompt).pack(side="left")
    arg=tk.StringVar(win)
    ttk.Entry(bar,textvariable=arg,width=10).pack(side="left")
    tip=tk.StringVar(win)
    ttk.Label(frame,textvariable=tip,wraplength=740).pack(fill="x",pady=6)
    status=tk.StringVar(win)
    actions=ttk.Frame(frame);actions.pack(side="bottom",fill="x")
    ttk.Label(frame,textvariable=status).pack(side="bottom",fill="x")
    table=ttk.Treeview(frame,columns=("metric","freq","value","unit"),show="headings")
    for col,label in zip(table["columns"],("指标","频率 (Hz)","结果","单位")):
        table.heading(col,text=label);table.column(col,width=125)
    scroll=ttk.Scrollbar(frame,command=table.yview);scroll.pack(side="right",fill="y")
    table.configure(yscrollcommand=scroll.set);table.pack(fill="both",expand=True)
    def update(event=None):
        network=mode.current()==1
        channel.configure(state="disabled" if network else "readonly")
        prompt.set(f"查询频率 ({data.unit})" if network else "起始相位偏移（周）")
        point=viewer.cursors[0] if viewer.cursors[0] is not None else (data.start/2+data.end/2)
        arg.set(f"{point:.12g}" if network else "0")
        tip.set("按频率线性插值各 S 参数的实部和虚部。回波损耗与 VSWR 按匹配终端的反射系数计算；"
                "仅在 K > 1 且 |Δ| < 1 时给出 MAG。" if network else
                "选择负反馈开环复增益 L。报告所有单位增益交点的 180° + 展开相位，以及所有奇数倍 180° "
                "交点的负增益 dB。正频率区间按对数频率插值；相邻真实相位变化须小于 180°。")
        table.delete(*table.get_children());status.set("")
    def run():
        table.delete(*table.get_children())
        try:
            if data.unit not in FREQ or not pairs:
                raise ValueError("请选择包含实部与虚部通道的频域数据。")
            scale=FREQ[data.unit]
            if mode.current()==1:
                f=float(arg.get())
                if not math.isfinite(f) or not data.start<=f<=data.end:
                    raise ValueError("查询频率超出数据范围。")
                values=[]
                for name in ("S(1,1)","S(1,2)","S(2,1)","S(2,2)"):
                    if name not in pairs:raise ValueError(f"缺少 {name} 的复数分量。")
                    re,im=pairs[name]
                    values.append(complex(sample(re,f),sample(im,f)))
                rows=[(name,f*scale,v,unit) for name,v,unit in two_port(*values)]
            else:
                real,imag=pairs[channel.get()]
                if real.time is not imag.time and list(real.time)!=list(imag.time):
                    raise ValueError("复数分量需要相同的频率采样点。")
                rows=bode_margins([v*scale for v in real.time],[complex(a,b) for a,b in zip(real.values,imag.values)],
                                  int(arg.get()))
            for name,f,v,unit in rows:
                table.insert("","end",values=(name,f"{f:.9g}","—" if v is None else f"{v:.9g}",unit))
            status.set("当前扫描范围没有检测到交点。" if not rows else f"{len(rows)} 项结果")
            return rows
        except (ValueError,ArithmeticError) as exc:
            status.set(str(exc));return []
    def export():
        rows=run()
        if not rows:return
        path=filedialog.asksaveasfilename(parent=win,defaultextension=".csv",filetypes=[("CSV","*.csv")])
        if path:
            try:
                with write_text_atomically(path,encoding="utf-8-sig") as stream:
                    writer=csv.writer(stream);writer.writerow(["指标","频率 (Hz)","值","单位"])
                    writer.writerows(rows)
            except OSError as exc:status.set(str(exc))
    from formula_rf import open_conversion
    from rf_circles import open_circles
    from loadpull import open_loadpull
    from channel_jobs import JobsWindow
    for label,fn in (("计算",run),("导出 CSV…",export),("转换网络矩阵…",lambda:open_conversion(viewer,data)),
                     ("反射系数圆图…",lambda:open_circles(viewer,data))):
        ttk.Button(actions,text=label,command=fn).pack(side="left",padx=3)
    if len(data.sweep_parameters)==2 and getattr(data,"sweep_family",None):
        ttk.Button(actions,text="负载牵引等值线…",command=lambda:open_loadpull(viewer,data)).pack(side="left",padx=3)
    ttk.Button(actions,text="双端口作业…",command=lambda:JobsWindow(viewer)).pack(side="left",padx=3)
    mode.bind("<<ComboboxSelected>>",update)
    update();run()
    return win
