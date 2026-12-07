"""SPICE/CDL connectivity explorer with alias-aware waveform and schematic probing."""
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
import re
import shlex
import tkinter as tk
from tkinter import filedialog, ttk

from workspace_io import write_text_atomically

PINS={"r":("+","−"),"c":("+","−"),"l":("+","−"),"v":("+","−"),"i":("+","−"),
      "d":("A","K"),"m":("D","G","S","B"),"q":("C","B","E"),
      "j":("D","G","S"),"e":("+","−","C+","C−"),"g":("+","−","C+","C−"),
      "f":("+","−"),"h":("+","−"),"b":("+","−"),"s":("+","−","C+","C−"),
      "t":("1+","1−","2+","2−")}
BRIDGE_HEADER="Waveform Studio Virtuoso probe 1"


@dataclass
class Instance:
    name: str
    nodes: tuple
    master: str
    pins: tuple
    source: str
    expression: str=""
    parameters: dict=field(default_factory=dict)
    statement: str=""


@dataclass
class Cell:
    name: str
    ports: tuple=()
    devices: list=field(default_factory=list)
    parameters: dict=field(default_factory=dict)


@dataclass
class Scope:
    cell: Cell
    nets: dict=field(default_factory=dict)


_VALUE = r"""(?:'[^']*'|"[^"]*"|\{[^}]*\}|[^\s]+)"""
_ASSIGN = re.compile(r"(?<!\S)([a-zA-Z_]\w*)\s*=\s*("+_VALUE+r")")


def _parameters(text):
    return {m[1].casefold():m[2].strip("'\"{}") for m in _ASSIGN.finditer(text)}


def _positional(tokens):
    result=[]
    for i,token in enumerate(tokens):
        if token.casefold() in ("params:","parameters") or "=" in token or (
                i+1<len(tokens) and tokens[i+1]=="="):
            break
        if token!="/":
            result.append(token)
    return result


def _cards(path,active,notes,sources):
    path=path.resolve()
    if str(path) not in sources[path.name]:
        sources[path.name].append(str(path))
    if path in active:
        raise ValueError(f"递归 include：{path.name}")
    if len(active)>=32:
        raise ValueError("include 嵌套超过 32 层。")
    with path.open(encoding="utf-8-sig",errors="replace") as stream:
        records=[]
        for line_no,line in enumerate(stream,1):
            text=line.strip()
            if not text or text.startswith(("*","//",";")):
                continue
            text=re.split(r"\s(?:\$|;|//)",text,maxsplit=1)[0]
            if text.startswith("+") and records:
                src,prior=records[-1]
                records[-1]=(src,prior+" "+text[1:].strip())
            else:
                records.append((f"{path.name}:{line_no}",text))
    inside_control=False
    for source,text in records:
        directive=text.split(None,1)[0].casefold()
        if directive in (".control",".endc"):
            inside_control=directive==".control"
            if inside_control:
                notes.append(f"{source} 未展开 .control 脚本")
            continue
        if inside_control:
            continue
        if directive in (".include",".inc"):
            try:
                items=shlex.split(text)
                if len(items)!=2:
                    raise ValueError()
                nested=path.parent/items[1]
                if not nested.is_file():
                    notes.append(f"{source} 未找到 include {items[1]}")
                    continue
            except ValueError:
                notes.append(f"{source} 无法解析 include")
                continue
            yield from _cards(nested,(*active,path),notes,sources)
        else:
            yield source,text


