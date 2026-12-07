"""Complex signal projections and polar/Smith geometry for source-linked panels."""
from array import array
import cmath
import math

from chart_axes import Axis, clipped_paths
from frequency_metrics import first_margin, complex_pairs

PLANES=("polar","smith")
MODES={"mag":"幅值","real":"Re","imag":"Im","phase":"相位 °"}
RF_METRICS={"phase_m","gain_m","nyfreq","naturalfreq","quality","dampratio"}


def pair_for(data,signal):
    base,sep,_=signal.name.rpartition(" · ")
    if not sep:
        return "",None
    memo=getattr(data,"_graph_complex_pairs",None)
    if memo is None or memo[0]!=len(data.signals):
        memo=data._graph_complex_pairs=(len(data.signals),complex_pairs(data))
    pair=memo[1].get(base)
    return (base,pair) if pair else ("",None)


def projected(name,pair,mode):
    from waveview import Signal
    re,im=pair
    if re.time is not im.time and re.time!=im.time:
        raise ValueError("复信号的实部和虚部须有一致的频率采样")
    if mode=="real":
        return re
    if mode=="imag":
        return im
    values=(math.hypot(x,y) if mode=="mag" else math.degrees(math.atan2(y,x)) for x,y in zip(re.values,im.values))
    return Signal(name+" · "+MODES[mode],re.time,array("d",values),"analog")


def sampled_pair(pair):
    re,im=pair
    return ((f,complex(x,y)) for f,x,y in zip(re.time,re.values,im.values) if math.isfinite(x) and math.isfinite(y))


def transform(z,panel):
    if panel.kind=="polar":
        return z
    unit=panel.options.get("smith_data","z")
    if unit=="s":
        return z
    z0=panel.options.get("normz",50.)
    scaled=z/z0 if unit=="z" else z*z0
    if scaled==-1:
        return complex(math.nan,math.nan)
    return (scaled-1)/(scaled+1) if unit=="z" else (1-scaled)/(1+scaled)


def rf_metric(op,line,panel,options,eng,number):
    if len(options)%2:
        raise ValueError("测量选项需要成对的参数")
    if not line.pair:
        raise ValueError("该测量需要复数 AC 信号")
    opts=dict(zip(options[::2],options[1::2]))
    if op in ("phase_m","gain_m"):
        if set(opts)-{"-basedeg"} or panel.kind!="linear":
            raise ValueError("裕度测量需要线性 AC 面板和 -basedeg 0 或 -180")
        base=number(opts.get("-basedeg",-180.))
        if base not in (0,-180):
            raise ValueError("相位基准须为 0 或 -180 度")
        re,im=line.pair
        values=(complex(x,y) for x,y in zip(re.values,im.values))
        label="PhaseM: PhaseMargin:" if op=="phase_m" else "GainM: GainMargin:"
        result=first_margin(values,op,base)
        return label+eng(result) if result is not None else label.split(":")[0]+": "
    if panel.kind!="polar" or set(opts)!={"-real","-imag"}:
        raise ValueError("该测量需要极坐标面板，以及 -real 和 -imag 坐标")
    loc=complex(number(opts["-real"]),number(opts["-imag"]))
    point=min(sampled_pair(line.pair),key=lambda point:abs(point[1]-loc),default=None)
    if not point:
        raise ValueError("没有可测量的有限复数采样")
    f,z=point
    label={"nyfreq":"NYFreq: Frequency:","naturalfreq":"NaturalF: Natural Freq:",
           "quality":"QFactor: Quality Factor:","dampratio":"DRatio: Damping Ratio:"}[op]
    radius=abs(z)
    if op=="nyfreq":
        result=f*line.scale
    elif op=="naturalfreq":
        result=radius
    elif op=="quality":
        result=radius/(-2*z.real) if z.real else math.inf
    else:
        result=-z.real/radius if radius else math.nan
    return label+(eng(result) if math.isfinite(result) else str(result))


