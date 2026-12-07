"""Two-port constant-gain, stability, VSWR and noise circles in the reflection plane."""
import cmath
import csv
import math
import re

from formula_math import Wave,WaveFamily
from workspace_io import write_text_atomically

CIRCLE_OPS={"apgc","opgc","stabc_in","stabc_out","vswrc_in","vswrc_out"}
NOISE_OPS={"nfmin","nf","Rn","noisec","gmin"}
RF_SWEEP_NAMES={"lsb","ssb","gpc_gain","gpc_freq","gac_gain","gac_freq","nc_gain","nc_freq"}
NOISE_NAMES=("Fmin · dB","Γopt · 幅值","Γopt · 相位 °","Rn · Ω")


def radius_from_squared(squared):
    if squared < -1e-12:
        raise ValueError("该频率和目标值没有实数半径的圆")
    return math.sqrt(max(0.,squared))


def geometry(op,coefficients,value=None):
    a,b,c,d=coefficients
    if not all(map(cmath.isfinite,coefficients)):
        raise ValueError("指定频率处的网络参数未知")
    if op in ("stabc_out","opgc","vswrc_out"):
        a,d=d,a
    delta=a*d-b*c
    factor=a-delta*d.conjugate()
    if op.startswith("stabc"):
        denominator=abs(a)**2-abs(delta)**2
        if denominator==0:raise ValueError("该频率的稳定边界退化为直线")
        return factor.conjugate()/denominator,abs(b*c/denominator)
    if op.startswith("vswrc"):
        if not math.isfinite(value) or value<1:raise ValueError("VSWR 须为大于或等于 1 的有限数值")
        rho=(value-1)/(value+1)
        denominator=1-(rho*abs(a))**2
        if denominator==0:raise ValueError("该频率的驻波比边界退化为直线")
        return a.conjugate()*(1-rho*rho)/denominator,abs(rho*(1-abs(a)**2)/denominator)
    if not c:raise ValueError("正向传输为零，增益圆无定义")
    ratio=10**(value/10)/abs(c)**2
    denominator=1+ratio*(abs(a)**2-abs(delta)**2)
    if denominator==0:raise ValueError("该频率的增益边界退化为直线")
    center=ratio*factor.conjugate()/denominator
    return center,radius_from_squared(abs(center)**2+(1-ratio*(1-abs(d)**2))/denominator)


def circle_points(center,radius):
    if radius==0:return [complex(center)]
    return [center+radius*complex(math.sin(math.radians(i)),-math.cos(math.radians(i))) for i in range(361)]


def noise_channels(data):
    mapping={s.name:s for s in data.signals}
    if not all(name in mapping for name in NOISE_NAMES):
        raise ValueError("请打开 Touchstone 噪声参数数据集")
    return [mapping[name] for name in NOISE_NAMES]


def noise_at(channels,f):
    if not all(s.time[0]<=f<=s.time[-1] for s in channels):
        raise ValueError("频率超出噪声数据范围")
    from analysis_tools import sample
    nf,m,p,r=[sample(s,f) for s in channels]
    return 10**(nf/10),cmath.rect(m,math.radians(p)),r


def noise_circle(noise,reference,db):
    minimum,gamma,r=noise
    target=10**(db/10)
    if target<minimum and not math.isclose(target,minimum,rel_tol=1e-13):
        raise ValueError("目标噪声系数低于最小噪声系数")
    if r<=0:raise ValueError("噪声电阻须为正")
    size=max(0.,target-minimum)*reference*abs(1+gamma)**2/(4*r)
    return gamma/(1+size),radius_from_squared(size*(size+1-abs(gamma)**2))/(1+size)