def read_netlist(path):
    top=Cell("TOP")
    cells={}
    global_nets={"0"}
    notes=[]
    omitted=[]
    measure_cards=[]
    current=top
    skip=0
    sources=defaultdict(list)
    for source,text in _cards(Path(path),(),notes,sources):
        tokens=text.replace("("," ").replace(")"," ").split()
        if not tokens:
            continue
        op=tokens[0].casefold()
        if op in (".if",".lib"):
            if op==".if" or len(tokens)==2:
                skip+=1
            notes.append(f"{source} 条件或工艺库段未展开")
            continue
        if op in (".endif",".endl"):
            skip=max(0,skip-1)
            continue
        if skip:
            continue
        if op==".subckt" and len(tokens)>=2:
            name=tokens[1]
            if current is not top:
                raise ValueError(f"{source} 暂不支持嵌套定义子电路。")
            if name.casefold() in cells:
                raise ValueError(f"{source} 子电路重名：{name}")
            current=Cell(name,tuple(_positional(tokens[2:])),parameters=_parameters(text))
            cells[name.casefold()]=current
        elif op==".ends":
            current=top
        elif op==".param":
            current.parameters.update(_parameters(text))
        elif op==".global":
            global_nets.update(x.casefold() for x in tokens[1:])
        elif op.startswith("."):
            if op not in (".end", ".tran", ".ac", ".dc", ".op", ".probe", ".print", ".save",
                          ".measure", ".meas", ".option", ".options"):
                notes.append(f"{source} 未展开指令 {op}")
            elif op != ".end":
                omitted.append((source,text))
                if op in (".measure",".meas"):measure_cards.append((current.name,source,text))
            continue
        elif len(tokens)<2:
            continue
        elif op[0]=="x":
            args=_positional(tokens[1:])
            if args:
                current.devices.append(Instance(tokens[0],tuple(args[:-1]),args[-1],(),source,parameters=_parameters(text)))
            elif not source.endswith(":1"):
                notes.append(f"{source} 子电路实例 {tokens[0]} 缺少连接或定义")
        elif op[0] in PINS:
            pins=PINS[op[0]]
            if len(tokens)<=len(pins):
                if not source.endswith(":1"):
                    notes.append(f"{source} 元件 {tokens[0]} 缺少引脚")
                continue
            # Distinguish a four-terminal BJT from a three-terminal instance.
            pos=_positional(tokens[1:])
            if op[0]=="q" and len(pos)>=5 and not re.match(r"^[+\-.0-9]",pos[4]):
                pins=(*pins,"SUB")
            # Title text in a valid SPICE deck is not an element declaration.
            if op[0] in ("r","c","l","m","d","q","j") and len(pos)<=len(pins) and op[0] not in _parameters(text):
                if not source.endswith(":1"):
                    notes.append(f"{source} 元件 {tokens[0]} 缺少数值或模型")
                continue
            expression=""
            params=_parameters(text)
            if op[0] in ("r","c","l"):
                tail=text.split(None,3)[3] if len(text.split(None,3))==4 else ""
                first=re.match(_VALUE,tail)
                expression=params.get(op[0],first[0].strip("'\"{}") if first else "")
            current.devices.append(Instance(tokens[0],tuple(tokens[1:1+len(pins)]),op[0].upper(),pins,source,
                                            expression,params,text))
        elif not source.endswith(":1"):
            notes.append(f"{source} 未展开元件或语句 {tokens[0]}")
    if current is not top:
        raise ValueError("子电路定义缺少 .ends。")
    if not top.devices and cells:
        referenced={d.master.casefold() for c in cells.values() for d in c.devices if not d.pins}
        candidates=[c for n,c in cells.items() if n not in referenced]
        if len(candidates)==1:
            top=candidates[0]
        else:
            for c in candidates:
                top.devices.append(Instance(c.name,tuple(f"{c.name}:{p}" for p in c.ports),
                                            c.name,(),"library root"))
    if not top.devices:
        raise ValueError("没有可展开的 SPICE 元件。")
    graph=Connectivity(top,cells,global_nets,notes)
    graph.source_files=dict(sources)
    graph.origin=str(Path(path).resolve())
    graph.omitted_controls=omitted
    graph.measure_cards=measure_cards
    return graph


def norm(text):
    clean=text.strip().casefold().replace("\\","")
    clean=re.sub(r"<(-?\d+)>",r"[\1]",clean)
    return re.sub(r"[/:.]+","/",clean).strip("/")


def wave_key(name):
    text=re.sub(r"\s+·\s+(?:幅值|相位 °|re|im|db)$","",name.strip(),flags=re.I)
    match=re.fullmatch(r"v\(\s*([^,()]+?)\s*\)",text,re.I)
    if match:
        text=match.group(1)
    elif "(" in text or ")" in text or text.startswith("@"):
        return None
    return norm(text)


