"""Inspect an expanded passive SPICE network and solve grounded Laplacian systems."""
from collections import defaultdict, deque
from dataclasses import dataclass
import csv
import math
import tkinter as tk
from tkinter import filedialog, ttk

from hspice_measure import scalar
from workspace_io import write_text_atomically


@dataclass
class Branch:
    name: str
    kind: str
    a: tuple
    b: tuple
    value: float
    source: str


def _env(values,parent):
    env=dict(parent)
    pending=dict(values)
    while pending:
        before=len(pending)
        for name,expr in list(pending.items()):
            try:
                value=scalar(expr,env)
            except (ValueError,ArithmeticError):
                continue
            env[name]=value
            del pending[name]
        if before==len(pending):
            break
    for name in pending:
        env.pop(name,None)
    return env


def extract(graph):
    branches=[]
    issues=[]
    environments={}
    excluded=0
    for path,scope in graph.scopes.items():
        parent=environments.get(path[:-1],{})
        overrides=graph.instances[path].parameters if path else {}
        known=_env(scope.cell.parameters,parent)
        override_values=_env(overrides,parent)
        for key in overrides:
            if key in override_values:
                known[key]=override_values[key]
            else:
                known.pop(key,None)
        # Re-evaluate local derived parameters with instance overrides in place.
        basis=dict(parent)
        basis.update({k:known[k] for k in overrides if k in known})
        env=_env({k:v for k,v in scope.cell.parameters.items() if k not in overrides},basis)
        environments[path]=env
        for dev in scope.cell.devices:
            if dev.master not in ("R","C") or not dev.pins:
                excluded+=int(bool(dev.pins))
                continue
            label="/".join((*path,dev.name))
            try:
                if not dev.expression:
                    raise ValueError("缺少标称值")
                value=scalar(dev.expression,env)
                mult=scalar(dev.parameters.get("m","1"),env)
                if value<0 or mult<=0:
                    raise ValueError("被动支路参数超出有效范围")
                value=value/mult if dev.master=="R" else value*mult
                if not math.isfinite(value):
                    raise ValueError("非有限支路值")
                a,b=(scope.nets[n.casefold()][1] for n in dev.nodes)
                branches.append(Branch(label,dev.master,a,b,value,dev.source))
            except (ArithmeticError,ValueError) as exc:
                issues.append(f"{label} ({dev.source}) · {exc}")
    return branches,issues,excluded


def reduce_topology(branches,short=None,open_r=None,open_c=None):
    for v in (short,open_r,open_c):
        if v is not None and (not math.isfinite(v) or v<0):
            raise ValueError("约简阈值需要非负有限数值。")
    if short is not None and open_r is not None and short>open_r:
        raise ValueError("短路阈值不可大于开路阈值。")
    roots={}
    def root(k):
        while roots[k]!=k:
            roots[k]=roots[roots[k]]
            k=roots[k]
        return k
    for br in branches:
        roots.setdefault(br.a,br.a);roots.setdefault(br.b,br.b)
        if br.kind=="R" and (br.value==0 or (short is not None and br.value<short)):
            p,q=root(br.a),root(br.b)
            roots[max(p,q)]=min(p,q)
    mapping={k:root(k) for k in roots}
    reduced=[]
    for br in branches:
        a,b=mapping[br.a],mapping[br.b]
        if br.kind=="R" and (br.value==0 or short is not None and br.value<short):
            state="短接"
        elif br.kind=="R" and open_r is not None and br.value>open_r:
            state="断开 R"
        elif br.kind=="C" and (br.value==0 or open_c is not None and br.value<open_c):
            state="断开 C"
        elif a==b:
            state="并入同一节点"
        else:
            state="保留"
        reduced.append((br,a,b,state))
    return mapping,reduced


def _dense(rows,b):
    n=len(rows)
    a=[[row.get(j,0.) for j in range(n)]+[rhs] for row,rhs in zip(rows,b)]
    for i in range(n):
        p=max(range(i,n),key=lambda j:abs(a[j][i]))
        if not abs(a[p][i]):
            raise ValueError("节点系统奇异。")
        a[i],a[p]=a[p],a[i]
        for j in range(i+1,n):
            if not a[j][i]:continue
            alpha=a[j][i]/a[i][i]
            for k in range(i+1,n+1):
                a[j][k]-=alpha*a[i][k]
    x=[0.]*n
    for i in range(n-1,-1,-1):
        x[i]=(a[i][-1]-sum(a[i][k]*x[k] for k in range(i+1,n)))/a[i][i]
    return x