def noise_result(data,op,args):
    from formula_dsp import number
    channels=noise_channels(data)
    x=channels[0].time
    ref=(data.port_impedances or (50.,))[0]
    if op=="noisec":
        if len(args)!=2:raise ValueError("noisec 需要目标噪声系数 (dB) 和频率 (Hz)")
        target,f=map(number,args)
        center,radius=noise_circle(noise_at(channels,f),ref,target)
        points=circle_points(center,radius)
        return Wave([f]*len(points),points,axis_unit="Hz")
    if args:raise ValueError(f"{op} 不需要额外参数")
    if op=="Rn":return Wave(x,channels[3].values,axis_unit=data.unit)
    if op=="gmin":
        values=[]
        for m,a in zip(channels[1].values,channels[2].values):
            g=cmath.rect(m,math.radians(a))
            # S-2021.09's gmin projects |Zopt/Z0| onto both coordinate axes.
            # The imported GammaOpt tracks carry the physical optimum coefficient.
            numerator=(1+1j)*abs(1+g)
            denominator=abs(1-g)
            values.append((numerator-denominator)/(numerator+denominator))
        return Wave(x,values,axis_unit=data.unit)
    minimum=[10**(v/10) for v in channels[0].values]
    if op=="nfmin":return Wave(x,minimum,axis_unit=data.unit)
    values=[]
    for base,m,p,r in zip(minimum,*(s.values for s in channels[1:])):
        g=cmath.rect(m,math.radians(p))
        values.append(base+4*r/ref*m*m/abs(1+g)**2 if g!=-1 else math.inf)
    return Wave(x,values,axis_unit=data.unit)


def circle_grid(start,stop,step):
    if not all(map(math.isfinite,(start,stop,step))) or start>stop or step<=0:
        raise ValueError("扫描终点须不小于起点，步长须为正")
    n=(stop-start)/step
    if not math.isfinite(n) or n>2000:raise ValueError("一次可计算最多 2001 个圆")
    return [start+i*step for i in range(math.floor(n+4*math.ulp(n))+1)]


def family_circles(data,op,args):
    from formula_rf import Network,rf_wave
    from formula_dsp import number
    stability=op in ("ssb","lsb")
    if len(args)!=(3 if stability else 4):raise ValueError("需给出固定目标值或频率，以及起点、终点、步长")
    vals=[number(v) for v in args]
    grid=circle_grid(*vals[-3:])
    vary_gain=op.endswith("_gain")
    noise=op.startswith("nc")
    if noise:
        channels=noise_channels(data)
        # The nc_freq family uses the first tabulated optimum reflection
        # coefficient for the series, while the resistance and Fmin follow f.
        gamma=noise_at(channels,channels[0].time[0])[1]
        ref=(data.port_impedances or (50.,))[0]
    else:
        Network(data)
        sparams=[rf_wave(data,"sp",[i,j]) for i,j in ((1,1),(1,2),(2,1),(2,2))]
        op_single=("stabc_in" if op=="ssb" else "stabc_out" if op=="lsb" else
                   "apgc" if op.startswith("gac") else "opgc")
    angles=[math.radians(i) for i in range(361)]
    members=[];labels=[]
    for v in grid:
        f=vals[0] if vary_gain else v
        target=v if vary_gain else None if stability else vals[0]
        if noise:
            minimum,g,r=noise_at(channels,f)
            center,radius=noise_circle((minimum,g if vary_gain else gamma,r),ref,target)
        else:
            samples=[s.at(f) for s in sparams]
            center,radius=geometry(op_single,samples,target)
        curve=Wave(angles,[center+cmath.rect(radius,a) for a in angles],axis_unit="rad")
        members.append(curve)
        labels.append(f"{f:.12g} Hz" if stability else f"{f:.12g} Hz, {target:.12g} dB")
    return WaveFamily(tuple(labels),members)


def curve_argument(data,arg):
    from formula_rf import rf_wave
    if isinstance(arg,Wave):return arg
    if not isinstance(arg,str):
        raise ValueError("圆图需要四个复数 S 参数输入")
    m=re.fullmatch(r"(?:0\|)?(?:S-Par\.)?S\(([12]),\s*([12])\)",arg,re.I)
    if not m:raise ValueError("请选择当前数据集中的复数 S 参数")
    return rf_wave(data,"sp",[int(m[1]),int(m[2])])


