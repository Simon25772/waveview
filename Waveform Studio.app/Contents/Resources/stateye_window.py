"""Inspect imported HSPICE StatEye density and model-produced BER grids."""
from bisect import bisect_left
import csv
import math
import tkinter as tk
from tkinter import ttk,filedialog,messagebox
from stateye import Matrix
from tcl_views import number
from workspace_io import write_text_atomically


def nearest(axis,x):
    i=bisect_left(axis,x)
    return min(range(max(0,i-1),min(len(axis),i+1)),key=lambda k:abs(axis[k]-x))


class StatWindow:
    def __init__(self,viewer):
        i=viewer.current
        _,data,state=viewer.runs[i]
        path=(state or {}).get("source_path")
        datasets=[d for _,d,v in viewer.runs if path and (v or {}).get("source_path")==path]
        names=[s.name for s in data.signals if s.name.lower().startswith("stateye-")]
        if not names or not datasets:
            raise ValueError("请先打开 HSPICE .stet 概率矩阵或含 stateye-端口号 的 WaveView 二维 Y 扫描表")
        self.inputs=datasets
        self.matrix=Matrix.from_runs(datasets,names[0])
        self.window=win=tk.Toplevel(viewer.root)
        win.title("StatEye 概率矩阵")
        win.geometry("880x590")
        frame=ttk.Frame(win,padding=10)
        frame.pack(fill="both",expand=True)
        bar=ttk.Frame(frame);bar.pack(fill="x")
        self.port=tk.StringVar(win,names[0])
        self.mode=tk.StringVar(win,"概率密度")
        def combo(label,var,choices):
            ttk.Label(bar,text=label).pack(side="left",padx=(4,0))
            box=ttk.Combobox(bar,values=choices,textvariable=var,state="readonly",width=13)
            box.pack(side="left",padx=4)
            return box
        combo("端口",self.port,names).bind("<<ComboboxSelected>>",lambda e:self.select_port())
        self.select=combo("图表",self.mode,self.choices())
        self.select.bind("<<ComboboxSelected>>",lambda e:self.draw())
        self.zero=tk.StringVar(win,"0")
        ttk.Label(bar,text="零概率阈值").pack(side="left")
        ttk.Entry(bar,textvariable=self.zero,width=9).pack(side="left",padx=3)
        ttk.Button(bar,text="更新",command=self.draw).pack(side="left")
        ttk.Button(bar,text="导出网格 CSV…",command=self.save).pack(side="right")
        self.canvas=tk.Canvas(frame,background="#15212b",highlightthickness=0)
        self.canvas.pack(fill="both",expand=True,pady=7)
        self.status=tk.StringVar(win)
        ttk.Label(frame,textvariable=self.status,wraplength=815).pack(anchor="w")
        self.canvas.bind("<Configure>",lambda e:self.draw())
        self.canvas.bind("<Button-1>",self.click)
        self.ix=len(self.matrix.time)//2
        self.iy=len(self.matrix.voltage)//2
        self.cells={}

    def choices(self):
        return ("概率密度","BER 等值区","水平 BER 切片","垂直 BER 切片") if self.matrix.ber is not None else ("概率密度",)

    def select_port(self):
        self.matrix=Matrix.from_runs(self.inputs,self.port.get())
        self.select.configure(values=self.choices())
        self.mode.set("概率密度");self.cells.clear();self.draw()

    def click(self,e):
        if self.mode.get() not in ("概率密度","BER 等值区"):return
        x,y=self.box(e.x,e.y)
        self.ix=nearest(self.matrix.time,x)
        self.iy=nearest(self.matrix.voltage,y)
        self.draw()

    def box(self,x,y):
        a,b,d,e=self.bounds
        t=self.matrix.time;v=self.matrix.voltage
        return (t[0]+(min(max(x,a),d)-a)/(d-a)*(t[-1]-t[0]),v[0]+(e-min(max(y,b),e))/(e-b)*(v[-1]-v[0]))

    def draw(self):
        c=self.canvas
        c.delete("all")
        m=self.matrix
        try:
            zero=number(self.zero.get())
            gap,t0,low,high=m.middle_gap(zero)
        except ValueError as exc:
            self.status.set(str(exc));return
        a,b,d,e=self.bounds=54,15,max(80,c.winfo_width()-20),max(45,c.winfo_height()-32)
        c.create_rectangle(a,b,d,e,outline="#647984")
        phase=lambda t:a+(d-a)*(t-m.time[0])/(m.time[-1]-m.time[0])
        amp=lambda v:e-(e-b)*(v-m.voltage[0])/(m.voltage[-1]-m.voltage[0])
        mode=self.mode.get()
        if mode in ("概率密度","BER 等值区"):
            source=m.density if mode=="概率密度" else m.ber
            if not source:return
            # Aggregate each display cell by its maximum; numeric slices use the full matrix.
            if mode not in self.cells:
                w,h=min(220,len(m.time)),min(105,len(m.voltage))
                cells=[[0.]*w for _ in range(h)]
                for j,v in enumerate(m.voltage):
                    r=round((v-m.voltage[0])/(m.voltage[-1]-m.voltage[0])*(h-1))
                    for k,z in enumerate(source[j]):
                        col=round((m.time[k]-m.time[0])/(m.time[-1]-m.time[0])*(w-1))
                        cells[r][col]=max(cells[r][col],z)
                self.cells[mode]=cells
            cells=self.cells[mode];h=len(cells);w=len(cells[0])
            maxval=max(max(row) for row in cells)
            for j,row in enumerate(cells):
                for i,z in enumerate(row):
                    if z<=zero:continue
                    f=max(0,min(1,1+math.log10(z/maxval)/8))
                    if mode=="BER 等值区":f=round(f*8)/8
                    color=(round(54+195*f),round(84+130*f),round(161-78*f))
                    c.create_rectangle(a+(d-a)*i/w,e-(e-b)*(j+1)/h,a+(d-a)*(i+1)/w,e-(e-b)*j/h,
                                       fill="#%02x%02x%02x"%color,width=0,tags=("stat_density",))
            if maxval>0:
                c.create_text(d-5,b+5,anchor="ne",fill="#e7f1f8",text=f"色标  {maxval:.2g} 至 {maxval*1e-8:.2g}")
            x,y=phase(m.time[self.ix]),amp(m.voltage[self.iy])
            c.create_line(a,y,d,y,fill="#e1b590",dash=(4,4))
            c.create_line(x,b,x,e,fill="#e1b590",dash=(4,4))
            for i in range(5):
                c.create_text(a-5,e-i*(e-b)/4,text=f"{m.voltage[0]+(m.voltage[-1]-m.voltage[0])*i/4:.3g}",anchor="e",fill="#c1d1dc")
                c.create_text(a+i*(d-a)/4,e+13,text=f"{m.time[0]+(m.time[-1]-m.time[0])*i/4:.3g}s",fill="#c1d1dc")
        else:
            if m.ber is None:return
            horizontal=mode=="水平 BER 切片"
            seq=m.ber[self.iy] if horizontal else [row[self.ix] for row in m.ber]
            axis=m.time if horizontal else m.voltage
            positive=[math.log10(z) for z in seq if z>0]
            floor=min(-1,math.floor(min(positive,default=-1)))
            points=[]
            for z,t in zip(seq,axis):
                x=a+(t-axis[0])/(axis[-1]-axis[0])*(d-a)
                # Exact zeros are unbounded on log axes and break the plotted polyline.
                if z<=0:
                    if len(points)>=4:c.create_line(*points,fill="#a3dfbc",width=2,tags=("ber_slice",))
                    points=[];continue
                points.extend((x,e-(math.log10(z)-floor)/(-floor)*(e-b)))
            if len(points)>=4:c.create_line(*points,fill="#a3dfbc",width=2,tags=("ber_slice",))
            for i in range(5):
                c.create_text(a-5,e-i*(e-b)/4,text=f"1e{floor*(1-i/4):.1f}",anchor="e",fill="#c1d1dc")
                c.create_text(a+i*(d-a)/4,e+13,text=f"{axis[0]+(axis[-1]-axis[0])*i/4:.3g}"+("s" if horizontal else "V"),fill="#c1d1dc")
        val=m.density[self.iy][self.ix]
        rate=f"   BER {m.ber[self.iy][self.ix]:.6g}" if m.ber is not None else ""
        self.status.set(f"{len(m.time)} × {len(m.voltage)}   时间 {m.time[self.ix]:.6g} s   电压 {m.voltage[self.iy]:.6g}   密度 {val:.6g}{rate}\n"
                        f"最大纵向开口 {gap:.6g}  ·  {t0:.6g} s  ·  边界 {low:.6g} 至 {high:.6g}")

    def save(self):
        path=filedialog.asksaveasfilename(parent=self.window,defaultextension=".csv")
        if not path:return
        try:
            with write_text_atomically(path) as fp:
                out=csv.writer(fp);out.writerow(["time_s","voltage","density","BER"])
                for i,v in enumerate(self.matrix.voltage):
                    for j,t in enumerate(self.matrix.time):
                        out.writerow([t,v,self.matrix.density[i][j],self.matrix.ber[i][j] if self.matrix.ber else ""])
        except OSError as exc:
            messagebox.showerror("StatEye",str(exc),parent=self.window)


def open_stateye(viewer):
    try:return StatWindow(viewer)
    except ValueError as exc:messagebox.showinfo("StatEye",str(exc),parent=viewer.root)
