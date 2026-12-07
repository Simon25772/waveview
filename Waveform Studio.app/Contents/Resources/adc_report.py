"""ADC report views, independent input setup files, and toolbox image export."""
import configparser
from dataclasses import dataclass
import math
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import tkinter as tk
from tkinter import filedialog, ttk

from plot_export import save_plot
from workspace_io import write_text_atomically


@dataclass
class ADCReport:
    source: str
    rows: list
    # chart name -> (horizontal axis unit, [(curve label, x values, y values), ...])
    graphs: dict


def static_graphs(times, samples, unit, result):
    counts, dnl, inl = result
    codes = range(len(counts))
    return {
        "采样信号": (unit, [("样本", times, samples)]),
        "码直方图": ("code", [("命中数", codes, counts)]),
        "DNL": ("code", [("DNL (LSB)", codes[1:-1], dnl)]),
        "INL": ("code", [("INL (LSB)", codes[1:-1], inl)]),
    }


def dynamic_graphs(times, samples, unit, trace, rows):
    metrics = {name:value for name,value,_ in rows}
    n, k, mean = len(samples), int(metrics["基波频点"]), metrics["直流分量"]
    phase = math.tau*k/n
    # Least-squares sine at the chosen coherent bin, including DC offset.
    cosine = 2/n*math.fsum((y-mean)*math.cos(phase*i) for i,y in enumerate(samples))
    sine = 2/n*math.fsum((y-mean)*math.sin(phase*i) for i,y in enumerate(samples))
    ideal = [mean+cosine*math.cos(phase*i)+sine*math.sin(phase*i) for i in range(n)]
    peak = trace.values[k]
    # At DC and Nyquist only a single sideband exists. For a *power* ratio the
    # amplitude of a real-only bin therefore carries an extra factor of sqrt(2).
    power = [20*math.log10(v/peak)+(10*math.log10(2) if i in (0,n//2) else 0.)
             if v>0 else -math.inf for i,v in enumerate(trace.values)]
    return {
        "采样信号": (unit, [("样本", times, samples), ("基波拟合", times, ideal)]),
        "采样误差": (unit, [("样本 − 基波拟合", times, [y-ref for y,ref in zip(samples,ideal)])]),
        "功率谱": ("Hz", [("相对基波的功率 (dBc)", trace.time, power)]),
    }


SETUP_KEYS = {"mode","sampling","bits","order","fundamental","offset","count","start","stop","rate",
              "input","clock","scope","unit"}


def save_setup(path, settings):
    if set(settings)!=SETUP_KEYS:
        raise ValueError("ADC 设置字段不完整。")
    ini=configparser.ConfigParser(interpolation=None)
    ini["Waveform Studio ADC"]={"version":"1",**settings}
    with write_text_atomically(path, encoding="utf-8") as stream:
        ini.write(stream)


def load_setup(path):
    ini=configparser.ConfigParser(interpolation=None)
    try:
        with Path(path).open(encoding="utf-8-sig") as stream:
            ini.read_file(stream)
    except (UnicodeError,configparser.Error) as err:
        raise ValueError("无法解析 Waveform Studio ADC INI 文件。") from err
    section="Waveform Studio ADC"
    if not ini.has_section(section) or ini.get(section,"version",fallback="")!="1":
        raise ValueError("需要 Waveform Studio ADC 版本 1 的 INI 设置。")
    result=dict(ini[section])
    del result["version"]
    if set(result)!=SETUP_KEYS:
        raise ValueError("ADC 设置包含缺失或未知字段。")
    if result["mode"] not in ("ramp","sine") or result["sampling"] not in ("samples","clock","uniform"):
        raise ValueError("ADC 设置包含未知的测量或采样模式。")
    try:
        valid=2<=int(result["bits"])<=16 and 2<=int(result["order"])<=20 and int(result["offset"])>=0
        for key in ("count","fundamental"):
            if result[key]:valid=valid and int(result[key])>=(2 if key=="count" else 1)
        for key in ("start","stop","rate"):
            if result[key]:valid=valid and math.isfinite(float(result[key]))
        if result["start"] and result["stop"]:valid=valid and float(result["start"])<=float(result["stop"])
        if result["rate"]:valid=valid and float(result["rate"])>0
    except ValueError:
        valid=False
    if not valid:raise ValueError("ADC 设置的采样或分析参数超出范围。")
    return result


def envelope(xs, ys, width):
    """Keep both extremes in every visible horizontal pixel bucket, in sample order."""
    n=len(xs)
    if n<=4*width:return zip(xs,ys)
    lo,hi=xs[0],xs[-1]
    scale=max(1,width-1)/(hi-lo)
    groups={}
    for i,(x,y) in enumerate(zip(xs,ys)):
        if not math.isfinite(y):continue
        key=int((x-lo)*scale)
        if key not in groups:
            groups[key]=[i,i]
        else:
            pair=groups[key]
            if y<ys[pair[0]]:pair[0]=i
            if y>ys[pair[1]]:pair[1]=i
    return ((xs[i],ys[i]) for pair in groups.values() for i in sorted(set(pair)))


def save_dashboard(canvas, path, fmt):
    kind=fmt.lower()
    if kind not in ("jpg","bmp","png"):
        raise ValueError("ADC 图像格式支持 jpg、bmp 或 png。")
    target=Path(path)
    canvas.update_idletasks()
    with TemporaryDirectory(dir=target.parent) as tmp:
        image=Path(tmp)/("adc."+kind)
        try:
            save_plot(canvas,image)
        except subprocess.SubprocessError as err:
            raise ValueError(f"ADC 图像转换失败 {err}") from err
        os.replace(image,target)


class Dashboard:
    colors=("#65d5cf","#f5bd73","#b998ec")

    def __init__(self,viewer):
        self.viewer=viewer
        self.window=tk.Toplevel(viewer.root)
        self.window.title("ADC 测量结果")
        self.window.geometry("900x580")
        self.window.minsize(570,360)
        self.report=None
        tools=ttk.Frame(self.window,padding=(8,5))
        tools.pack(fill="x")
        self.chart=tk.StringVar(self.window)
        self.chooser=ttk.Combobox(tools,textvariable=self.chart,state="readonly",width=19)
        self.chooser.pack(side="left")
        self.chooser.bind("<<ComboboxSelected>>",self.draw)
        self.index=tk.BooleanVar(self.window)
        self.by_index=ttk.Checkbutton(tools,text="按 bin 显示功率谱",variable=self.index,command=self.draw)
        self.by_index.pack(side="left",padx=7)
        ttk.Button(tools,text="打开为波形",command=self.open_wave).pack(side="left")
        ttk.Button(tools,text="导出图像…",command=self.export).pack(side="right")
        self.canvas=tk.Canvas(self.window,background="#122230",highlightthickness=0)
        self.canvas.pack(fill="both",expand=True)
        self.canvas.bind("<Configure>",self.draw)
        self.status=tk.StringVar(self.window)
        ttk.Label(self.window,textvariable=self.status).pack(fill="x",padx=8)

    def update(self,report):
        preserve=self.chart.get()
        self.report=report
        choices=list(report.graphs) if report else []
        self.chooser.configure(values=choices)
        self.chart.set(preserve if preserve in choices else next(iter(choices),""))
        self.status.set("")
        self.draw()

    def series(self):
        unit,curves=self.report.graphs[self.chart.get()]
        if self.chart.get()=="功率谱" and self.index.get():
            return "bin",[(label,range(len(x)),y) for label,x,y in curves]
        return unit,curves

    def draw(self,event=None):
        c=self.canvas
        c.delete("all")
        width,height=c.winfo_width(),c.winfo_height()
        if min(width,height)<80:return
        c.create_text(14,14,text="ADC  ·  "+(self.report.source if self.report else "等待测量"),anchor="nw",
                      fill="#dce8ef",font=("Helvetica",13,"bold"),width=width-28)
        if not self.report:
            c.create_text(width/2,height/2,text="在波形分析的 ADC 页中选择样本并计算指标。",fill="#b6c7d4")
            return
        graph=self.chart.get()
        self.by_index.configure(state="normal" if graph=="功率谱" else "disabled")
        unit,curves=self.series()
        left,top,right,bottom=72,82,max(156,width-240),height-47
        c.create_text(left,46,text="  ·  ".join(label for label,x,y in curves),anchor="w",fill="#c2d8e3")
        xlo=min(x[0] for _,x,y in curves);xhi=max(x[-1] for _,x,y in curves)
        if xlo==xhi:xhi=xlo+1
        if graph=="功率谱":
            valid=[v for _,_,ys in curves for v in ys if math.isfinite(v)]
            # Floor just the display of absent or numerically negligible bins, keeping raw dBc on export.
            ymax=max(0.,max(valid,default=0.));ymin=min(ymax-10,max(-180.,min(valid,default=-180.)))
        else:
            ymin=min(min(y) for _,x,y in curves);ymax=max(max(y) for _,x,y in curves)
        if ymin==ymax:ymin-=.5;ymax+=.5
        sx=(right-left)/(xhi-xlo);sy=(bottom-top)/(ymax-ymin)
        for k in range(5):
            x=left+(right-left)*k/4;y=bottom-(bottom-top)*k/4
            c.create_line(x,top,x,bottom,fill="#324959")
            c.create_line(left,y,right,y,fill="#324959")
            c.create_text(x,bottom+9,anchor="n",text=f"{xlo+(xhi-xlo)*k/4:.4g}",fill="#aebfcb")
            c.create_text(left-6,y,anchor="e",text=f"{ymin+(ymax-ymin)*k/4:.4g}",fill="#aebfcb")
        c.create_text((right+left)/2,height-8,anchor="s",text=unit,fill="#cad7e4")
        for (label,x,y),color in zip(curves,self.colors):
            displayed=[max(ymin,v) for v in y] if graph=="功率谱" else y
            coords=[coord for xx,yy in envelope(x,displayed,max(2,int(right-left)))
                    for coord in (left+(xx-xlo)*sx,bottom-(yy-ymin)*sy)]
            if len(coords)>=4:c.create_line(*coords,fill=color,width=1.5,tags="curve")
            elif len(coords)==2:c.create_oval(coords[0]-2,coords[1]-2,coords[0]+2,coords[1]+2,fill=color)
        for i,(label,value,u) in enumerate(self.report.rows):
            y=top+19*i
            if y>height-8:break
            c.create_text(right+13,y,anchor="w",text=f"{label}   {value:.6g} {u}",fill="#d6e1eb",tags="metric")

    def open_wave(self):
        if not self.report:return
        from waveview import Dataset,Signal
        unit,curves=self.series()
        waves=[Signal(label,list(x),list(y)) for label,x,y in curves]
        self.viewer.load(Dataset(waves,min(s.time[0] for s in waves),max(s.time[-1] for s in waves),unit),
                         "ADC · "+self.chart.get())

    def export(self):
        path=filedialog.asksaveasfilename(parent=self.window,defaultextension=".png",
                        filetypes=[("PNG","*.png"),("JPEG","*.jpg"),("Bitmap","*.bmp")])
        if path:
            try:save_dashboard(self.canvas,path,Path(path).suffix[1:])
            except (OSError,ValueError) as err:self.status.set(str(err))


def show_dashboard(viewer):
    view=getattr(viewer,"_adc_dashboard",None)
    if view is None or not view.window.winfo_exists():
        view=viewer._adc_dashboard=Dashboard(viewer)
    view.update(getattr(viewer,"_adc_report",None))
    view.window.deiconify()
    view.window.lift()
    view.window.update_idletasks()
    return view
