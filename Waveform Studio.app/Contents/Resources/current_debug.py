"""Probe saved branch currents or calculate passive R/C currents from node voltages."""
from bisect import bisect_left,bisect_right
import csv
import math
import re
import tkinter as tk
from tkinter import filedialog,ttk
from analysis_tools import TIME_SCALE,sample
from design_rc import extract
from monitors import interval_stats
from netlist_probe import norm
from workspace_io import write_text_atomically


def currents(graph,data,target,t0,t1=None):
    if data.unit not in TIME_SCALE:
        raise ValueError("电流调试需要时域波形")
    if not (data.start<=t0<=data.end) or (t1 is not None and not t0<t1<=data.end):
        raise ValueError("查看时刻或平均区间超出数据范围")
    voltages={}
    measured={}
    for sig in data.signals:
        if sig.kind!="analog": continue
        i=re.fullmatch(r"i\(([^)]+)\)",sig.name,re.I)
        if i:
            measured.setdefault(norm(i[1]),[]).append(sig)
        else:
            for net in graph.match(sig.name):
                voltages.setdefault(net,[]).append(sig)
    branches,issues,_=extract(graph)
    passive={norm(b.name):b for b in branches}
    zero={("0",)}
    def voltage(net,op):
        if net in zero: return 0.
        matches=voltages.get(net,[])
        if len(matches)!=1:
            raise ValueError("缺节点电压或匹配不唯一 "+"/".join(net))
        sig=matches[0]
        if t0<sig.time[0] or (t1 if t1 is not None else t0)>sig.time[-1]:
            raise ValueError("电压采样区间不足")
        if op=="value":
            v=sample(sig,t0) if t1 is None else interval_stats(sig,(t0,t1))[2]
        elif t1 is not None:
            v=(sample(sig,t1)-sample(sig,t0))/((t1-t0)*TIME_SCALE[data.unit])
        else:
            i=bisect_right(sig.time,t0)-1
            if i<0 or len(sig.time)<2: raise ValueError("缺少求导区间")
            if bisect_left(sig.time,t0)<i and sig.time[i]==t0: raise ValueError("电压跳变时瞬时电容电流未定义")
            i=min(i,len(sig.time)-2)
            dt=sig.time[i+1]-sig.time[i]
            if dt<=0: raise ValueError("重合坐标处电流未定义")
            v=(sig.values[i+1]-sig.values[i])/(dt*TIME_SCALE[data.unit])
        if v is None or not math.isfinite(v): raise ValueError("电压含未知值")
        return v
    rows=[]
    for path,dev,pin,source in graph.links.get(target,[]):
        scope=graph.scopes[path]
        name="/".join((*path,dev))
        devices=[d for d in scope.cell.devices if d.name==dev]
        if len(devices)!=1 or not devices[0].pins:
            continue
        device=devices[0]
        try:
            lookup=measured.get(norm(name),[])
            b=passive.get(norm(name))
            if len(device.nodes)!=2:
                raise ValueError("需要该器件各端口的电流")
            sign=1 if pin==device.pins[0] else -1
            if len(lookup)==1:
                sig=lookup[0]
                if t0<sig.time[0] or (t1 if t1 is not None else t0)>sig.time[-1]:
                    raise ValueError("电流采样区间不足")
                y=sample(sig,t0) if t1 is None else interval_stats(sig,(t0,t1))[2]
                method="保存的支路电流"
            elif b is not None:
                if b.kind=="R":
                    if b.value==0: raise ValueError("零欧支路需要保存电流")
                    y=(voltage(b.a,"value")-voltage(b.b,"value"))/b.value
                else:
                    y=b.value*(voltage(b.a,"dvdt")-voltage(b.b,"dvdt"))
                method="节点电压与"+b.kind
            else:
                raise ValueError("缺少保存的支路电流")
            if y is None or not math.isfinite(y): raise ValueError("电流含未知值")
            rows.append((name,pin,y*sign,method))
        except ValueError as exc:
            rows.append((name,pin,None,str(exc)))
    return rows


