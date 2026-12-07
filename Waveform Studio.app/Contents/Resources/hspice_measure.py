"""Evaluate a subset of HSPICE .MEASURE on sampled waveform runs (no simulator required)."""
import ast
import csv
from dataclasses import dataclass
import math
import operator
from pathlib import Path
import re
import tkinter as tk
from tkinter import filedialog, ttk

from analysis_tools import TIME_SCALE, calculate, clipped, measure, sample
from timing_tools import edge_runs
from workspace_io import write_text_atomically

SCALES={"t":1e12,"g":1e9,"meg":1e6,"x":1e6,"k":1e3,"m":1e-3,"u":1e-6,"n":1e-9,
        "p":1e-12,"f":1e-15,"a":1e-18}
FREQ={"Hz":1.,"kHz":1e3,"MHz":1e6,"GHz":1e9}
AGG={"avg":"加权平均值","rms":"有效值 RMS","integ":"积分","integral":"积分","max":"最大值","min":"最小值","pp":"峰峰值"}
NUMBER=re.compile(r"(?<![a-z0-9_.])((?:\d+(?:\.\d*)?|\.\d+)(?:[ed][+-]?\d+)?)([a-z]*)",re.I)
OPS={ast.Add:operator.add,ast.Sub:operator.sub,ast.Div:operator.truediv,ast.Mult:operator.mul,ast.Pow:math.pow}
FUNCS={"abs":abs,"sqrt":math.sqrt,"log":math.log,"log10":math.log10,"exp":math.exp,"min":min,"max":max}
NAME=re.compile(r"[a-z_][a-z0-9_]*",re.I)
SIGNAL=re.compile(r"([vi])([mdbrip]*)\(([^()]+)\)",re.I)


@dataclass
class Card:
    line: int
    mode: str
    name: str
    words: list
    param: bool=False
    error: str=""


def scalar(text,env):
    raw=text.strip().strip("'\u0022").lower().replace("^","**")
    if len(raw)>1024:
        raise ValueError("参数表达式太长。")
    def replace(m):
        number,suffix=m.groups()
        # HSPICE ignores trailing unit letters following a recognized scale, e.g. ns or mV.
        prefix=next((p for p in ("meg",*SCALES) if suffix.startswith(p)),None) if suffix else None
        if suffix and prefix is None and suffix not in ("v","s","hz","ohm"):
            raise ValueError(f"不支持的数值单位 {suffix}。")
        value=float(number.replace("d","e"))*SCALES.get(prefix,1.)
        return repr(value)
    raw=NUMBER.sub(replace,raw)
    try:
        tree=ast.parse(raw,mode="eval")
    except SyntaxError as exc:
        raise ValueError(f"标量表达式无效：{text}") from exc

    def walk(node):
        if isinstance(node,ast.Constant) and type(node.value) in (float,int):
            return float(node.value)
        if isinstance(node,ast.Name):
            if node.id not in env:
                raise ValueError(f"找不到参数或此前的成功测量：{node.id}")
            return env[node.id]
        if isinstance(node,ast.BinOp) and type(node.op) in OPS:
            return OPS[type(node.op)](walk(node.left),walk(node.right))
        if isinstance(node,ast.UnaryOp) and isinstance(node.op,(ast.USub,ast.UAdd)):
            v=walk(node.operand)
            return -v if isinstance(node.op,ast.USub) else v
        if isinstance(node,ast.Call) and isinstance(node.func,ast.Name) and node.func.id in FUNCS and not node.keywords:
            if not (1<=len(node.args)<=8) or (node.func.id not in ("min","max") and len(node.args)!=1):
                raise ValueError("参数函数的参数数量无效。")
            args=[walk(arg) for arg in node.args]
            if node.func.id in ("min","max"):
                return FUNCS[node.func.id](args)
            return FUNCS[node.func.id](*args)
        raise ValueError("标量表达式仅支持数字、已定义参数、算术和常用数学函数。")
    value=walk(tree.body)
    if not math.isfinite(value):
        raise ValueError("表达式结果不是有限值。")
    return value


