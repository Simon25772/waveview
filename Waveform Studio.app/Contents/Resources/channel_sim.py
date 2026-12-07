"""Single-ended transient channel testbenches with loaded RC stages and SPICE interchange."""
from bisect import bisect_right
from dataclasses import asdict, dataclass, field
import json
import math
from pathlib import Path
import tkinter as tk
from tkinter import ttk, filedialog

from workspace_io import write_text_atomically


@dataclass
class Stage:
    name: str
    resistance: float
    capacitance_pf: float


@dataclass
class Bench:
    rate_gbps: float = 2.
    samples_per_ui: int = 64
    source_ohm: float = 50.
    load_ohm: float = 1000.
    low: float = 0.
    high: float = 1.
    edge_ui: float = .125
    pattern: str = 'PRBS7'
    bit_count: int = 128
    stages: list = field(default_factory=lambda: [Stage('TxPkg', 4., .5), Stage('PCB', 25., 2.), Stage('RxPkg', 4., .5)])

    def validate(self):
        fields = (self.rate_gbps, self.source_ohm, self.load_ohm, self.low, self.high, self.edge_ui)
        if any(type(x) not in (int, float) or not math.isfinite(x) for x in fields):
            raise ValueError('激励及阻抗须为有限数值')
        if min(self.rate_gbps, self.source_ohm, self.load_ohm) <= 0 or not 0 < self.edge_ui <= 1 or self.low >= self.high:
            raise ValueError('请检查速率、阻抗、电平及边沿时间（0 至 1 UI）')
        if type(self.samples_per_ui) is not int or not 4 <= self.samples_per_ui <= 1024:
            raise ValueError('每 UI 采样数须在 4 至 1024 之间')
        if type(self.bit_count) is not int or not 2 <= self.bit_count <= 65536:
            raise ValueError('码长须在 2 至 65536 之间')
        if not 1 <= len(self.stages) <= 32 or self.bit_count * self.samples_per_ui * (len(self.stages)+1) > 4000000:
            raise ValueError('需要 1 至 32 级，最多 400 万个节点采样')
        if any(not isinstance(s.name,str) or not s.name.strip() or len(s.name)>100 or
               type(s.resistance) not in (int,float) or type(s.capacitance_pf) not in (int,float) or
               not math.isfinite(s.resistance) or not math.isfinite(s.capacitance_pf) or
               s.resistance <= 0 or s.capacitance_pf < 0 for s in self.stages):
            raise ValueError('每级需要名称、正串联电阻和非负对地电容')
        if len({s.name for s in self.stages}) != len(self.stages):
            raise ValueError('通道级名称须唯一')
        if self.pattern not in ('PRBS7','PRBS15') and (not self.pattern or set(self.pattern)-{'0','1'}):
            raise ValueError('激励支持 PRBS7、PRBS15，或循环的 01 序列')

    def stimulus(self):
        self.validate()
        if self.pattern.startswith('PRBS'):
            width=int(self.pattern[4:])
            state=mask=(1<<width)-1
            bits=[]
            for _ in range(self.bit_count):
                bits.append((state>>(width-1))&1)
                feedback=((state>>(width-1)) ^ (state>>(width-2))) & 1
                state=((state<<1)&mask)|feedback
        else:
            bits=[int(self.pattern[i%len(self.pattern)]) for i in range(self.bit_count)]
        ui=1e-9/self.rate_gbps
        times,values=[0.],[self.high if bits[0] else self.low]
        for i in range(1,len(bits)):
            if bits[i]!=bits[i-1]:
                if times[-1] < i*ui:
                    times.append(i*ui)
                    values.append(values[-1])
                times.append((i+self.edge_ui)*ui)
                values.append(self.high if bits[i] else self.low)
        if times[-1]<len(bits)*ui:
            times.append(len(bits)*ui)
            values.append(values[-1])
        return ui,times,values

    def simulate(self):
        from waveview import Signal, Dataset
        ui,edges,levels=self.stimulus()
        grid=sorted(set([(i/self.samples_per_ui)*ui for i in range(self.bit_count*self.samples_per_ui+1)] + edges))
        # The driver resistor and the first series element have no load at their junction.
        series=[self.source_ohm+self.stages[0].resistance]+[s.resistance for s in self.stages[1:]]
        conductance=[1/r for r in series]+[1/self.load_ohm]
        n=len(series)
        dc_current=levels[0]/(sum(series)+self.load_ohm)
        prev=[]
        running=levels[0]
        for r in series:
            running-=r*dc_current
            prev.append(running)
        stage_values=[[v] for v in prev]
        drive=[levels[0]]
        for left,right in zip(grid,grid[1:]):
            j=bisect_right(edges,right)-1
            voltage=levels[j]
            if j+1<len(edges):
                voltage+=(levels[j+1]-levels[j])*(right-edges[j])/(edges[j+1]-edges[j])
            # Trapezoidal nodal integration of C dV/dt + G V = source.
            diagonal=[]
            rhs=[]
            for i,s in enumerate(self.stages):
                a,b=conductance[i:i+2]
                cap=2e-12*s.capacitance_pf/(right-left)
                diagonal.append(cap+a+b)
                v=(cap-a-b)*prev[i]
                v+=a*prev[i-1] if i else a*(drive[-1]+voltage)
                if i+1<n:v+=b*prev[i+1]
                if i:
                    ratio=a/diagonal[i-1]
                    diagonal[i]-=ratio*a
                    v+=ratio*rhs[i-1]
                rhs.append(v)
            prev=rhs
            for i in reversed(range(n)):
                if i+1<n:prev[i]+=conductance[i+1]*prev[i+1]
                prev[i]/=diagonal[i]
                stage_values[i].append(prev[i])
            drive.append(voltage)
        traces=[Signal('Input',grid,drive)]
        traces.extend(Signal(f'{i+1} · {stage.name}',grid,y) for i,(stage,y) in enumerate(zip(self.stages,stage_values)))
        return Dataset(traces,0.,grid[-1],'s')

    def netlist(self):
        ui,t,y=self.stimulus()
        lines=['* Waveform Studio single-ended channel','.option post=2 numdgt=12 measdgt=10 accurate=1',f'.option delmax={ui/self.samples_per_ui:.15g}',
               'VIN input 0 PWL(']+[f'+ {a:.15g} {b:.15g}' for a,b in zip(t,y)]+['+ )',f'Rsource input drv {self.source_ohm:.15g}']
        last='drv'
        for i,s in enumerate(self.stages,1):
            node=f'n{i}'
            lines.append(f'R{i} {last} {node} {s.resistance:.15g}')
            if s.capacitance_pf:
                lines.append(f'C{i} {node} 0 {s.capacitance_pf:.15g}p')
            last=node
        lines+= [f'Rload {last} 0 {self.load_ohm:.15g}',
                 f'.tran {ui/self.samples_per_ui:.15g} {t[-1]:.15g}',
                 '.probe tran v(input) '+' '.join(f'v(n{i+1})' for i in range(len(self.stages))),'.end']
        return '\n'.join(lines)+'\n'

    def save(self,path):
        self.validate()
        with write_text_atomically(path) as fp:
            json.dump(dict(version=1,bench=asdict(self)),fp,ensure_ascii=False,indent=2)

    @classmethod
    def load(cls,path):
        try:
            doc=json.loads(Path(path).read_text(encoding='utf-8'))
            if doc['version']!=1:raise ValueError('不支持此版本的通道设置')
            fields=doc['bench']
            obj=cls(**dict(fields,stages=[Stage(**s) for s in fields['stages']]))
            obj.validate()
            return obj
        except (AttributeError,KeyError,TypeError) as exc:
            raise ValueError('通道设置格式无效') from exc