class Connectivity:
    def __init__(self,top,cells,global_nets,notes):
        self.scopes={}
        self.instances={}
        self.links=defaultdict(list)
        self.aliases=defaultdict(set)
        self.nets=defaultdict(list)
        self.notes=notes
        self.top=top.name

        def expand(cell,path,mapping,ancestors):
            if len(self.scopes)>=30000 or len(path)>100:
                raise ValueError("网表超出 30000 个作用域或 100 层层级。")
            scope=Scope(cell)
            self.scopes[path]=scope
            def link(local):
                key=local.casefold()
                if key not in scope.nets:
                    physical=(key,) if key in global_nets or key.endswith("!") else mapping.get(key,(*path,key))
                    scope.nets[key]=(local,physical)
                    self.nets[physical].append((path,local))
                    if key in global_nets or key.endswith("!"):
                        self.aliases[norm(local)].add(physical)
                    for prefix in (path,tuple(s[1:] if s.lower().startswith("x") and len(s)>1 else s for s in path)):
                        for hierarchy in (prefix,(top.name,*prefix)):
                            self.aliases[norm("/".join((*hierarchy,local)))].add(physical)
                return scope.nets[key][1]
            for port in cell.ports:
                link(port)
            for dev in cell.devices:
                sub=cells.get(dev.master.casefold()) if not dev.pins else None
                pins=dev.pins or (sub.ports if sub else ())
                resolved=[link(node) for node in dev.nodes]
                for i,physical in enumerate(resolved):
                    self.links[physical].append((path,dev.name,pins[i] if i<len(pins) else f"pin{i+1}",dev.source))
                if not dev.pins:
                    if not sub or len(sub.ports)!=len(resolved) or sub.name.casefold() in ancestors:
                        self.notes.append(f"{dev.source} {dev.name} 无法展开（定义、端口数量或递归）")
                        continue
                    child=(*path,dev.name)
                    if child in self.scopes:
                        raise ValueError(f"重复的实例路径：{'/'.join(child)}")
                    self.instances[child]=dev
                    expand(sub,child,dict(zip((p.casefold() for p in sub.ports),resolved)),
                           ancestors|{sub.name.casefold()})
        expand(top,(),{}, {top.name.casefold()})

    def match(self,name):
        return self.aliases.get(wave_key(name),set())

    def waveform_indices(self,physical,signals):
        return [i for i,s in enumerate(signals) if self.match(s.name)=={physical}]


def write_bridge(path,library,cell,net):
    fields=(BRIDGE_HEADER,library,cell,net)
    if any(not value or any(c in value for c in "\r\n\0") for value in fields):
        raise ValueError("请输入实际的 Virtuoso 库名、cell 名与网名。")
    with write_text_atomically(path) as stream:
        stream.write("\n".join(fields)+"\n")


def read_bridge(path):
    with open(path,encoding="utf-8") as stream:
        fields=stream.read().splitlines()
    if len(fields)!=4 or fields[0]!=BRIDGE_HEADER or not all(fields):
        raise ValueError("文件不是有效的 Virtuoso 选网记录。")
    return fields[1:]


def open_netlist(viewer):
    path=filedialog.askopenfilename(parent=viewer.root,title="打开 SPICE 网表",
                filetypes=[("SPICE / CDL",("*.sp","*.spi","*.cir","*.spice","*.ckt","*.cdl","*.net")),("所有文件","*")])
    if not path:
        return
    try:
        graph=read_netlist(path)
    except (ValueError,OSError) as exc:
        from tkinter import messagebox
        messagebox.showerror("无法打开网表",str(exc),parent=viewer.root)
        return
    return NetExplorer(viewer,graph,Path(path).name)


