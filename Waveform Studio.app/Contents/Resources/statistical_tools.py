"""Matched Monte Carlo / sweep parameter regression, pair and normal Q-Q plots."""
import csv
import math
import statistics
import tkinter as tk
from tkinter import ttk,filedialog
from analysis_tools import measure
from workspace_io import write_text_atomically

NORMALIZE=("原始斜率","均值 P/M","|均值 P/M|","均值 P","1/均值 M")
STATS=("加权平均值","有效值 RMS","最小值","最大值","峰峰值")
MODES=("表格 · 按横轴匹配","表格 · 按行号匹配","扫描参数 · 每运行测量")
VIEWS=("Pareto","成对散点","正态 Q-Q","平行坐标")


def table_columns(response,parameters,y_index,indices,ordinal=False):
    y=response.signals[y_index]
    if y.kind!="analog" or any(parameters.signals[i].kind!="analog" for i in indices):
        raise ValueError("回归分析需要数值列。")
    if not ordinal and response.unit!=parameters.unit:
        raise ValueError("两张表的横轴单位不同。仅在已确认行号对应时选择按行号匹配。")
    ids=list(range(1,len(y.time)+1)) if ordinal else list(y.time)
    if not ordinal and len(set(ids))!=len(ids):
        raise ValueError("响应表横坐标重复，无法唯一匹配。")
    columns=[]
    for index in indices:
        s=parameters.signals[index]
        if ordinal:
            if len(s.values)!=len(y.values):raise ValueError("按行号匹配需要两列等长。")
            values=list(s.values)
        else:
            if len(set(s.time))!=len(s.time):raise ValueError(f"{s.name} 的横坐标不唯一。")
            mapping=dict(zip(s.time,s.values));values=[mapping.get(k,math.nan) for k in ids]
        columns.append((s.name,values))
    return ids,list(y.values),columns


def sweep_columns(runs,signal_name,metric,names):
    keys=[];responses=[];columns=[(n,[]) for n in names]
    for i,(label,data,*_) in enumerate(runs,1):
        params=data.sweep_parameters
        if not params:continue
        matches=[s for s in data.signals if s.name==signal_name and s.kind=="analog"]
        val=math.nan
        if len(matches)==1:
            try:
                val=next(v for k,v,u in measure(matches[0],(data.start,data.end),data.unit) if k==metric)
                if val is None:val=math.nan
            except (ValueError,ArithmeticError):pass
        keys.append(f"{i} · {label}");responses.append(val)
        for name,col in columns:col.append(params.get(name,math.nan))
    if not keys:raise ValueError("没有带数值扫描参数的运行。")
    return keys,responses,columns


def regress(x,y,normalization):
    pairs=[(a,b) for a,b in zip(x,y) if math.isfinite(a) and math.isfinite(b)]
    n=len(pairs)
    if n<2:return n,None,None,None,None,None
    xs,ys=zip(*pairs)
    avgx,avgy=statistics.fmean(xs),statistics.fmean(ys)
    dx=[v-avgx for v in xs];dy=[v-avgy for v in ys]
    sx,sy=max(map(abs,dx)),max(map(abs,dy))
    if sx==0:return n,None,None,None,None,None
    if sy==0:
        beta=0.;r=r2=adjusted=None
    else:
        a=[v/sx for v in dx];b=[v/sy for v in dy]
        xx=math.fsum(v*v for v in a);yy=math.fsum(v*v for v in b)
        xy=math.fsum(u*v for u,v in zip(a,b))
        beta=xy/xx*(sy/sx)
        r=max(-1.,min(1.,xy/math.sqrt(xx*yy)));r2=r*r
        adjusted=1-(1-r2)*(n-1)/(n-2) if n>2 else None
    if normalization==NORMALIZE[0]:sens=beta
    elif normalization==NORMALIZE[3]:sens=beta*avgx
    elif avgy==0:sens=None
    elif normalization==NORMALIZE[4]:sens=beta/avgy
    elif normalization==NORMALIZE[2]:sens=beta*abs(avgx/avgy)
    else:sens=beta*avgx/avgy
    return n,beta,r,r2,adjusted,sens