def render_plane(chart,v,key,cell):
    from tcl_views import DASH,eng,pixel_samples
    view=chart.views[v]
    panel=chart.panels[key]
    canvas=view.canvas
    x,y,width,height=cell
    box=(x+35,y+43,x+width-16,y+height-22)
    if box[2]<=box[0] or box[3]<=box[1]:
        return
    size=min(box[2]-box[0],box[3]-box[1])*.47
    cx,cy=(box[0]+box[2])/2,(box[1]+box[3])/2
    bound=1.
    if panel.kind=="polar":
        for l in panel.lines:
            line=chart.lines[l]
            if line.pair:
                ck=(l,"polar_bound",id(line.pair[0].values),len(line.pair[0].time))
                if ck not in chart.cache:
                    chart.cache[ck]=max((abs(z) for _,z in sampled_pair(line.pair)),default=0.)
                bound=max(bound,chart.cache[ck])
    bound=panel.options.get("radius",bound)
    if not math.isfinite(bound) or bound<=0:
        bound=1.
    xa=Axis(-bound,bound,cx-size,cx+size)
    ya=Axis(-bound,bound,cy+size,cy-size)
    chart.axis_maps[key]=xa,ya
    chart.hits[v][key]=box,(-bound,bound)
    def xy(z):
        return xa.pixel(z.real),ya.pixel(z.imag)
    def circle(z,radius,style="#405363"):
        xx,yy=xy(z)
        rr=size*radius/bound
        canvas.create_oval(xx-rr,yy-rr,xx+rr,yy+rr,outline=style,tags=("plane_grid",))
    def path(zs,color,style=(),weight=1,tags=("plane_grid",)):
        for run in clipped_paths(((z.real,z.imag) for z in zs),(-bound,bound),(-bound,bound)):
            coords=[]
            for pair in pixel_samples((xy(complex(*pt)) for pt in run)):
                coords.extend(pair)
            if len(coords)>=4:
                canvas.create_line(*coords,fill=color,width=weight,dash=style,tags=tags)
    caption=panel.title or ("极坐标" if panel.kind=="polar" else "Smith 圆图")
    canvas.create_text(x+9,y+10,text=caption,anchor="w",fill="#dce7ef",font=("TkDefaultFont",11,"bold"))
    if key in (view.focus,view.selected):
        canvas.create_rectangle(*box,outline="#4c6571")
    if panel.kind=="polar":
        for r in (.25,.5,.75,1.):
            circle(0j,r*bound)
        for angle in range(0,180,30):
            end=cmath.rect(bound,math.radians(angle))
            path((-end,end),"#3c5161")
        canvas.create_text(cx+size,cy+4,text=eng(bound),anchor="ne",fill="#a9bac9")
    else:
        circle(0j,1)
        path((-1+0j,1+0j),"#647688")
        for r in (.2,.5,1.,2.,5.):
            circle(r/(1+r)+0j,1/(1+r))
        for reactance in (.2,.5,1.,2.,5.):
            for sign in (-1,1):
                curve=[]
                for n in range(100):
                    z=complex(math.tan(n/100*math.pi/2),sign*reactance)
                    curve.append((z-1)/(z+1))
                path(curve+[1+0j],"#394d60")
    tx=x+9
    for l in panel.lines:
        line=chart.lines[l]
        color="#%02x%02x%02x"%line.rgb
        label=chart.aliases.get(line.wave) or line.base or line.signal.name
        item=canvas.create_text(tx,y+28,text=label,anchor="w",fill=color,tags=("legend",l))
        tx=canvas.bbox(item)[2]+12
        if not line.pair:
            continue
        re,im=line.pair
        path((transform(complex(a,b),panel) for a,b in zip(re.values,im.values)),color,DASH[line.style],
             3 if line.width=="thick" or line.highlighted else 1.5,("trace",l))
    for i,m in enumerate(k for k,metric in chart.measures.items() if metric.line in panel.lines):
        canvas.create_text(box[2]-3,box[1]+4+i*16,text=chart.query(m),anchor="ne",fill="#eeeab7",tags=("annotation",))
    if view.notes_layer:
        view.notes_layer.region(key,panel.drawings,box,lambda a,b:xy(complex(a,b)),
                                lambda a,b:(xa.value(a),ya.value(b)),())


def plane_menu(menu,panel,save):
    import tkinter as tk
    from tkinter import messagebox,ttk
    def reset():
        opts=dict(panel.options)
        opts.pop("radius",None)
        save(opts)
    menu.add_command(label="适合复平面",command=reset)
    if panel.kind!="smith":
        return
    def edit():
        win=tk.Toplevel(menu.winfo_toplevel())
        win.title("Smith 圆图设置")
        frame=ttk.Frame(win,padding=12)
        frame.pack(fill="both",expand=True)
        choices={"阻抗 Z (Ω)":"z","导纳 Y (S)":"y","反射系数 Γ":"s"}
        source=tk.StringVar(win,next(label for label,value in choices.items() if value==panel.options.get("smith_data","z")))
        impedance=tk.StringVar(win,str(panel.options.get("normz",50.)))
        for row,label in enumerate(("复数输入","参考阻抗 (Ω)")):
            ttk.Label(frame,text=label).grid(row=row,column=0,sticky="w",padx=4,pady=3)
        ttk.Combobox(frame,values=list(choices),textvariable=source,state="readonly").grid(row=0,column=1)
        ttk.Entry(frame,textvariable=impedance).grid(row=1,column=1)
        def apply():
            try:
                z0=float(impedance.get())
                if not math.isfinite(z0) or z0<=0:
                    raise ValueError()
            except ValueError:
                messagebox.showerror("参考阻抗","请输入有限正数。",parent=win)
                return
            save(dict(panel.options,smith_data=choices[source.get()],normz=z0))
            win.destroy()
        ttk.Button(frame,text="应用",command=apply).grid(row=2,column=1,sticky="e")
    menu.add_command(label="Smith 圆图设置…",command=edit)