class NetExplorer:
    def __init__(self,viewer,graph,title):
        self.viewer=viewer
        self.graph=graph
        self.win=win=tk.Toplevel(viewer.root)
        win.title(f"网表交叉探测 · {title}")
        win.geometry("960x680")
        win.minsize(760,490)
        self.message=tk.StringVar(win)
        self.wave_data=None
        self.wave_bindings={}
        self.path=None
        self.current_local=None
        bar=ttk.Frame(win,padding=7)
        bar.pack(fill="x")
        ttk.Label(bar,text="当前数据集波形").pack(side="left")
        self.wave=ttk.Combobox(bar,state="readonly",postcommand=self.update_waves,width=34)
        self.wave.pack(side="left",fill="x",expand=True,padx=4)
        ttk.Button(bar,text="定位网表节点",command=self.from_wave).pack(side="left")
        ttk.Button(bar,text="将本网波形加入主图",command=self.to_wave).pack(side="left",padx=4)
        from current_debug import open_debug,source_view
        from design_rc import open_rc
        ttk.Button(bar,text="RC 网络分析",command=lambda:open_rc(self)).pack(side="left")
        ttk.Button(bar,text="节点电流",command=lambda:open_debug(self)).pack(side="left")
        ttk.Button(bar,text="查看源文件",command=lambda:source_view(self)).pack(side="left")
        ctrl=ttk.Frame(win,padding=(8,0,8,4))
        ctrl.pack(fill="x")
        ttk.Label(ctrl,text="Virtuoso 库").pack(side="left")
        self.library=ttk.Entry(ctrl,width=13)
        self.library.pack(side="left",padx=4)
        ttk.Label(ctrl,text="顶层 cell").pack(side="left")
        self.topcell=ttk.Entry(ctrl,width=13)
        self.topcell.insert(0,graph.top)
        self.topcell.pack(side="left",padx=4)
        for label,fn in (("导出选网请求",self.for_virtuoso),("读取原理图选网",self.from_virtuoso),
                         ("保存联动脚本",self.save_skill)):
            ttk.Button(ctrl,text=label,command=fn).pack(side="left",padx=1)
        from flat_spice import open_flat_tools, open_lint
        from design_paths import open_paths
        from design_reports import open_report
        from spice_lint import open_lint_view
        tools=ttk.Menubutton(ctrl,text="网表工具")
        actions=tk.Menu(tools,tearoff=False)
        actions.add_command(label="查看展开诊断…",command=lambda:open_lint(self))
        actions.add_command(label="SPICE 规则检查…",command=lambda:open_lint_view(self.win, self))
        actions.add_command(label="层级端口和无源路径…",command=lambda:open_paths(self))
        actions.add_command(label="绑定所选波形与网",command=self.bind_wave)
        actions.add_command(label="清除所选波形绑定",command=lambda:self.bind_wave(clear=True))
        actions.add_command(label="设计参数报告…",command=lambda:open_report(self))
        actions.add_command(label="MOS W/L 报告…",command=lambda:open_report(self, "wl"))
        actions.add_command(label="所选网的 R/C 支路…",command=lambda:open_report(self, "rc"))
        actions.add_command(label="导出扁平 SPICE…",command=lambda:open_flat_tools(self))
        from design_stimuli import add_menu
        add_menu(actions,self)
        tools.configure(menu=actions)
        tools.pack(side="left",padx=4)
        ttk.Label(win,textvariable=self.message,wraplength=880,padding=(8,4)).pack(side="bottom",fill="x")
        split=ttk.Panedwindow(win,orient="horizontal")
        split.pack(fill="both",expand=True,padx=6,pady=4)
        left=ttk.Frame(split); right=ttk.Frame(split)
        split.add(left,weight=1);split.add(right,weight=2)
        ttk.Label(left,text="子电路实例层级").pack(anchor="w")
        self.scopes=self.tree(left,(),True)
        ttk.Label(right,text="作用域中的网").pack(anchor="w")
        self.nodes=self.tree(right,(("local","本地网名",105),("net","连接到",155)),False,7)
        ttk.Label(right,text="等电位引脚与源文件位置").pack(anchor="w")
        self.devices=self.tree(right,(("device","实例",160),("pin","引脚",60),("src","位置",140)),False,8)
        self.devices.bind("<Double-Button-1>",lambda e:source_view(self))
        self.ids={}
        self.path_of={}
        for i,(path,scope) in enumerate(graph.scopes.items()):
            key=str(i)
            self.ids[path]=key
            self.path_of[key]=path
            parent=self.ids[path[:-1]] if path else ""
            name=f"{path[-1]} · {scope.cell.name}" if path else scope.cell.name
            self.scopes.insert(parent,"end",iid=key,text=name,open=len(path)<2)
        self.scopes.bind("<<TreeviewSelect>>",self.scope_changed)
        self.nodes.bind("<<TreeviewSelect>>",self.net_changed)
        self.nodes.bind("<Double-Button-1>",lambda e:self.to_wave())
        self.update_waves()
        self.select_path(())
        self.message.set("按网名匹配当前数据集（支持 V(node)、/ 实例路径和点分路径）。"+
                         (" 部分声明未展开："+"；".join(graph.notes[:3]) if graph.notes else ""))

    @staticmethod
    def tree(parent,columns,branch,height=10):
        box=ttk.Frame(parent);box.pack(fill="both",expand=True)
        tree=ttk.Treeview(box,columns=[k for k,_,_ in columns],
                          show="tree" if branch else "headings",selectmode="browse",height=height)
        for k,label,width in columns:
            tree.heading(k,text=label)
            tree.column(k,width=width,minwidth=45)
        scroll=ttk.Scrollbar(box,command=tree.yview);scroll.pack(side="right",fill="y")
        tree.configure(yscrollcommand=scroll.set)
        tree.pack(side="left",fill="both",expand=True)
        return tree

    def update_waves(self):
        new=self.viewer.data is not self.wave_data
        old=self.wave.current()
        self.wave_data=self.viewer.data
        self.wave.configure(values=[f"{i+1} · {s.name}" for i,s in enumerate(self.wave_data.signals)])
        if self.wave_data.signals:
            selected=self.viewer.browser.rows() or self.viewer.selected_indices() or [0]
            self.wave.current(selected[0] if new or old<0 or old>=len(self.wave_data.signals) else old)

    def select_path(self,path,target=None):
        key=self.ids[path]
        self.scopes.selection_set(key);self.scopes.see(key)
        self.set_nodes(path)
        if target is not None and target.casefold() in self.local_ids:
            row=self.local_ids[target.casefold()]
            self.nodes.selection_set(row);self.nodes.see(row)
            self.net_changed()

    def set_nodes(self,path):
        if path==self.path:
            return
        self.path=path
        self.current_local=None
        self.nodes.delete(*self.nodes.get_children())
        self.devices.delete(*self.devices.get_children())
        self.local_ids={}
        self.local_names={}
        for i,(key,(name,net)) in enumerate(sorted(self.graph.scopes[path].nets.items())):
            index=str(i)
            self.nodes.insert("","end",iid=index,values=(name,"/".join(net)))
            self.local_ids[key]=index;self.local_names[index]=key

    def scope_changed(self,event=None):
        selected=self.scopes.selection()
        if selected:
            self.set_nodes(self.path_of[selected[0]])

    def net_changed(self,event=None):
        rows=self.nodes.selection()
        self.devices.delete(*self.devices.get_children())
        self.current_local=self.local_names.get(rows[0]) if rows else None
        if self.current_local is not None:
            _,net=self.graph.scopes[self.path].nets[self.current_local]
            for path,dev,pin,source in self.graph.links[net]:
                self.devices.insert("","end",values=("/".join((*path,dev)),pin,source))

    def bind_wave(self, clear=False):
        self.update_waves()
        index = self.wave.current()
        if index < 0 or (self.current_local is None and not clear):
            self.message.set("请选择波形和网表节点。")
            return
        record = self.wave_bindings.setdefault(id(self.wave_data), (self.wave_data, {}))
        bindings = record[1]
        name = self.wave_data.signals[index].name
        if clear:
            if index in bindings:
                del bindings[index]
                self.message.set(f"已清除 {name} 的手动绑定。")
            else:
                self.message.set(f"{name} 没有手动绑定。")
            return
        local, net = self.graph.scopes[self.path].nets[self.current_local]
        bindings[index] = net
        self.message.set(f"已将 {name} 绑定至 {'/'.join((*self.path, local))}。")

    def matched_wave(self, index):
        record = self.wave_bindings.get(id(self.wave_data))
        if record is not None and index in record[1]:
            return {record[1][index]}
        return self.graph.match(self.wave_data.signals[index].name)

    def from_wave(self):
        self.update_waves()
        i=self.wave.current()
        if i<0:
            return
        name=self.wave_data.signals[i].name
        keys=self.matched_wave(i)
        if len(keys)!=1:
            self.message.set(f"{name} 没有匹配网。" if not keys else f"{name} 匹配到多个不同的网，请按实例路径选择。")
            return
        net=next(iter(keys))
        aliases=self.graph.nets[net]
        key=wave_key(name)
        path,local=next(((p,n) for p,n in aliases if norm("/".join((*p,n)))==key),
                        next(((p,n) for p,n in aliases if p==self.path),aliases[0]))
        self.select_path(path,local)
        self.message.set(f"{name} → {'/'.join((*path,local))} · {len(aliases)} 个层级网名")

    def to_wave(self):
        if self.current_local is None:
            self.message.set("请先选择网表节点。")
            return
        local,net=self.graph.scopes[self.path].nets[self.current_local]
        self.update_waves()
        indexes=[i for i in range(len(self.wave_data.signals)) if self.matched_wave(i)=={net}]
        if not indexes:
            self.message.set(f"当前波形数据集没有 {local} 的唯一匹配信号。")
            return
        self.viewer.selected.update(indexes)
        self.viewer.highlighted.update(indexes)
        self.viewer.filter_list(); self.viewer.draw()
        self.message.set("已加入主图："+"、".join(self.viewer.data.signals[i].name for i in indexes))

    def cellname(self,path):
        return self.graph.scopes[path].cell.name if path else self.topcell.get().strip()

    def for_virtuoso(self):
        if self.current_local is None or not self.library.get().strip() or not self.cellname(self.path):
            self.message.set("请先选择节点，并填写 Virtuoso 库名和顶层 cell 名。")
            return
        path=filedialog.asksaveasfilename(parent=self.win,defaultextension=".wvp",filetypes=[("交叉探测","*.wvp")])
        if path:
            try:
                node,_=self.graph.scopes[self.path].nets[self.current_local]
                write_bridge(path,self.library.get().strip(),self.cellname(self.path),node)
                self.message.set('在匹配 cell 的 Virtuoso 原理图窗口载入联动脚本，然后运行 wvsProbeHighlight("选网请求.wvp")。')
            except (ValueError,OSError) as exc:
                self.message.set(str(exc))

    def from_virtuoso(self):
        path=filedialog.askopenfilename(parent=self.win,filetypes=[("交叉探测","*.wvp")])
        if not path:
            return
        try:
            lib,cell,net=read_bridge(path)
            if self.library.get().strip() and self.library.get().strip()!=lib:
                raise ValueError("选网记录中的库名不匹配。")
            matches=[(p,s.nets[net.casefold()][1]) for p,s in self.graph.scopes.items()
                     if self.cellname(p).casefold()==cell.casefold() and net.casefold() in s.nets]
            if not matches:
                raise ValueError("当前网表没有匹配的 cell 和网名。")
            if len({n for p,n in matches})>1 and self.path not in {p for p,n in matches}:
                raise ValueError(f"该 cell 有多个实例，请先在左侧选定实例，再读取选网。")
            target=next((p for p,n in matches if p==self.path),matches[0][0])
            self.select_path(target,net)
            self.to_wave()
        except (OSError,ValueError) as exc:
            self.message.set(str(exc))

    def save_skill(self):
        path=filedialog.asksaveasfilename(parent=self.win,initialfile="waveform_probe.il",defaultextension=".il")
        if path:
            try:
                text=Path(__file__).with_name("waveform_probe.il").read_text()
                with write_text_atomically(path) as stream:
                    stream.write(text)
                self.message.set('在自己的 Virtuoso CIW 中 load("waveform_probe.il")。选择原理图连线后，用 wvsProbeExport("selected.wvp") 导出。')
            except OSError as exc:
                self.message.set(str(exc))