def open_debug(explorer):
    if explorer.current_local is None:
        explorer.message.set("先在网表浏览器选择一个节点")
        return
    v=explorer.viewer
    _,net=explorer.graph.scopes[explorer.path].nets[explorer.current_local]
    ds=v.data
    win=tk.Toplevel(explorer.win)
    win.title("节点电流 · "+"/".join(net))
    frame=ttk.Frame(win,padding=8)
    frame.pack(fill="both",expand=True)
    bar=ttk.Frame(frame)
    bar.pack(fill="x")
    mode=tk.StringVar(win,"单点")
    ttk.Combobox(bar,textvariable=mode,values=("单点","区间平均"),state="readonly",width=8).pack(side="left")
    fields=[]
    for label,x in zip(("起点","终点"),(v.cursors[0] if v.cursors[0] is not None else v.left,
                                 v.cursors[1] if v.cursors[1] is not None else v.right)):
        ttk.Label(bar,text=label+" ("+ds.unit+")").pack(side="left")
        field=tk.StringVar(win,f"{x:.12g}")
        ttk.Entry(bar,textvariable=field,width=12).pack(side="left")
        fields.append(field)
    table=ttk.Treeview(frame,columns=("dev","pin","amp","source"),show="headings")
    heads=("支路","端口","流出节点的电流 (A)","数据来源")
    for col,title in zip(table["columns"],heads):table.heading(col,text=title)
    table.pack(expand=True,fill="both",pady=6)
    status=tk.StringVar(win)
    ttk.Label(frame,textvariable=status).pack(anchor="w")
    rows=[]
    def run():
        table.delete(*table.get_children())
        rows.clear()
        try:
            a=float(fields[0].get())
            b=float(fields[1].get()) if mode.get()=="区间平均" else None
            rows.extend(currents(explorer.graph,ds,net,a,b))
            for name,pin,val,src in rows:
                table.insert("","end",values=(name,pin,"—" if val is None else f"{val:.9g}",src))
            covered=[v for _,_,v,_ in rows if v is not None]
            complete=len(covered)==len(rows) and bool(rows)
            status.set(f"支路覆盖 {len(covered)}/{len(rows)}；"+("节点净流出" if complete else "已知支路合计")+f" {sum(covered):.9g} A")
        except (ValueError,ArithmeticError) as e:
            status.set(str(e))
    def save():
        if not rows:return
        p=filedialog.asksaveasfilename(parent=win,defaultextension=".csv",filetypes=[("CSV","*.csv")])
        if p:
            try:
                with write_text_atomically(p) as out:
                    writer=csv.writer(out)
                    writer.writerow(heads)
                    writer.writerows(rows)
            except OSError as e:status.set(str(e))
    ttk.Button(bar,text="查看",command=run).pack(side="left")
    ttk.Button(bar,text="导出",command=save).pack(side="left")
    run()
    return win


def source_view(explorer, *, location=None):
    graph=explorer.graph
    win=tk.Toplevel(explorer.win)
    win.title("网表源文件")
    win.geometry("820x500")
    bar=ttk.Frame(win,padding=5)
    bar.pack(fill="x")
    paths=sorted({p for files in graph.source_files.values() for p in files})
    chosen=ttk.Combobox(bar,values=paths,state="readonly",width=45)
    chosen.pack(side="left",fill="x",expand=True)
    query=tk.StringVar(win)
    search=ttk.Entry(bar,textvariable=query,width=18)
    search.pack(side="left",padx=4)
    text=tk.Text(win,wrap="none",font="TkFixedFont",state="disabled")
    text.pack(fill="both",expand=True)
    text.tag_configure("mark",background="#ffe5a0",foreground="#202020")
    def highlight(start,end):
        text.tag_remove("mark","1.0","end")
        text.tag_add("mark",start,end)
        text.see(start)
    def load(event=None,line=None):
        from pathlib import Path
        try: content=Path(chosen.get()).read_text(encoding="utf-8-sig",errors="replace")
        except OSError as e:content=str(e)
        text.configure(state="normal")
        text.delete("1.0","end");text.insert("1.0",content);text.configure(state="disabled")
        if line:highlight(f"{line}.0",f"{line}.end")
    def find(event=None):
        word=query.get()
        if word:
            sel=text.tag_ranges("mark")
            pos=text.search(word,sel[-1] if sel else "1.0",nocase=True)
            if pos: highlight(pos,f"{pos}+{len(word)}c")
    chosen.bind("<<ComboboxSelected>>",load)
    search.bind("<Return>",find)
    ttk.Button(bar,text="查找下一个",command=find).pack(side="left")
    line=None
    file=graph.origin
    selected=explorer.devices.selection()
    if location is not None:
        file,line=location
    elif selected:
        position=explorer.devices.item(selected[0],"values")[-1]
        name,sep,num=position.rpartition(":")
        if sep and num.isdigit() and len(graph.source_files.get(name,[]))==1:
            file=graph.source_files[name][0]
            line=int(num)
    chosen.set(file)
    load(line=line)
    return win