def _pcg(rows,b):
    n=len(rows)
    x=[0.]*n
    r=b.copy()
    inverse_diagonal=[1/row[i] for i,row in enumerate(rows)]
    z=[a*d for a,d in zip(r,inverse_diagonal)]
    p=z.copy()
    dot=lambda a,b: math.fsum(x*y for x,y in zip(a,b))
    rz=dot(r,z)
    target=math.sqrt(dot(b,b))*1e-11
    if rz==0:
        return x
    for _ in range(min(15000,max(200,3*n))):
        Ap=[sum(v*p[j] for j,v in row.items()) for row in rows]
        denom=dot(p,Ap)
        if denom<=0:
            break
        alpha=rz/denom
        x=[a+alpha*d for a,d in zip(x,p)]
        r=[a-alpha*d for a,d in zip(r,Ap)]
        if math.sqrt(dot(r,r))<=target:
            return x
        z=[a*d for a,d in zip(r,inverse_diagonal)]
        next_rz=dot(r,z)
        p=[a+(next_rz/rz)*d for a,d in zip(z,p)]
        rz=next_rz
    raise ValueError("电导/电容矩阵未收敛，请检查极端元件比值或约简网络。")


def solve(mapping,reduced,a,b,mode,freq=None):
    if a not in mapping or b not in mapping or a==b:
        raise ValueError("应选择两个不同且连接到 R/C 元件的原始节点。")
    a,b=mapping[a],mapping[b]
    if mode=="AC" and (freq is None or not math.isfinite(freq) or freq<=0):
        raise ValueError("AC 测试需要正的频率 (Hz)。")
    if a==b:
        if mode=="C":
            raise ValueError("两端已被短接，无法施加测试电压来定义等效电容。")
        return dict(equivalent=0.,drive=None,residual=0.,balance=0.,volts={},flows=[],status="短路")
    edges=[]
    adjacency=defaultdict(set)
    for br,p,q,state in reduced:
        if state!="保留" or (mode!="AC" and br.kind!=mode):
            continue
        weight=1/br.value if br.kind=="R" else br.value
        if br.kind=="C" and mode=="AC":
            weight*=2j*math.pi*freq
        if not math.isfinite(abs(weight)):
            raise ValueError("元件导纳超出数值范围。")
        edges.append((br,p,q,weight))
        adjacency[p].add(q);adjacency[q].add(p)
    reached={a}
    queue=deque([a])
    while queue:
        p=queue.popleft()
        for q in adjacency[p]-reached:
            reached.add(q)
            if q!=b:queue.append(q)
    if b not in reached:
        return dict(equivalent=0. if mode=="C" else math.inf,drive=0.,residual=0.,balance=0.,
                    volts={a:1.,b:0.},flows=[],status="无导通路径")
    edges=[(br,p,q,y) for br,p,q,y in edges if p in reached and q in reached]
    nodes=sorted(reached-{a,b})
    n=len(nodes)
    if mode=="AC" and n>256:
        raise ValueError("复数 AC 求解支持最多 256 个内部节点。请约简网络或使用 DC / 电容模式。")
    idx={v:i for i,v in enumerate(nodes)}
    rows=[defaultdict(float) for _ in nodes]
    rhs=[0.]*n
    scale=max(abs(y) for _,_,_,y in edges)
    for _,p,q,y in edges:
        y/=scale
        for s,t in ((p,q),(q,p)):
            if s in idx:
                i=idx[s];rows[i][i]+=y
                if t in idx:rows[i][idx[t]]-=y
                elif t==a:rhs[i]+=y
    vals=_dense(rows,rhs) if mode=="AC" or n<=80 else _pcg(rows,rhs)
    volts=dict(zip(nodes,vals));volts[a]=1.;volts[b]=0.
    netflow=defaultdict(complex if mode=="AC" else float)
    flows=[]
    for br,p,q,y in edges:
        flow=y*(volts[p]-volts[q])
        netflow[p]+=flow;netflow[q]-=flow
        flows.append((br,p,q,flow))
    drive=netflow[a]
    residual=max((abs(netflow[node]) for node in nodes),default=0.)
    balance=abs(drive+netflow[b])
    if abs(drive)==0 or not math.isfinite(abs(drive)) or max(residual,balance)>abs(drive)*1e-6:
        raise ValueError("节点守恒误差超过端口流量的 10⁻⁶，结果未通过验证。")
    return dict(equivalent=drive if mode=="C" else 1/drive,drive=drive,residual=residual,balance=balance,
                volts=volts,flows=flows,status="已求解")


def _num(value):
    if value is None:return "—"
    if isinstance(value,complex):
        return f"{value.real:.7g} {value.imag:+.7g}j"
    return f"{value:.9g}"