def tokens(text):
    # Compact signal references, preserving spaces inside quoted PARAM expressions.
    text=re.sub(r"\b([vi](?:db|[mrip])?)\s*\(\s*([^()]+?)\s*\)",
                lambda m:m[1]+"("+re.sub(r"\s*,\s*",",",m[2])+")",text,flags=re.I)
    return re.findall(r"""'[^']*'|"[^"]*"|=|[^="'\s]+""",text)


def assignments(words,allowed=None):
    if len(words)%3:
        raise ValueError("选项需要 KEY=VALUE；不支持的语句或表达式中有未加引号的空格。")
    parsed={}
    for i in range(0,len(words),3):
        key,eq,value=words[i:i+3]
        key=key.lower()
        if eq!="=" or not NAME.fullmatch(key) or (allowed is not None and key not in allowed):
            raise ValueError(f"不支持选项或语法：{key}")
        if key in parsed:
            raise ValueError(f"重复选项：{key}")
        parsed[key]=value
    return parsed


def parse_cards(text):
    logical=[]
    for line_no,raw in enumerate(text.splitlines(),1):
        raw=raw.strip()
        if not raw or raw.startswith(("*","$",";","//")):
            continue
        raw=re.split(r"\s(?:\$|;|//)",raw,maxsplit=1)[0]
        if raw.startswith("+") and logical:
            logical[-1][1]+=" "+raw[1:].strip()
        else:
            logical.append([line_no,raw])
    cards=[]
    sub=0
    conditional=0
    alter=False
    for no,raw in logical:
        words=tokens(raw)
        if not words:
            continue
        directive=words.pop(0).lower()
        if directive==".subckt":sub+=1
        if directive==".ends":sub=max(0,sub-1)
        if directive==".if":conditional+=1
        if directive==".endif":conditional=max(0,conditional-1)
        if directive==".alter":alter=True
        if directive not in (".param",".measure",".meas"):
            continue
        bad="暂不执行子电路、条件或 ALTER 段内的定义。" if sub or conditional or alter else ""
        if directive==".param":
            try:
                opts=assignments(words)
                cards.extend(Card(no,"",k,[v],True,bad) for k,v in opts.items())
            except ValueError as exc:
                cards.append(Card(no,"",".param",[],True,str(exc)))
            continue
        mode=words.pop(0).lower() if words and words[0].lower() in ("tran","ac","dc") else ""
        name=words.pop(0).lower() if words else ""
        if not NAME.fullmatch(name) or not words:
            bad="测量名称或表达式无效。"
        cards.append(Card(no,mode,name,words,error=bad))
    if not any(not card.param for card in cards):
        raise ValueError("没有找到 .MEAS 或 .MEASURE 语句。")
    return cards


