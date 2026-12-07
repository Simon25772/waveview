"""Paged X/Y table of visible traces with independent sample grids."""
from bisect import bisect_left,bisect_right
import csv
import heapq
from itertools import groupby,islice
import math
import tkinter as tk
from tkinter import filedialog,ttk
from analysis_tools import sample
from workspace_io import write_text_atomically


def coordinates(signals,lo,hi,start=None):
    def segment(axis,a,b):
        for i in range(a,b):
            yield axis[i]
    grids=[]
    for sig in signals:
        left=bisect_right(sig.time,start) if start is not None else bisect_left(sig.time,lo)
        right=bisect_right(sig.time,hi)
        grids.append(segment(sig.time,left,right))
    return (x for x,_ in groupby(heapq.merge(*grids)))


def cell(signal,x,end):
    if not signal.time or x<signal.time[0] or x>end:
        return ""
    if signal.kind=="analog":
        value=sample(signal,x)
        return value if math.isfinite(value) else ""
    return signal.values[bisect_right(signal.time,x)-1]


def open_table(viewer):
    signals=[viewer.data.signals[i] for i in viewer.selected_indices()]
    win=tk.Toplevel(viewer.root)
    win.title("波形数据表 · "+viewer.runs[viewer.current][0])
    win.geometry("900x510")
    if not signals:
        ttk.Label(win,text="请在波形视图中添加信号。",padding=16).pack()
        return win
    ds=viewer.data
    source_run=viewer.runs[viewer.current]
    frame=ttk.Frame(win,padding=8)
    frame.pack(fill="both",expand=True)
    tools=ttk.Frame(frame)
    tools.pack(fill="x")
    bounds=tk.StringVar(win,"所有样本")
    range_picker=ttk.Combobox(tools,textvariable=bounds,values=("所有样本","打开时的可见区间","打开时游标之间"),width=16,state="readonly")
    range_picker.pack(side="left")
    limits=(viewer.left,viewer.right)
    cursor_bounds=tuple(viewer.cursors)
    names=[f"c{i}" for i in range(len(signals)+1)]
    box=ttk.Frame(frame)
    box.pack(fill="both",expand=True,pady=5)
    table=ttk.Treeview(box,columns=names,show="headings",selectmode="extended")
    table.grid(row=0,column=0,sticky="nsew")
    box.columnconfigure(0,weight=1)
    box.rowconfigure(0,weight=1)
    for prop,direction,row,col,sticky in (("y","vertical",0,1,"ns"),("x","horizontal",1,0,"ew")):
        scroll=ttk.Scrollbar(box,orient=direction,command=getattr(table,prop+"view"))
        table.configure(**{prop+"scrollcommand":scroll.set})
        scroll.grid(row=row,column=col,sticky=sticky)
    headings=[f"X ({ds.unit})"]+[s.name for s in signals]
    for n,h in zip(names,headings):
        table.heading(n,text=h)
        table.column(n,anchor="e",width=130,minwidth=75,stretch=False)
    status=tk.StringVar(win)
    ttk.Label(frame,textvariable=status).pack(anchor="w")
    pages=[None]
    times=[]
    def interval():
        if bounds.get()=="打开时的可见区间":
            return limits
        if bounds.get()=="打开时游标之间":
            if None in cursor_bounds:
                raise ValueError("请先设置 A、B 游标再打开数据表")
            return sorted(cursor_bounds)
        return ds.start,ds.end
    def rows(x):
        return [x]+[cell(s,x,ds.end) for s in signals]
    def show():
        table.delete(*table.get_children())
        times.clear()
        try:
            times.extend(islice(coordinates(signals,*interval(),pages[-1]),201))
        except ValueError as exc:
            status.set(str(exc))
            return
        for i,x in enumerate(times[:200]):
            table.insert("","end",iid=str(i),values=[format(v,".10g") if isinstance(v,float) else v for v in rows(x)])
        prev.configure(state="normal" if len(pages)>1 else "disabled")
        nxt.configure(state="normal" if len(times)>200 else "disabled")
        status.set(f"第 {len(pages)} 页，显示 {min(len(times),200)} 个横轴位置")
    def change(delta):
        if delta>0 and len(times)>200:
            pages.append(times[199])
        elif delta<0 and len(pages)>1:
            pages.pop()
        show()
    def reset(event=None):
        pages[:]=[None]
        show()
    def cursor(event=None):
        selected=table.selection()
        if selected and any(r is source_run for r in viewer.runs):
            i=next(i for i,r in enumerate(viewer.runs) if r is source_run)
            if viewer.current!=i:
                viewer.switch(i)
            x=times[int(selected[0])]
            viewer.cursors[viewer.active_cursor.get()]=x
            viewer.draw_cursors()
    def copy(event=None):
        sel=table.selection()
        if sel:
            win.clipboard_clear()
            win.clipboard_append("\n".join("\t".join(str(x) for x in rows(times[int(i)])) for i in sel))
        return "break"
    def export():
        out=filedialog.asksaveasfilename(parent=win,defaultextension=".csv",filetypes=[("CSV","*.csv")])
        if out:
            try:
                lo,hi=interval()
                with write_text_atomically(out,encoding="utf-8-sig") as stream:
                    writer=csv.writer(stream)
                    writer.writerow(headings)
                    for x in coordinates(signals,lo,hi):
                        writer.writerow(rows(x))
            except (OSError,ValueError) as exc:
                status.set(str(exc))
    prev=ttk.Button(tools,text="上一页",command=lambda:change(-1))
    nxt=ttk.Button(tools,text="下一页",command=lambda:change(1))
    for b in (prev,nxt,ttk.Button(tools,text="定位活动游标",command=cursor),
              ttk.Button(tools,text="复制所选行",command=copy),ttk.Button(tools,text="导出整个区间…",command=export)):
        b.pack(side="left",padx=2)
    table.bind("<Double-Button-1>",cursor)
    table.bind("<Command-c>" if table.tk.call("tk","windowingsystem")=="aqua" else "<Control-c>",copy)
    range_picker.bind("<<ComboboxSelected>>",reset)
    show()
    return win
