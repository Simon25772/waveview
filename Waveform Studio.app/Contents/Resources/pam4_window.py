"""PAM4 decision-density, opening and finite-record error measurements."""
import math
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from analysis_tools import TIME_SCALE
from pam4_eye import analyze, export
from tcl_views import number


class PAMWindow:
    def __init__(self,viewer):
        self.viewer=viewer
        self.data=viewer.data
        ids=[i for i,s in enumerate(self.data.signals) if s.kind=="analog"]
        if not ids or self.data.unit not in TIME_SCALE:
            raise ValueError("请选择含四电平模拟轨道的时域仿真或实测数据")
        self.window=win=tk.Toplevel(viewer.root)
        win.title("PAM4 眼图与误码统计")
        win.geometry("900x670")
        win.minsize(690,540)
        main=ttk.Frame(win,padding=10)
        main.pack(fill="both",expand=True)
        main.columnconfigure(0,weight=1)
        main.rowconfigure(1,weight=1)
        bar=ttk.Frame(main)
        bar.grid(sticky="ew")
        self.controls={}
        def field(row,col,label,key,initial,choices=None):
            ttk.Label(bar,text=label).grid(row=row,column=col,sticky="w",pady=3)
            value=tk.StringVar(win,initial)
            widget=ttk.Combobox(bar,state="readonly",values=choices,textvariable=value,width=18) if choices else ttk.Entry(bar,textvariable=value,width=16)
            widget.grid(row=row,column=col+1,padx=(4,11),sticky="ew")
            self.controls[key]=value
        self.names={f"{i+1}  {s.name}":s for i,s in enumerate(self.data.signals)}
        analog=[k for k,s in self.names.items() if s.kind=="analog"]
        self.unit=self.data.unit
        scale=TIME_SCALE[self.unit]
        initial_ui=(self.data.end-self.data.start)*scale/64
        initial=next((name for i in [*viewer.browser.rows(),*viewer.selected_indices()]
                      for name in analog if self.names[name] is self.data.signals[i] and
                      self.names[name].name.lower() not in ("v(0)","gnd","0")),analog[0])
        field(0,0,"接收电压","signal",initial,analog)
        field(0,2,"发送符号 0–3","ref","无参考",["无参考",*self.names])
        field(0,4,"符号周期 (s)","ui",format(initial_ui,".6g"))
        field(1,0,"相位原点 (s)","origin",format(self.data.start*scale,".7g"))
        field(1,2,"判决时刻 (UI)","phase","0.5")
        field(1,4,"四个电平","levels","自动")
        self.timings={"指定判决时刻":"fixed","各眼最大宽中心":"width","各眼最大高度":"height","共用中眼宽中心":"middle"}
        field(2,2,"眼中心","timing","指定判决时刻",list(self.timings))
        ttk.Button(bar,text="计算并绘图",command=self.run).grid(row=2,column=4,pady=4,sticky="e")
        ttk.Button(bar,text="导出统计 CSV…",command=self.save).grid(row=2,column=5,pady=4,sticky="e")
        self.visible=tk.BooleanVar(win,False)
        ttk.Checkbutton(bar,text="只分析主图可见范围",variable=self.visible).grid(row=3,column=0,columnspan=2,sticky="w")
        self.mode=tk.StringVar(win,"相位／幅度密度")
        display=ttk.Combobox(bar,values=("相位／幅度密度","错码率随相位"),state="readonly",textvariable=self.mode,width=18)
        display.grid(row=2,column=1,sticky="w")
        display.bind("<<ComboboxSelected>>",lambda e:self.draw())
        self.canvas=tk.Canvas(main,background="#17232e",highlightthickness=0)
        self.canvas.grid(row=1,sticky="nsew",pady=(4,7))
        self.canvas.bind("<Configure>",lambda e:self.draw())
        cols=("eye","threshold","width","height","center","samples","error","reference")
        self.table=ttk.Treeview(main,columns=cols,show="headings",height=3)
        headers=("眼","判决电平","宽度 (UI)","接收开口","采样点 (UI)","样本数","阈值错判率","参考分组开口")
        for k,label in zip(cols,headers):
            self.table.heading(k,text=label);self.table.column(k,width=94,anchor="center")
        self.table.grid(row=2,sticky="ew")
        self.status=tk.StringVar(win,"发送参考轨道应在判决时刻给出预期符号 0、1、2、3。")
        ttk.Label(main,textvariable=self.status,wraplength=830).grid(row=3,sticky="w",pady=(4,0))
        self.result=None

    def run(self):
        values={k:v.get().strip() for k,v in self.controls.items()}
        try:
            scale=TIME_SCALE[self.unit]
            levels=None if values["levels"] in ("","自动") else [float(v) for v in values["levels"].replace("，",",").split(",")]
            self.result=analyze(self.names[values["signal"]],number(values["ui"])/scale,
                                origin=number(values["origin"])/scale,phase=float(values["phase"]),
                                levels=levels,reference=self.names.get(values["ref"]),timing=self.timings[values["timing"]],
                                bounds=(self.viewer.left,self.viewer.right) if self.visible.get() and self.viewer.data is self.data else None)
        except (ArithmeticError,ValueError) as exc:
            self.result=None
            self.status.set(str(exc))
        self.table.delete(*self.table.get_children())
        if self.result:
            r=self.result
            for i,e in enumerate(r["eyes"]):
                self.table.insert("","end",values=(f"{i} / {i+1}",f"{e.threshold:.5g}",f"{e.width:.4g}",
                    f"{e.height:.5g}",f"{e.phase:.4g}",e.n,f"{e.errors/e.compared:.5g}" if e.compared else "—",
                    f"{e.reference_height:.5g}" if e.reference_height is not None else "—"))
            idx=r["index"];n=r["compared"][idx]
            info=(f"Gray BER {r['bit_errors'][idx]}/{2*n} = {r['bit_errors'][idx]/(2*n):.5g}   "
                  f"SER {r['symbol_errors'][idx]}/{n} = {r['symbol_errors'][idx]/n:.5g}") if n else "选择发送参考可测量 Gray BER、SER 与每个判决阈值的错判率。"
            means=" / ".join(format(x,".5g") for x in r["mean"])
            self.status.set(f"{r['count']} 个完整符号  ·  电平均值 {means}\n{info}")
        self.draw()
        return self.result

    def draw(self):
        c=self.canvas
        c.delete("all")
        if not self.result:return
        r=self.result
        a,b,d,e=56,18,max(60,c.winfo_width()-17),max(30,c.winfo_height()-34)
        def xp(x):return a+x*(d-a)
        c.create_rectangle(a,b,d,e,outline="#708995")
        for i in range(5):
            c.create_text(xp(i/4),e+13,text=f"{i/4:g} UI",fill="#c5d4de")
        if self.mode.get()=="错码率随相位":
            compared=r["compared"]
            if not any(compared):
                c.create_text((a+d)/2,(b+e)/2,text="请选择发送符号参考轨道",fill="#c5d4de")
                return
            for i in range(5):
                c.create_text(a-4,e-i*(e-b)/4,text=f"{i/4:g}",anchor="e",fill="#c5d4de")
            for k,color in enumerate(("#71d9bd","#edb48b","#c6a2ee","#ffffff")):
                pts=[]
                for i,t in enumerate(r["phases"]):
                    n=compared[i]
                    if not n:
                        if len(pts)>=4:c.create_line(*pts,fill=color,width=2,tags=("error_curve",))
                        pts=[];continue
                    v=r["threshold_errors"][i][k]/n if k<3 else r["bit_errors"][i]/(2*n)
                    pts.extend((xp(t),e-v*(e-b)))
                if len(pts)>=4:c.create_line(*pts,fill=color,width=2,tags=("error_curve",))
                c.create_text(a+7+k*80,b+6,text=f"阈值 {k+1}" if k<3 else "Gray BER",fill=color,anchor="nw")
            return
        lo,hi=r["limits"]
        def yp(y):return e-(y-lo)/(hi-lo)*(e-b)
        maximum=max(max(col) for col in r["density"])
        nx,ny=len(r["density"]),len(r["density"][0])
        for i,col in enumerate(r["density"]):
            for j,count in enumerate(col):
                if count:
                    f=math.log1p(count)/math.log1p(maximum)
                    rgb=(round(52+170*f),round(92+144*f),round(153-44*f))
                    c.create_rectangle(xp(i/nx),e-(j+1)*(e-b)/ny,xp((i+1)/nx),e-j*(e-b)/ny,
                                       width=0,fill="#%02x%02x%02x"%rgb,tags=("density",))
        for i in range(5):
            value=lo+(hi-lo)*i/4
            c.create_text(a-4,yp(value),text=f"{value:.3g}",anchor="e",fill="#c5d4de")
        for eye in r["eyes"]:
            for offset in (-1,0,1):
                l,u=max(0,eye.left+offset),min(1,eye.right+offset)
                if l<u:c.create_line(xp(l),yp(eye.threshold),xp(u),yp(eye.threshold),fill="#ffe4ac",dash=(3,2),tags=("opening",))
            if eye.height:
                c.create_line(xp(eye.phase),yp(eye.lower),xp(eye.phase),yp(eye.upper),fill="#ffd4ea",width=2,tags=("opening",))

    def save(self):
        if not self.result:
            self.status.set("请先计算眼图统计。")
            return
        path=filedialog.asksaveasfilename(parent=self.window,defaultextension=".csv")
        if path:
            try:export(path,self.result,self.unit)
            except OSError as exc:self.status.set(str(exc))


def open_pam4(viewer):
    try:return PAMWindow(viewer)
    except ValueError as exc:messagebox.showinfo("PAM4 眼图",str(exc),parent=viewer.root)