class Run:
    def __init__(self,data):
        self.data=data
        self.factor=TIME_SCALE.get(data.unit,FREQ.get(data.unit,1.))
        self.mode="tran" if data.unit in TIME_SCALE else "ac" if data.unit in FREQ else "dc"
        self.axis="s" if self.mode=="tran" else "Hz" if self.mode=="ac" else data.unit
        self.lookup={}
        self.cache={}
        for sig in data.signals:
            self.lookup.setdefault(sig.name.casefold(),[]).append(sig)

    def resolve(self,text):
        from waveview import Signal
        key=text.casefold()
        if key in self.cache:
            return self.cache[key]
        matches=self.lookup.get(key,[])
        if not matches:
            m=SIGNAL.fullmatch(key)
            if not m:
                raise ValueError(f"无法解析波形 {text}。")
            q,component,node=m.groups()
            if q=="v" and not component and "," in node:
                nodes=node.split(",")
                if len(nodes)!=2:
                    raise ValueError("差分电压需要两个节点。")
                a,b=[self.resolve(f"v({n})") for n in nodes]
                result=calculate(a,b,(self.data.start,self.data.end),"表达式","A-B",text,self.data.unit)
                self.cache[key]=result
                return result
            bases=[f"{q}({node})"] + ([node] if q=="v" else [])
            if component=="db":
                candidates=[name+" · db" for name in bases]
                matches=[s for name in candidates for s in self.lookup.get(name,[])]
                if not matches:
                    mag=self.resolve(f"{q}m({node})")
                    result=Signal(text,mag.time,[20*math.log10(v) if v>0 else -math.inf for v in mag.values])
                    self.cache[key]=result
                    return result
            elif component in ("m","r","i","p") or (not component and self.mode=="ac"):
                suffix={"m":"幅值","r":"re","i":"im","p":"相位 °","":"幅值"}[component]
                matches=[s for name in bases for s in self.lookup.get(name+" · "+suffix,[])]
            elif not component and q=="v":
                matches=self.lookup.get(node,[])
        if len(matches)!=1 or matches[0].kind not in ("analog","digital"):
            raise ValueError(f"波形不存在、不唯一或不是标量：{text}")
        self.cache[key]=matches[0]
        return matches[0]

    def bounds(self,options,env):
        start=self.data.start*self.factor
        end=self.data.end*self.factor
        low=scalar(options["from"],env) if "from" in options else start
        high=scalar(options["to"],env) if "to" in options else end
        if "td" in options:
            low=max(low,scalar(options["td"],env))
        if low>high or (low<start and not math.isclose(low,start,rel_tol=2e-7)) or (
                high>end and not math.isclose(high,end,rel_tol=2e-7)):
            raise ValueError("测量区间超出已加载的仿真结果。")
        return max(self.data.start,low/self.factor),min(self.data.end,high/self.factor)

    def event(self,source,reference,opts,env):
        sig=self.resolve(source)
        if SIGNAL.fullmatch(reference) or reference.casefold() in self.lookup:
            other=self.resolve(reference)
            sig=calculate(sig,other,(self.data.start,self.data.end),"表达式","A-B","difference",self.data.unit)
            level=0.
        else:
            level=scalar(reference,env)
        bounds=self.bounds(opts,env)
        edge=[k for k in ("rise","fall","cross") if k in opts]
        if len(edge)>1:
            raise ValueError("每个事件只支持一种 RISE/FALL/CROSS 选择器。")
        direction=edge[0] if edge else "cross"
        events=[]
        for rising in ((True,False) if direction=="cross" else (direction=="rise",)):
            runs,_=edge_runs(sig,bounds,rising,level)
            events.extend(x for run in runs for x in run.edges)
        events.sort()
        request=opts.get(direction,"1").lower()
        if request=="last":
            index=-1
        else:
            n=scalar(request,env)
            if n<1 or not n.is_integer():
                raise ValueError("边沿序号须为正整数或 LAST。")
            index=int(n)-1
        if not events or index>=len(events):
            raise ValueError(f"未找到 {direction.upper()}={request} 事件。")
        return events[index]

    def event_clause(self,words,env,default_td=None):
        if not words:
            raise ValueError("缺少触发条件。")
        if words[0].lower()=="at":
            opts=assignments(words,{"at"})
            x=scalar(opts["at"],env)/self.factor
            if not self.data.start<=x<=self.data.end:
                raise ValueError("AT 超出数据范围。")
            return x
        opts=assignments(words[1:],{"val","rise","fall","cross","td","from","to"})
        if default_td is not None:
            opts.setdefault("td", default_td)
        if "val" not in opts:
            raise ValueError("TRIG/TARG 需要 VAL= 阈值。")
        return self.event(words[0],opts.pop("val"),opts,env)

    def run(self,words,env):
        kind=words[0].lower()
        if kind=="param":
            if len(words)<3 or words[1]!="=":
                raise ValueError("PARAM 需要 PARAM='表达式'。")
            return scalar(" ".join(words[2:]),env),""
        if kind=="trig":
            try:
                sep=next(i for i,w in enumerate(words) if w.lower()=="targ")
            except StopIteration:
                raise ValueError("TRIG 测量缺少 TARG。")
            trig=words[1:sep]
            t0=self.event_clause(trig,env)
            default_td=None if trig[0].lower()=="at" else assignments(trig[1:]).get("td")
            target_env=dict(env,trig=t0*self.factor)
            t1=self.event_clause(words[sep+1:],target_env,default_td)
            return (t1-t0)*self.factor,self.axis
        if kind in AGG:
            if len(words)<2:
                raise ValueError("统计测量缺少波形。")
            sig=self.resolve(words[1])
            opts=assignments(words[2:],{"from","to"})
            bounds=self.bounds(opts,env)
            if not sig.time or bounds[0]<sig.time[0] or (sig.kind=="analog" and bounds[1]>sig.time[-1]):
                raise ValueError("源信号没有覆盖完整测量窗口。")
            _,values=clipped(sig,bounds)
            if not all(map(math.isfinite,values)):
                raise ValueError("测量窗口含未知值。")
            rows={k:v for k,v,u in measure(sig,bounds,self.axis)}
            value=rows[AGG[kind]]
            if value is None:
                raise ValueError("窗口没有足够的有效数据。")
            return (value*self.factor, "幅值·"+self.axis) if kind in ("integ","integral") else (value,"")
        if kind in ("find","when"):
            output=None
            clause=words
            if kind=="find":
                if len(words)<4:
                    raise ValueError("FIND 需要 AT 或 WHEN。")
                output=self.resolve(words[1])
                clause=words[2:]
            if clause[0].lower()=="at" and output is not None:
                opts=assignments(clause,{"at","from","to"})
                x=scalar(opts["at"],env)/self.factor
                low,high=self.bounds(opts,env)
                if not low<=x<=high:
                    raise ValueError("FIND AT 超出测量窗口。")
            elif clause[0].lower()=="when" and len(clause)>=4 and clause[2]=="=":
                opts=assignments(clause[4:],{"rise","fall","cross","td","from","to"})
                x=self.event(clause[1],clause[3],opts,env)
            else:
                raise ValueError("不支持此 FIND/WHEN 条件。")
            if output is None:
                return x*self.factor,self.axis
            value=sample(output,x)
            if not math.isfinite(value):
                raise ValueError("事件处没有有效输出样本。")
            return value,""
        raise ValueError(f"不支持的 .MEASURE 运算：{kind}")


