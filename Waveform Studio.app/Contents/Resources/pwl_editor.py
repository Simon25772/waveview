"""Interactive point editor for SPICE piecewise-linear stimuli."""
from bisect import bisect_right
import math
from tkinter import Toplevel,Canvas,StringVar,filedialog,ttk

from mixed_signal import write_pwl
from workspace_io import write_text_atomically


class Editor:
    def __init__(self,viewer):
        self.viewer=viewer
        self.run=viewer.runs[viewer.current]
        data=self.run[1]
        self.unit=data.unit
        self.win=w=Toplevel(viewer.root)
        w.title("PWL 激励编辑器")
        w.geometry("800x540")
        frame=ttk.Frame(w,padding=8)
        frame.pack(fill="both",expand=True)
        top=ttk.Frame(frame)
        top.pack(fill="x")
        self.name=StringVar(w,"stimulus")
        ttk.Label(top,text="激励名").pack(side="left")
        ttk.Entry(top,textvariable=self.name,width=18).pack(side="left",padx=4)
        self.status=StringVar(w)
        self.indices=[i for i,s in enumerate(data.signals) if s.kind=="analog" and s.time]
        self.source=ttk.Combobox(top,values=[data.signals[i].name for i in self.indices],state="readonly")
        self.source.pack(side="left",expand=True,fill="x",padx=4)
        if self.indices:
            selected=next((i for i in viewer.selected_indices() if i in self.indices),self.indices[0])
            self.source.current(self.indices.index(selected))
        ttk.Button(top,text="取源波形",command=self.load).pack(side="left")
        pane=ttk.Panedwindow(frame,orient="horizontal")
        pane.pack(expand=True,fill="both",pady=5)
        self.canvas=c=Canvas(pane,bg="#142030",highlightthickness=0)
        pane.add(c,weight=4)
        right=ttk.Frame(pane)
        pane.add(right,weight=1)
        self.table=ttk.Treeview(right,columns=("x","y"),show="headings",selectmode="browse",height=9)
        for k,label in (("x","X ("+self.unit+")"),("y","Y")):
            self.table.column(k,width=85)
            self.table.heading(k,text=label)
        sb=ttk.Scrollbar(right,command=self.table.yview)
        self.table.configure(yscrollcommand=sb.set)
        sb.pack(side="right",fill="y")
        self.table.pack(expand=True,fill="both")
        bar=ttk.Frame(frame)
        bar.pack(fill="x")
        self.x,self.y=StringVar(w,"0"),StringVar(w,"0")
        for key,var in (("X",self.x),("Y",self.y)):
            ttk.Label(bar,text=key).pack(side="left")
            ttk.Entry(bar,textvariable=var,width=10).pack(side="left",padx=2)
        for label,fn in (("插入点",self.add),("修改点",self.edit),("删除点",self.delete),
                         ("撤销",self.undo),("添加轨道",self.apply),("导出 PWL…",self.export)):
            ttk.Button(bar,text=label,command=fn).pack(side="left",padx=2)
        ttk.Label(frame,textvariable=self.status).pack(anchor="w")
        self.points=[(data.start,0.),(data.end if data.end>data.start else data.start+1.,1.)]
        self.history=[]
        self.active=None
        self.drag=None
        self.limits=None
        self.table.bind("<<TreeviewSelect>>",self.selected)
        c.bind("<Configure>",lambda _:self.draw())
        c.bind("<Button-1>",self.press)
        c.bind("<B1-Motion>",self.motion)
        c.bind("<ButtonRelease-1>",self.release)
        c.bind("<Double-Button-1>",self.insert_here)
        self.refresh()

    def remember(self):
        self.history.append(self.points[:])
        del self.history[:-40]

    def load(self):
        index=self.source.current()
        if index<0: return
        sig=self.run[1].signals[self.indices[index]]
        if len(sig.time)>25000:
            self.status.set("请先在信号处理中缩减至 25000 点以内再交互编辑")
            return
        if any(not math.isfinite(y) for y in sig.values):
            self.status.set("PWL 源含未定义的幅值")
            return
        self.remember()
        self.points=list(zip(sig.time,sig.values))
        self.name.set(sig.name+"_pwl")
        self.active=None
        self.refresh()

    def undo(self):
        if self.history:
            self.points=self.history.pop()
            self.active=None
            self.refresh()

    def refresh(self):
        self.table.delete(*self.table.get_children())
        for i,(x,y) in enumerate(self.points):
            self.table.insert("","end",iid=str(i),values=(f"{x:.10g}",f"{y:.10g}"))
        if self.active is not None and self.active<len(self.points):
            self.table.selection_set(str(self.active))
            self.table.see(str(self.active))
            self.fields()
        self.limits=None
        self.draw()

    def fields(self):
        x,y=self.points[self.active]
        self.x.set(f"{x:.15g}")
        self.y.set(f"{y:.15g}")

    def selected(self,e=None):
        rows=self.table.selection()
        if rows:
            self.active=int(rows[0])
            self.fields()
            self.draw()

    def change(self,replace):
        try:
            p=float(self.x.get()),float(self.y.get())
            if not all(map(math.isfinite,p)): raise ValueError
        except ValueError:
            self.status.set("横轴和幅值必须为有限数")
            return
        if replace and self.active is None: return
        self.remember()
        if replace:
            self.points.pop(self.active)
        self.active=bisect_right([x for x,_ in self.points],p[0])
        self.points.insert(self.active,p)
        self.refresh()

    def add(self): self.change(False)
    def edit(self): self.change(True)

    def delete(self):
        if self.active is not None:
            self.remember()
            self.points.pop(self.active)
            self.active=None
            self.refresh()

    def draw(self):
        c=self.canvas
        c.delete("all")
        w,h=max(90,c.winfo_width()),max(90,c.winfo_height())
        if not self.points:
            c.create_text(w/2,h/2,text="输入 X、Y 并插入第一个点",fill="#d7e5ed")
            return
        if self.limits is None:
            xs,ys=zip(*self.points)
            a,b,lo,hi=min(xs),max(xs),min(ys),max(ys)
            dx=(b-a)*.06 if a<b else .5
            dy=(hi-lo)*.12 if lo<hi else max(.5,abs(lo)*.1)
            self.limits=a-dx,b+dx,lo-dy,hi+dy
        a,b,lo,hi=self.limits
        self.box=(45,20,w-15,h-35)
        left,top,right,bottom=self.box
        c.create_rectangle(left,top,right,bottom,outline="#4d6377")
        for i in range(5):
            t=i/4
            c.create_text(left+(right-left)*t,bottom+12,text=f"{a+(b-a)*t:.3g}",fill="#c4d1df")
            c.create_text(left-4,bottom-(bottom-top)*t,text=f"{lo+(hi-lo)*t:.3g}",fill="#c4d1df",anchor="e")
        self.pixels=[(left+(x-a)/(b-a)*(right-left),bottom-(y-lo)/(hi-lo)*(bottom-top)) for x,y in self.points]
        if len(self.pixels)>1:
            c.create_line(*[v for pair in self.pixels for v in pair],fill="#66d9c0",width=2)
        step=max(1,len(self.pixels)//500)
        for i in set(range(0,len(self.pixels),step))|({self.active} if self.active is not None else set()):
            x,y=self.pixels[i]
            c.create_oval(x-3,y-3,x+3,y+3,fill="#ffc178" if i==self.active else "#9eead8",outline="")

    def coord(self,event):
        a,b,lo,hi=self.limits
        l,t,r,d=self.box
        return a+(event.x-l)/(r-l)*(b-a),lo+(d-event.y)/(d-t)*(hi-lo)

    def press(self,e):
        if not self.points: return
        dist,i=min(((px-e.x)**2+(py-e.y)**2,i) for i,(px,py) in enumerate(self.pixels))
        if dist<=100:
            self.active=i
            self.drag=(i,self.points[:])
            self.table.selection_set(str(i))
            self.table.see(str(i))

    def motion(self,e):
        if self.drag is None: return
        i,_=self.drag
        x,y=self.coord(e)
        if i: x=max(x,self.points[i-1][0])
        if i+1<len(self.points): x=min(x,self.points[i+1][0])
        self.points[i]=x,y
        self.fields()
        self.draw()

    def release(self,e):
        if self.drag:
            if self.points!=self.drag[1]:
                self.history.append(self.drag[1])
                del self.history[:-40]
                self.refresh()
            self.drag=None

    def insert_here(self,e):
        if self.limits:
            x,y=self.coord(e)
            self.x.set(str(x))
            self.y.set(str(y))
            self.add()

    def signal(self):
        from waveview import Signal
        if not self.points or not self.name.get().strip():
            raise ValueError("需要波形名及至少一个点")
        x,y=zip(*self.points)
        return Signal(self.name.get().strip(),list(x),list(y))

    def apply(self):
        try:
            sig=self.signal()
            i=next((i for i,r in enumerate(self.viewer.runs) if r is self.run),None)
            if i is None: raise ValueError("源数据集已关闭")
            if any(s.name==sig.name for s in self.run[1].signals): raise ValueError("轨道名已存在")
            self.viewer.switch(i)
            self.viewer.add_signals([sig])
            self.status.set("已添加 "+sig.name)
        except ValueError as e:
            self.status.set(str(e))

    def export(self):
        p=filedialog.asksaveasfilename(parent=self.win,defaultextension=".pwl",filetypes=[("SPICE PWL","*.pwl")])
        if p:
            try:
                with write_text_atomically(p) as stream:
                    write_pwl(stream,self.signal(),self.unit)
                self.status.set("已导出 "+p)
            except (OSError,ValueError) as e:
                self.status.set(str(e))