def open_rc(explorer):
    graph=explorer.graph
    branches,issues,excluded=extract(graph)
    win=tk.Toplevel(explorer.win)
    win.title("提取网表 · 被动 RC 网络")
    win.geometry("965x720")
    frm=ttk.Frame(win,padding=8);frm.pack(fill="both",expand=True)
    bar=ttk.Frame(frm);bar.pack(fill="x")
    nodes=sorted({n for br in branches for n in (br.a,br.b)})
    labels=[f"{i+1} · {'/'.join(n)}" for i,n in enumerate(nodes)]
    source=ttk.Combobox(bar,values=labels,state="readonly",width=23)
    sink=ttk.Combobox(bar,values=labels,state="readonly",width=23)
    for label,box in (("端 A（1 V）",source),("端 B（0 V）",sink)):
        ttk.Label(bar,text=label).pack(side="left");box.pack(side="left",padx=(3,7))
    if nodes:
        selected=(graph.scopes[explorer.path].nets[explorer.current_local][1]
                  if explorer.current_local else None)
        source.current(nodes.index(selected) if selected in nodes else next((i for i,n in enumerate(nodes) if n!=("0",)),0))
        sink.current(nodes.index(("0",)) if ("0",) in nodes else (1 if source.current()==0 and len(nodes)>1 else 0))
    mode=ttk.Combobox(bar,values=("R · 直流","C · 纯电容","AC · 混合 RC"),state="readonly",width=13)
    mode.current(0);mode.pack(side="left")
    controls=ttk.Frame(frm);controls.pack(fill="x",pady=4)
    values=[]
    for col,(label,initial) in enumerate((("短接 R < (Ω)",""),("断开 R > (Ω)",""),
                                          ("断开 C < (F)",""),("AC 频率 (Hz)","1meg"))):
        ttk.Label(controls,text=label).grid(row=0,column=2*col)
        field=ttk.Entry(controls,width=9);field.insert(0,initial);field.grid(row=0,column=2*col+1,padx=3)
        values.append(field)
    ttk.Label(frm,text=f"{len(branches)} 条标称 R/C 支路 · 排除 {excluded} 个源或其它元件 · "
              f"{len(issues)} 条未解析 R/C · {len(graph.notes)} 条网表加载提示。两端施加 1 V，其余节点浮置。"
              "R 模式只使用电阻，C 模式只使用电容和明确短接。",wraplength=890).pack(fill="x")
    summary=tk.StringVar(win)
    ttk.Label(frm,textvariable=summary,wraplength=900,padding=(0,6)).pack(fill="x")
    book=ttk.Notebook(frm);book.pack(fill="both",expand=True)
    tables=[]
    for name,columns in (
        ("元件与约简",(("元件",160),("类型",50),("节点 1",120),("节点 2",120),("标称值 (Ω/F)",100),("处理",90),("来源",90))),
        ("节点电压",(("节点",240),("电压 (V)",230))),
        ("支路流量",(("元件",160),("从",130),("到",130),("支路电流 (A) / 电荷 (C)",200)))):
        p=ttk.Frame(book);book.add(p,text=name)
        tree=ttk.Treeview(p,columns=[str(i) for i in range(len(columns))],show="headings")
        for i,(lbl,width) in enumerate(columns):
            tree.heading(str(i),text=lbl);tree.column(str(i),width=width,minwidth=30)
        scroll=ttk.Scrollbar(p,command=tree.yview);scroll.pack(side="right",fill="y")
        tree.configure(yscrollcommand=scroll.set);tree.pack(fill="both",expand=True)
        tables.append(tree)
    graph_page=ttk.Frame(book);book.add(graph_page,text="网络图")
    canvas=tk.Canvas(graph_page,background="#14202d",highlightthickness=0)
    canvas.pack(fill="both",expand=True)
    state={}
    search=tk.StringVar(win)
    foot=ttk.Frame(frm);foot.pack(fill="x",pady=3)
    ttk.Label(foot,text="表格筛选").pack(side="left")
    ttk.Entry(foot,textvariable=search,width=22).pack(side="left",padx=3)
    counts=ttk.Label(foot);counts.pack(side="right")
    def display():
        term=search.get().casefold()
        totals=[]
        for table,rows in zip(tables,state.get("rows",[[],[],[]])):
            table.delete(*table.get_children())
            matched=[row for row in rows if not term or any(term in str(v).casefold() for v in row)]
            for row in matched[:1000]:
                table.insert("","end",values=row)
            totals.append(len(matched))
        counts.configure(text="/".join(map(str,totals))+" 行匹配 · 各表显示前 1000 行")
    search.trace_add("write",lambda *_:display())
    def draw(event=None):
        canvas.delete("all")
        ans=state.get("ans")
        if not ans or not ans["volts"]:
            canvas.create_text(14,14,text="求解后显示参与计算的网络。",anchor="nw",fill="white");return
        volts=ans["volts"]
        if len(volts)>70:
            canvas.create_text(14,14,text=f"{len(volts)} 个节点；网络图支持 70 个节点以内，请使用节点与支路表。",anchor="nw",fill="white");return
        a,b=state["ends"]
        adjacency=defaultdict(set)
        for _,p,q,_ in ans["flows"]:
            adjacency[p].add(q);adjacency[q].add(p)
        layers={a:0}
        todo=deque([a])
        while todo:
            p=todo.popleft()
            for q in sorted(adjacency[p]):
                if q not in layers:
                    layers[q]=layers[p]+1;todo.append(q)
        layers.setdefault(b,max(layers.values())+1)
        groups=defaultdict(list)
        for p,l in layers.items():groups[l].append(p)
        width=max(250,canvas.winfo_width());height=max(180,canvas.winfo_height())
        xy={}
        for l,names in groups.items():
            for i,p in enumerate(names):
                xy[p]=(60+(width-120)*l/max(groups),30+(height-60)*(i+1)/(len(names)+1))
        for br,p,q,flow in ans["flows"]:
            canvas.create_line(*xy[p],*xy[q],fill="#7fa9c5" if br.kind=="R" else "#c3a3dc",width=2,
                               dash=() if br.kind=="R" else (5,3))
        for p,(x,y) in xy.items():
            canvas.create_oval(x-6,y-6,x+6,y+6,fill="#57d6ac" if p not in (a,b) else "#e9b960")
            canvas.create_text(x,y+11,text="/".join(p)+"\n"+_num(volts[p])+" V",anchor="n",fill="#e4e9ef")
    canvas.bind("<Configure>",draw)
    def run():
        state.clear()
        try:
            args=[scalar(e.get(),{}) if e.get().strip() else None for e in values]
            mapping,reduced=reduce_topology(branches,*args[:3])
            state["rows"]=[[(br.name,br.kind,"/".join(br.a),"/".join(br.b),_num(br.value),dis,br.source)
                            for br,p,q,dis in reduced],[],[]]
            if issues:
                raise ValueError("有 R/C 值未能解析："+ "；".join(issues[:3]))
            if source.current()<0 or sink.current()<0:raise ValueError("网表没有可求解的 R/C 端点。")
            a,b=nodes[source.current()],nodes[sink.current()]
            key=("R","C","AC")[mode.current()]
            ans=solve(mapping,reduced,a,b,key,args[3])
            state.update(ans=ans,ends=(mapping[a],mapping[b]),mode=key,
                         thresholds=args,ports=("/".join(a),"/".join(b)))
            state["rows"][1]=[("/".join(n),_num(v)) for n,v in sorted(ans["volts"].items())]
            state["rows"][2]=[(br.name,"/".join(p),"/".join(q),_num(flow)) for br,p,q,flow in ans["flows"]]
            summary.set(f"{ans['status']} · 等效{dict(R='电阻',C='电容',AC='阻抗')[key]} "
                        f"{_num(ans['equivalent'])} {'F' if key=='C' else 'Ω'} · "
                        f"端口{'电荷 (C)' if key=='C' else '电流 (A)'} {_num(ans['drive'])} · "
                        f"最大内部残差 {_num(ans['residual'])} · 两端守恒差 {_num(ans['balance'])}")
        except (ValueError,ArithmeticError) as exc:
            summary.set(str(exc))
        display();draw()
    def save():
        run()
        if not state.get("ans"):return
        path=filedialog.asksaveasfilename(parent=win,defaultextension=".csv",filetypes=[("CSV","*.csv")])
        if not path:return
        try:
            with write_text_atomically(path,encoding="utf-8-sig") as stream:
                writer=csv.writer(stream)
                writer.writerow(["分析",state["mode"],"A",state["ports"][0],"B",state["ports"][1]])
                writer.writerow(["短接 R <", "断开 R >", "断开 C <", "频率 (Hz)"])
                writer.writerow(state["thresholds"])
                writer.writerow(["等效量","驱动量","最大内部残差","两端不平衡"])
                writer.writerow(state["ans"][k] for k in ("equivalent","drive","residual","balance"))
                for head,rows in zip((("元件","类型","节点1","节点2","值","处理","来源"),("节点","电压 (V)"),
                                      ("元件","从","到","支路电流 (A) / 电荷 (C)")),state["rows"]):
                    writer.writerow(head);writer.writerows(rows)
        except OSError as exc:summary.set(str(exc))
    ttk.Button(foot,text="求解网络",command=run).pack(side="left",padx=4)
    ttk.Button(foot,text="导出报告…",command=save).pack(side="left")
    run()
    return win