class ChannelWindow:
    def __init__(self,viewer):
        self.viewer=viewer
        self.window=win=tk.Toplevel(viewer.root)
        win.title('通道仿真分析 · 单端 RC')
        main=ttk.Frame(win,padding=10)
        main.pack(fill='both',expand=True)
        bar=ttk.Frame(main)
        bar.pack(fill='x')
        for label,cmd in [('打开设置…',self.open),('保存设置…',self.save),('查看网表',self.preview),
                          ('导出 SPICE…',self.export),('运行',self.run),('运行并看眼图',lambda:self.run(True)),
                          ('双端口角点作业…',self.network_jobs)]:
            ttk.Button(bar,text=label,command=cmd).pack(side='left')
        fields=ttk.LabelFrame(main,text='激励与终端',padding=6)
        fields.pack(fill='x',pady=6)
        self.variables={}
        descriptors=[('速率 (Gb/s)','rate_gbps',float),('每 UI 采样数','samples_per_ui',int),
                     ('激励序列','pattern',str),('码长 (UI)','bit_count',int),('源阻抗 (Ω)','source_ohm',float),
                     ('负载 (Ω)','load_ohm',float),('低电平 (V)','low',float),('高电平 (V)','high',float),
                     ('上升 / 下降沿 (UI)','edge_ui',float)]
        for i,(label,key,convert) in enumerate(descriptors):
            row,col=divmod(i,3)
            ttk.Label(fields,text=label).grid(row=row,column=col*2,sticky='w',padx=3,pady=3)
            v=tk.StringVar(win)
            self.variables[key]=(v,convert)
            ttk.Entry(fields,textvariable=v,width=12).grid(row=row,column=col*2+1,sticky='ew',padx=3)
        self.tree=ttk.Treeview(main,columns=('stage','r','c'),show='headings',height=5,selectmode='browse')
        for key,title in zip(self.tree['columns'],('通道级（从驱动端至接收端）','串联 R (Ω)','对地 C (pF)')):
            self.tree.heading(key,text=title)
        self.tree.pack(fill='both',expand=True)
        edits=ttk.Frame(main)
        edits.pack(fill='x',pady=4)
        self.entry=[tk.StringVar(win) for _ in range(3)]
        for v,width in zip(self.entry,(18,10,10)):
            ttk.Entry(edits,textvariable=v,width=width).pack(side='left',padx=2)
        for label,cmd in [('应用',lambda:self.change('edit')),('添加',lambda:self.change('add')),
                          ('删除',lambda:self.change('delete')),('↑',lambda:self.change('up')),('↓',lambda:self.change('down'))]:
            ttk.Button(edits,text=label,width=6,command=cmd).pack(side='left')
        ttk.Button(edits,text='端口连接图…',command=self.wiring).pack(side='left',padx=5)
        self.tree.bind('<<TreeviewSelect>>',self.selected)
        self.note=tk.StringVar(win)
        ttk.Label(main,textvariable=self.note,wraplength=690).pack(anchor='w')
        self.display(Bench())

    def wiring(self):
        from channel_wiring import WiringEditor
        try:
            self.bench()
            return WiringEditor(self)
        except ValueError as exc:
            self.note.set(str(exc))

    def network_jobs(self):
        from channel_jobs import JobsWindow
        try:return JobsWindow(self.viewer,self.bench())
        except ValueError as err:self.note.set(str(err))

    def display(self,bench):
        for key,(v,_) in self.variables.items():v.set(getattr(bench,key))
        self.tree.delete(*self.tree.get_children())
        for s in bench.stages:
            self.tree.insert('','end',values=(s.name,s.resistance,s.capacitance_pf))
        self.tree.selection_set(self.tree.get_children()[0])
        self.selected()

    def selected(self,*_):
        ids=self.tree.selection()
        if ids:
            for v,val in zip(self.entry,self.tree.item(ids[0],'values')):v.set(val)

    def bench(self):
        data={k:fn(v.get().strip()) for k,(v,fn) in self.variables.items()}
        stages=[]
        for item in self.tree.get_children():
            name,r,c=self.tree.item(item,'values')
            stages.append(Stage(name,float(r),float(c)))
        result=Bench(**data,stages=stages)
        result.validate()
        return result

    def change(self,how):
        ids=self.tree.selection()
        if how in ('add','edit'):
            vals=[v.get().strip() for v in self.entry]
            try:
                stage=Stage(vals[0],float(vals[1]),float(vals[2]))
                Bench(stages=[stage]).validate()
            except ValueError as exc:
                self.note.set(str(exc))
                return
            if how=='add':
                item=self.tree.insert('','end',values=vals)
                self.tree.selection_set(item)
            elif ids:self.tree.item(ids[0],values=vals)
        elif ids:
            item=ids[0]
            if how=='delete':self.tree.delete(item)
            else:
                offset=1 if how=='down' else -1
                self.tree.move(item,'',max(0,min(len(self.tree.get_children())-1,self.tree.index(item)+offset)))
        self.note.set('')

    def open(self):
        p=filedialog.askopenfilename(parent=self.window,filetypes=[('通道设置','*.wvchannel'),('所有文件','*')])
        if p:
            try:self.display(Bench.load(p))
            except (ValueError,OSError) as exc:self.note.set(str(exc))

    def save(self):
        p=filedialog.asksaveasfilename(parent=self.window,defaultextension='.wvchannel')
        if p:
            try:self.bench().save(p)
            except (ValueError,OSError) as exc:self.note.set(str(exc))

    def preview(self):
        try:body=self.bench().netlist()
        except ValueError as exc:
            self.note.set(str(exc))
            return
        win=tk.Toplevel(self.window)
        win.title('通道 SPICE 网表')
        text=tk.Text(win,width=72,height=28)
        text.pack(fill='both',expand=True)
        text.insert('1.0',body)
        text.configure(state='disabled')

    def export(self):
        p=filedialog.asksaveasfilename(parent=self.window,defaultextension='.sp')
        if p:
            try:
                body=self.bench().netlist()
                with write_text_atomically(p) as stream:stream.write(body)
                self.note.set(f'已导出 {Path(p).name}')
            except (ValueError,OSError) as exc:self.note.set(str(exc))

    def run(self,eye=False):
        try:
            b=self.bench()
            d=b.simulate()
            self.viewer.load(d,f'通道响应 · {b.rate_gbps:g} Gb/s')
            if eye:
                from special_plots import SpecialPlot,EYE
                plot=SpecialPlot(self.viewer,[d.signals[-1]])
                plot.period.set(str(1e-9/b.rate_gbps))
                plot.mode.set(EYE)
            self.note.set(f'{b.bit_count} UI · {len(b.stages)} 级 · {len(d.signals[0].time)} 个时刻')
            return d
        except (ValueError,ArithmeticError) as exc:self.note.set(str(exc))