def evaluate_cards(cards,runs):
    rows=[]
    for label,data,*_ in runs:
        run=Run(data)
        sweep={k.lower():v for k,v in getattr(data,"sweep_parameters",{}).items()}
        env=dict(sweep)
        used=set()
        for card in cards:
            try:
                if card.error:
                    raise ValueError(card.error)
                if card.param:
                    if card.name not in sweep:
                        env[card.name]=scalar(card.words[0],env)
                    continue
                if card.mode and card.mode!=run.mode:
                    raise ValueError("分析域不匹配")
                if card.name in used:
                    raise ValueError("同一运行中测量名称重复")
                used.add(card.name)
                value,unit=run.run(card.words,env)
                if not math.isfinite(value):
                    raise ValueError("结果不是有限数值。")
                env[card.name]=value
                status="完成"
            except (ValueError,ArithmeticError) as exc:
                value,unit,status=None,"",str(exc)
            rows.append((label,card.line,card.name,value,unit,status))
    return rows


TEMPLATE="""* Edit the signal names and bounds to match the loaded results.
.meas tran propagation trig v(in) val=0.5 rise=1
+ targ v(out) val=0.5 rise=1
.meas tran peak max v(out)
.meas tran delay_ns param='propagation*1e9'
"""


def open_measure(viewer):
    win=tk.Toplevel(viewer.root)
    win.title("HSPICE .MEASURE 后处理")
    win.geometry("850x660")
    frame=ttk.Frame(win,padding=8)
    frame.pack(fill="both",expand=True)
    toolbar=ttk.Frame(frame);toolbar.pack(fill="x")
    scope=ttk.Combobox(toolbar,state="readonly",values=("当前数据集","所有数据集"),width=12)
    scope.current(0);scope.pack(side="left",padx=3)
    status=tk.StringVar(win)
    ttk.Label(frame,text="载入网表或编辑语句。TRAN 的时间参数与输出均以秒计，AC 以 Hz 计。"
              "本窗口处理已加载的采样结果，不运行电路仿真。",wraplength=770).pack(anchor="w",pady=4)
    split=ttk.Panedwindow(frame,orient="vertical");split.pack(fill="both",expand=True)
    entry=ttk.Frame(split);result=ttk.Frame(split);split.add(entry,weight=1);split.add(result,weight=2)
    editor=tk.Text(entry,wrap="none",undo=True,height=10)
    escroll=ttk.Scrollbar(entry,command=editor.yview);escroll.pack(side="right",fill="y")
    editor.configure(yscrollcommand=escroll.set);editor.pack(side="left",fill="both",expand=True)
    editor.insert("1.0",getattr(viewer,"hspice_measure_source",TEMPLATE))
    cols=("run","line","name","value","unit","state")
    table=ttk.Treeview(result,columns=cols,show="headings")
    for col,title,size in zip(cols,("数据集","行","结果名","结果值","单位","状态"),(135,36,135,135,65,175)):
        table.heading(col,text=title);table.column(col,width=size,minwidth=25)
    scroll=ttk.Scrollbar(result,command=table.yview);scroll.pack(side="right",fill="y")
    table.configure(yscrollcommand=scroll.set);table.pack(side="left",fill="both",expand=True)
    ttk.Label(frame,textvariable=status,wraplength=760).pack(fill="x",pady=4)

    def run():
        table.delete(*table.get_children())
        viewer.hspice_measure_source=editor.get("1.0","end-1c")
        try:
            cards=parse_cards(viewer.hspice_measure_source)
            indexes=range(len(viewer.runs)) if scope.current()==1 else [viewer.current]
            runs=[(f"{i+1} · {viewer.runs[i][0]}",viewer.runs[i][1]) for i in indexes]
            rows=evaluate_cards(cards,runs)
        except (ValueError,ArithmeticError) as exc:
            status.set(str(exc));return []
        for label,line,name,value,unit,note in rows:
            table.insert("","end",values=(label,line,name,"—" if value is None else f"{value:.10g}",unit,note))
        status.set(f"{len(runs)} 个数据集 · 成功 {sum(row[-1]=='完成' for row in rows)} / {len(rows)} 项")
        return rows
    def load():
        path=filedialog.askopenfilename(parent=win,filetypes=[("网表或测量定义",("*.sp","*.spi","*.cir","*.meas","*.inc","*.txt")),("所有文件","*")])
        if path:
            try:
                raw=Path(path).read_text(encoding="utf-8-sig")
                parse_cards(raw)
            except (OSError,ValueError) as exc:
                status.set(str(exc));return
            editor.delete("1.0","end");editor.insert("1.0",raw)
            run()
    def export():
        rows=run()
        if not rows:return
        path=filedialog.asksaveasfilename(parent=win,defaultextension=".csv",filetypes=[("CSV","*.csv")])
        if path:
            try:
                with write_text_atomically(path,encoding="utf-8-sig") as stream:
                    writer=csv.writer(stream);writer.writerow(["数据集","源行","结果名","值","单位","状态"])
                    writer.writerows(rows)
            except OSError as exc:
                status.set(str(exc))
    for label,fn in (("打开网表或定义…",load),("运行 .MEASURE",run),("导出结果 CSV…",export)):
        ttk.Button(toolbar,text=label,command=fn).pack(side="left",padx=3)
    from frequency_metrics import open_frequency_metrics
    ttk.Button(toolbar,text="环路裕度 / 双端口…",command=lambda:open_frequency_metrics(viewer)).pack(side="left")
    def closing():
        viewer.hspice_measure_source=editor.get("1.0","end-1c")
        win.destroy()
    win.protocol("WM_DELETE_WINDOW",closing)
    return win