def circle_result(data,op,args):
    from formula_dsp import number
    if len(args)!=(5 if op.startswith("stabc") else 6):
        raise ValueError(f"{op} 需要四个 S 参数、可选目标值和一个频率")
    f=number(args[-1])
    curves=[curve_argument(data,v) for v in args[:4]]
    if any(curve.axis_unit!="Hz" for curve in curves):
        raise ValueError("S 参数须以 Hz 为横轴")
    samples=[curve.at(f) for curve in curves]
    value=None if len(args)==5 else number(args[4])
    points=circle_points(*geometry(op,samples,value))
    return Wave([f]*len(points),points,axis_unit="Hz")


def open_circles(viewer,data):
    import tkinter as tk
    from tkinter import filedialog,ttk
    from formula_rf import Network,rf_wave
    win=tk.Toplevel(viewer.root)
    win.title("反射系数圆图")
    win.geometry("720x560")
    top=ttk.Frame(win,padding=8);top.pack(fill="x")
    try:
        channels=noise_channels(data)
    except ValueError:
        channels=None
    options={"最小噪声及等噪声圆":"noisec"} if channels else {}
    try:
        Network(data)
        options.update({"源端稳定圆":"stabc_in","负载端稳定圆":"stabc_out","可用增益圆":"apgc",
                        "工作增益圆":"opgc","输入驻波比圆":"vswrc_in","输出驻波比圆":"vswrc_out"})
    except ValueError:
        pass
    if not options:
        ttk.Label(top,text="请选择 Touchstone 双端口网络或噪声参数数据集").pack()
        return win
    mode=ttk.Combobox(top,values=list(options),state="readonly",width=19);mode.current(0);mode.pack(side="left")
    ttk.Label(top,text="频率 (Hz)").pack(side="left",padx=4)
    freq=ttk.Entry(top,width=12);freq.insert(0,f"{data.start:.12g}");freq.pack(side="left")
    label=ttk.Label(top);label.pack(side="left",padx=4)
    value=ttk.Entry(top,width=7);value.pack(side="left")
    sweepbar=ttk.Frame(win,padding=(8,2));sweepbar.pack(fill="x")
    sweep=ttk.Combobox(sweepbar,values=("单个圆","扫描频率","扫描目标值"),width=13,state="readonly")
    sweep.current(0);sweep.pack(side="left")
    ttk.Label(sweepbar,text="终点").pack(side="left",padx=4)
    stop=ttk.Entry(sweepbar,width=14);stop.pack(side="left")
    ttk.Label(sweepbar,text="步长").pack(side="left",padx=4)
    step=ttk.Entry(sweepbar,width=14);step.pack(side="left")
    bottom=ttk.Frame(win,padding=6);bottom.pack(side="bottom",fill="x")
    status=tk.StringVar(win);ttk.Label(bottom,textvariable=status,wraplength=640).pack(anchor="w")
    canvas=tk.Canvas(win,bg="#101c28",highlightthickness=0);canvas.pack(fill="both",expand=True)
    sparams=None
    def calculate():
        nonlocal sparams
        f=float(freq.get());op=options[mode.get()]
        if not math.isfinite(f):raise ValueError("频率必须为有限数值")
        target=None if op.startswith("stabc") else float(value.get())
        if sweep.current()==0:settings=[(f,target)]
        elif sweep.current()==1:
            settings=[(x,target) for x in circle_grid(f,float(stop.get()),float(step.get()))]
        else:
            if target is None:raise ValueError("稳定圆支持频率扫描")
            settings=[(f,t) for t in circle_grid(target,float(stop.get()),float(step.get()))]
        rows=[]
        for hz,t in settings:
            if op=="noisec":
                center,r=noise_circle(noise_at(channels,hz),(data.port_impedances or (50.,))[0],t)
            else:
                if sparams is None:sparams=[rf_wave(data,"sp",[a,b]) for a,b in ((1,1),(1,2),(2,1),(2,2))]
                center,r=geometry(op,[s.at(hz) for s in sparams],t)
            rows.append((hz,t,center,r))
        return rows
    def draw(event=None):
        canvas.delete("all")
        try:
            rows=calculate()
            width,height=canvas.winfo_width(),canvas.winfo_height()
            limit=max(1.,max(max(abs(c.real),abs(c.imag))+r for _,_,c,r in rows))
            k=max(1,min(width,height)/2-22)/limit
            def point(z):return (width/2+k*z.real,height/2-k*z.imag)
            for z in (1,1j):
                canvas.create_line(*point(-limit*z),*point(limit*z),fill="#4b6677")
            def circle(c,radius,color):
                canvas.create_oval(*point(c-radius+1j*radius),*point(c+radius-1j*radius),outline=color,width=2)
            circle(0j,1,"#7492a6")
            palette=("#f4b44e","#64c4b0","#e89ec7","#70b4ea","#d9d56a","#b99adf")
            for i,(f,t,center,r) in enumerate(rows):
                color=palette[i%len(palette)]
                circle(center,r,color)
                px,py=point(center);canvas.create_oval(px-2,py-2,px+2,py+2,fill=color)
            if len(rows)==1:
                status.set(f"频率 {f:.9g} Hz，圆心 Γ = {center.real:.7g} {center.imag:+.7g}j，半径 {r:.7g}。灰线是单位圆。")
            else:
                status.set(f"{len(rows)} 个圆，{sweep.get()}从 {rows[0][sweep.current()-1]:.7g} 至 {rows[-1][sweep.current()-1]:.7g}。")
        except (ValueError,ArithmeticError) as exc:
            status.set(str(exc))
    def update(event=None):
        op=options[mode.get()]
        value.configure(state="normal");value.delete(0,"end")
        label.configure(text="增益 (dB)" if op in ("apgc","opgc") else "噪声 (dB)" if op=="noisec" else "VSWR" if op.startswith("vswrc") else "")
        if op.startswith("stabc"):value.configure(state="disabled")
        else:value.insert(0,"3" if op=="noisec" else "2" if op.startswith("vswrc") else "0")
        set_sweep()
    def set_sweep(event=None):
        for entry in (stop,step):entry.configure(state="normal");entry.delete(0,"end")
        if sweep.current()==0:
            for entry in (stop,step):entry.configure(state="disabled")
        elif sweep.current()==1:
            stop.insert(0,f"{data.end:.9g}");step.insert(0,f"{(data.end-data.start)/4 or 1.:.9g}")
        else:
            start=float(value.get() or 0.);stop.insert(0,f"{start+2:.9g}");step.insert(0,"1")
        draw()
    def export():
        try:
            rows=calculate()
            path=filedialog.asksaveasfilename(parent=win,defaultextension=".csv",filetypes=[("CSV","*.csv")])
            if path:
                with write_text_atomically(path,encoding="utf-8-sig") as out:
                    writer=csv.writer(out)
                    extra=["Target"] if len(rows)>1 else []
                    writer.writerow(["Frequency (Hz)",*extra,"Gamma real","Gamma imaginary"])
                    for f,target,center,r in rows:
                        fields=[f,target] if extra else [f]
                        writer.writerows((*fields,z.real,z.imag) for z in circle_points(center,r))
        except (OSError,ValueError,ArithmeticError) as exc:status.set(str(exc))
    ttk.Button(bottom,text="绘图",command=draw).pack(side="left")
    ttk.Button(bottom,text="导出圆坐标…",command=export).pack(side="left")
    mode.bind("<<ComboboxSelected>>",update);canvas.bind("<Configure>",draw)
    sweep.bind("<<ComboboxSelected>>",set_sweep)
    for entry in (freq,value,stop,step):entry.bind("<Return>",draw)
    update()
    return win