def qq(y):
    vals=sorted(v for v in y if math.isfinite(v))
    if len(vals)<2:raise ValueError("正态 Q-Q 图至少需要两个有限的响应样本。")
    normal=statistics.NormalDist()
    return [(normal.inv_cdf((i+.5)/len(vals)),v) for i,v in enumerate(vals)]


def _range(values):
    valid=[v for v in values if math.isfinite(v)]
    if not valid:return (0.,1.)
    a,b=min(valid),max(valid)
    if a==b:
        m=max(abs(a)*.05,.5);return a-m,b+m
    return a,b


def open_statistics(viewer):
    win=tk.Toplevel(viewer.root);win.title("扫描与蒙特卡洛统计")
    win.geometry("1100x760");win.minsize(810,550)
    main=ttk.Frame(win,padding=8);main.pack(fill="both",expand=True)
    toolbar=ttk.Frame(main);toolbar.pack(fill="x")
    runs=viewer.runs.copy()
    labels=[f"{i+1} · {run[0]}" for i,run in enumerate(runs)]
    def box(master,title,values,width):
        ttk.Label(master,text=title).pack(side="left",padx=(4,1))
        widget=ttk.Combobox(master,state="readonly",values=values,width=width)
        if values:widget.current(0)
        widget.pack(side="left",padx=2)
        return widget
    mode=box(toolbar,"匹配",MODES,21)
    response=box(toolbar,"响应数据",labels,21);response.current(viewer.current)
    parameters=box(toolbar,"参数数据",labels,21);parameters.current(viewer.current)
    options=ttk.Frame(main);options.pack(fill="x",pady=5)
    outcome=box(options,"响应列",[],24)
    statistic=box(options,"扫描测量",STATS,12)
    normalization=box(options,"灵敏度归一化",NORMALIZE,13)
    sortby=box(options,"排序",("R","R²","灵敏度"),10)
    side=ttk.Panedwindow(main,orient="horizontal")
    side.pack(fill="both",expand=True)
    left=ttk.Frame(side);right=ttk.Frame(side);side.add(left,weight=1);side.add(right,weight=5)
    ttk.Label(left,text="输入参数（可多选）").pack(anchor="w")
    selection=tk.Listbox(left,selectmode="extended",exportselection=False,width=20)
    selection.pack(fill="both",expand=True)
    book=ttk.Notebook(right);book.pack(fill="both",expand=True)
    canvases=[]
    for label in VIEWS:
        p=ttk.Frame(book);book.add(p,text=label)
        c=tk.Canvas(p,bg="#13202c",highlightthickness=0);c.pack(fill="both",expand=True);canvases.append(c)
    report=ttk.Frame(book);book.add(report,text="回归结果")
    columns=("参数","配对数","斜率","R","R²","调整 R²","灵敏度")
    table=ttk.Treeview(report,columns=columns,show="headings")
    for col in columns:
        table.heading(col,text=col);table.column(col,width=95 if col=="参数" else 75,anchor="w")
    table.pack(fill="both",expand=True)
    foot=ttk.Frame(main);foot.pack(fill="x",pady=4)
    status=tk.StringVar(win);ttk.Label(main,textvariable=status,wraplength=1000).pack(fill="x")
    state={}
    def reset(event=None):
        ydata=runs[response.current()][1]
        indices=[i for i,s in enumerate(ydata.signals) if s.kind=="analog"]
        state["yindices"]=indices
        outcome.configure(values=[f"{i+1} · {ydata.signals[i].name}" for i in indices])
        if indices:outcome.current(0)
        else:outcome.set("")
        reset_inputs()
    def reset_inputs(event=None):
        use_sweep=mode.current()==2
        parameters.configure(state="disabled" if use_sweep else "readonly")
        statistic.configure(state="readonly" if use_sweep else "disabled")
        selection.delete(0,"end")
        if use_sweep:
            source=sorted({k for _,d,*_ in runs for k in d.sweep_parameters})
            state["xkeys"]=source
            for i,k in enumerate(source):
                selection.insert("end",k);selection.selection_set(i)
        else:
            xdata=runs[parameters.current()][1]
            xindex=[i for i,s in enumerate(xdata.signals) if s.kind=="analog"]
            state["xkeys"]=xindex
            for j,i in enumerate(xindex):
                selection.insert("end",xdata.signals[i].name)
                if (parameters.current()!=response.current() or not state["yindices"] or
                    i!=state["yindices"][outcome.current()]):selection.selection_set(j)
        state.pop("result",None)
        table.delete(*table.get_children());draw()
        status.set("选择响应与输入参数后运行分析。")
    def calculate():
        try:
            if outcome.current()<0:raise ValueError("响应数据没有数值列。")
            i=state["yindices"][outcome.current()]
            ydata=runs[response.current()][1];name=ydata.signals[i].name
            keys=[state["xkeys"][j] for j in selection.curselection()]
            if mode.current()==2:
                ids,y,cols=sweep_columns(runs,name,statistic.get(),keys)
            else:
                ids,y,cols=table_columns(ydata,runs[parameters.current()][1],i,keys,mode.current()==1)
            points=qq(y)
            rows=[(label,*regress(vals,y,normalization.get())) for label,vals in cols]
            column=(3,4,6)[sortby.current()]
            rows.sort(key=lambda row:-(abs(row[column]) if row[column] is not None else -1))
            state["result"]=(ids,y,cols,rows,points,name,column)
            table.delete(*table.get_children())
            for row in rows:table.insert("","end",values=["—" if v is None else f"{v:.8g}" if isinstance(v,float) else v for v in row])
            status.set(f"{len(y)} 行响应 · {len(points)} 个有限值 · {len(rows)} 个参数。回归按列成对排除未知值；散点矩阵和平行坐标展示前四个已选择参数。")
            draw()
        except (ValueError,ArithmeticError) as exc:
            state.pop("result",None);table.delete(*table.get_children());status.set(str(exc));draw()
    def draw(event=None):
        i=book.index("current")
        if i>=len(canvases):return
        c=canvases[i];c.delete("all")
        if "result" not in state:return
        ids,y,cols,rows,points,name,column=state["result"]
        w=max(260,c.winfo_width());h=max(150,c.winfo_height())
        text="#cee0ed";grid="#415466";accent="#66d6ba"
        if i==0:
            finite=[r for r in rows if r[column] is not None][:25]
            if not finite:
                c.create_text(w/2,h/2,text="没有可排序的有效回归结果。",fill=text);return
            maximum=max(abs(row[column]) for row in finite) or 1
            gap=(h-56)/len(finite);mid=155+(w-220)/2
            c.create_text(8,9,anchor="nw",text=f"按 |{sortby.get()}| 排序 · 前 {len(finite)} 项",fill=text)
            c.create_line(mid,32,mid,h-12,fill=grid)
            for j,row in enumerate(finite):
                yy=34+(j+.5)*gap;v=row[column];end=mid+(w-220)/2*v/maximum
                c.create_text(3,yy,anchor="w",text=row[0][:20],fill=text)
                c.create_rectangle(min(mid,end),yy-gap*.3,max(mid,end),yy+gap*.3,
                                   fill=accent if v>=0 else "#f2a96c",outline="")
                c.create_text(w-3,yy,anchor="e",text=f"{v:.3g}",fill=text)
            return
        variables=[(name,y),*cols[:4]]
        ranges=[_range(v) for _,v in variables]
        if i==1:
            n=len(variables);left,top=53,32;wx=(w-left-10)/n;hy=(h-top-20)/n
            for row,(yl,yvals) in enumerate(variables):
                for col,(xl,xvals) in enumerate(variables):
                    x0=left+col*wx;y0=top+row*hy
                    c.create_rectangle(x0,y0,x0+wx,y0+hy,outline=grid)
                    if row==col:
                        c.create_text(x0+wx/2,y0+hy/2,text=xl,width=wx-5,fill=text);continue
                    xr=ranges[col];yr=ranges[row]
                    sample_points=[(a,b) for a,b in zip(xvals,yvals) if math.isfinite(a) and math.isfinite(b)]
                    for a,b in sample_points[::max(1,math.ceil(len(sample_points)/300))]:
                        xx=x0+3+(wx-6)*(a-xr[0])/(xr[1]-xr[0]);yy=y0+hy-3-(hy-6)*(b-yr[0])/(yr[1]-yr[0])
                        c.create_oval(xx-1.3,yy-1.3,xx+1.3,yy+1.3,fill=accent,outline="")
            c.create_text(8,4,anchor="nw",text="列为 X，行为 Y · 每格最多抽取 300 点",fill=text)
        elif i==2:
            xr=_range([p[0] for p in points])
            yy=[v for _,v in points]
            mean=statistics.fmean(yy);sd=statistics.stdev(yy)
            yr=_range([*yy,mean+sd*xr[0],mean+sd*xr[1]])
            def loc(a,b):
                return 65+(w-110)*(a-xr[0])/(xr[1]-xr[0]),h-42-(h-82)*(b-yr[0])/(yr[1]-yr[0])
            c.create_rectangle(65,40,w-45,h-42,outline=grid)
            c.create_line(*loc(xr[0],mean+sd*xr[0]),*loc(xr[1],mean+sd*xr[1]),fill="#f2ae72",width=2)
            for a,b in points[::max(1,math.ceil(len(points)/650))]:
                x0,y0=loc(a,b);c.create_oval(x0-2,y0-2,x0+2,y0+2,fill=accent,outline="")
            c.create_text(8,10,anchor="w",text=f"{name} 的样本分位 · 参考线为样本均值 + 标准差 × Z",fill=text)
            c.create_text(w/2,h-15,text=f"标准正态理论分位 Z（{xr[0]:.3g} 至 {xr[1]:.3g}）",fill=text)
            c.create_text(62,40,anchor="e",text=f"{yr[1]:.4g}",fill=text)
            c.create_text(62,h-42,anchor="e",text=f"{yr[0]:.4g}",fill=text)
        else:
            n=len(variables)
            if n<2:
                c.create_text(w/2,h/2,text="请至少选择一个输入参数。",fill=text);return
            def loc(k,v):
                low,high=ranges[k]
                return 55+k*(w-110)/(n-1),h-44-(h-84)*(v-low)/(high-low)
            for row in range(0,len(ids),max(1,math.ceil(len(ids)/300))):
                line=[]
                for k,(_,vals) in enumerate(variables):
                    if math.isfinite(vals[row]):line.extend(loc(k,vals[row]))
                    else:
                        if len(line)>=4:c.create_line(*line,fill="#3b887e")
                        line=[]
                if len(line)>=4:c.create_line(*line,fill="#3b887e")
            for k,(label,_) in enumerate(variables):
                low,high=ranges[k];xx,_=loc(k,low)
                c.create_line(xx,40,xx,h-44,fill=text)
                c.create_text(xx,23,text=f"{label[:15]}\n{high:.4g}",fill=text)
                c.create_text(xx,h-27,text=f"{low:.4g}",fill=text)
    def export():
        calculate()
        if "result" not in state:return
        path=filedialog.asksaveasfilename(parent=win,defaultextension=".csv",filetypes=[("CSV","*.csv")])
        if not path:return
        try:
            ids,y,cols,rows,points,name,column=state["result"]
            with write_text_atomically(path,encoding="utf-8-sig") as out:
                wr=csv.writer(out);wr.writerow(["模式",mode.get(),"灵敏度归一化",normalization.get(),"响应",name])
                wr.writerow(columns);wr.writerows(rows)
                wr.writerow(["匹配行",name,*(k for k,_ in cols)])
                for j,key in enumerate(ids):
                    wr.writerow([key,*[v if math.isfinite(v) else "" for v in [y[j],*(a[j] for _,a in cols)]]])
                wr.writerow(["标准正态分位","响应样本分位"]);wr.writerows(points)
        except OSError as exc:status.set(str(exc))
    mode.bind("<<ComboboxSelected>>",reset);response.bind("<<ComboboxSelected>>",reset)
    outcome.bind("<<ComboboxSelected>>",reset_inputs);parameters.bind("<<ComboboxSelected>>",reset_inputs)
    for c in canvases:c.bind("<Configure>",draw)
    book.bind("<<NotebookTabChanged>>",draw)
    ttk.Button(foot,text="运行统计分析",command=calculate).pack(side="left",padx=3)
    ttk.Button(foot,text="导出统计 CSV…",command=export).pack(side="left",padx=3)
    reset()
    return win
