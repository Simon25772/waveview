"""Frequency-domain power waves of a linear HSPICE-style two-port circuit."""
from dataclasses import dataclass,replace
import math
from pathlib import Path
import re
import shlex
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from design_rc import _dense
from flat_spice import environments
from hspice_measure import scalar
from netlist_probe import _ASSIGN, _cards, _parameters, read_netlist
from workspace_io import write_text_atomically


def import_deck(path):
    """Embed includes in a portable runset, resolving paths at their original directories."""
    notes=[]
    from collections import defaultdict
    cards=list(_cards(Path(path),(),notes,defaultdict(list)))
    if notes:raise ValueError("; ".join(notes))
    # Standard SPICE reserves the first physical line for a title. Preserve explicit
    # port/directive entries from compact netlists which omit the title card.
    title=f"{Path(path).name}:1"
    if cards and cards[0][0]==title:
        words=cards[0][1].split()
        if not words[0].startswith(".") and "port" not in _parameters(cards[0][1]):
            cards=cards[1:]
    return "* "+Path(path).name+"\n"+"\n".join(text for _,text in cards)+"\n"


@dataclass
class Result:
    frequency: list
    scattering: list   # per frequency: S11, S12, S21, S22
    refs: tuple
    filename: str=""

    def dataset(self):
        from touchstone_import import _plots
        rows=[]
        for f,values in zip(self.frequency,self.scattering):
            rows.append([f,*[part for v in values for part in (v.real,v.imag)]])
        return _plots(2,1.,"ri","s",self.refs,((1,1),(1,2),(2,1),(2,2)),False,
                      rows,[],False,self.refs[0])[0][1]

    def write(self,path):
        same=self.refs[0]==self.refs[1]
        with write_text_atomically(path) as out:
            if not same:out.write("[Version] 2.0\n")
            out.write(f"# Hz S RI R {self.refs[0]:.17g}\n")
            if not same:
                out.write(f"[Number of Ports] 2\n[Two-Port Data Order] 21_12\n[Number of Frequencies] {len(self.frequency)}\n")
                out.write(f"[Reference] {self.refs[0]:.17g} {self.refs[1]:.17g}\n[Network Data]\n")
            for f,(a,b,c,d) in zip(self.frequency,self.scattering):
                row=[f,*[v for z in (a,c,b,d) for v in (z.real,z.imag)]]
                out.write(" ".join(format(v,".17g") for v in row)+"\n")
            if not same:out.write("[End]\n")


class Deck:
    def __init__(self,text):
        from collections import defaultdict
        self.port_cards={}
        self.sweep=None
        self.text=text
        with TemporaryDirectory() as tmp:
            raw=Path(tmp)/"input.sp"
            raw.write_text(text,encoding="utf-8")
            notes=[]
            kept=["* Two-port circuit"]
            subckt=0
            # Includes have already been resolved by the import button. Pasted runsets
            # must contain the complete circuit so that replay is independent of cwd.
            if re.search(r"^\s*\.(inc|include)\s",text,re.I|re.M):
                raise ValueError("请使用「导入网表」展开 include，或在运行集中提供完整电路。")
            for source,line in _cards(raw,(),notes,defaultdict(list)):
                fields=line.split()
                name=fields[0].lower()
                if name==".subckt":subckt+=1
                if name==".ends":subckt-=1
                if name==".lin":continue
                if name==".end":break
                if name==".ac":
                    if len(fields)==5:self.sweep=fields[1:]
                    continue
                if name.startswith("p") and not name.startswith(".") and "port" in _parameters(line):
                    if subckt or len(fields)<4:raise ValueError("两个测量端口须位于顶层。")
                    params=_parameters(line)
                    tail=line.split(None,3)[3]
                    if set(params)-{"port","z0"} or _ASSIGN.sub("",tail).strip():
                        raise ValueError(f"{fields[0]} 只支持 PORT 和 Z0。")
                    key=int(params["port"])
                    if key not in (1,2) or key in self.port_cards:raise ValueError("需要唯一的 PORT=1 与 PORT=2。")
                    self.port_cards[key]=(fields[1].lower(),fields[2].lower(),params.get("z0","50"))
                    continue
                if name.startswith(".") and name not in (".param",".subckt",".ends",".global",".end",".option",".options",".probe",".print",".save",".title"):
                    raise ValueError(f"线性双端口求解不支持指令 {fields[0]}")
                if name==".title":continue
                if name in (".option",".options"):
                    for word in fields[1:]:
                        if word.partition("=")[0].casefold() not in ("post","numdgt","measdgt","ingold","accurate"):
                            raise ValueError(f"请移除或显式展开未支持的仿真选项 {word}。")
                kept.append(line)
            if notes:raise ValueError("; ".join(notes))
            if set(self.port_cards)!={1,2}:raise ValueError("网表需要 P1 in 0 PORT=1 Z0=50 与 P2 out 0 PORT=2 Z0=50 等两条端口卡。")
            raw.write_text("\n".join(kept)+"\n")
            self.graph=read_netlist(raw)
        if self.graph.notes:raise ValueError("; ".join(self.graph.notes[:4]))
        self.params=self.graph.scopes[()].cell.parameters.copy()

    def compile(self,overrides):
        unknown=set(overrides)-set(self.params)
        if unknown:raise ValueError("角点含未定义的顶层 .param 参数 "+", ".join(sorted(unknown)))
        graph=self.graph
        root=graph.scopes[()]
        params={**self.params,**{k:repr(v) for k,v in overrides.items()}}
        scopes={**graph.scopes,():replace(root,cell=replace(root.cell,parameters=params))}
        envs=environments(SimpleNamespace(scopes=scopes,instances=graph.instances))
        keys={key:i for i,key in enumerate(n for n in graph.nets if n!=("0",))}
        keys[("0",)]=-1
        ports=[]
        references=[]
        for a,b,ref in (self.port_cards[k] for k in (1,2)):
            def port_node(n):
                if n=="0":return -1
                if (n,) not in keys:raise ValueError("端口连接的顶层节点不存在 "+n)
                return keys[(n,)]
            terminals=port_node(a),port_node(b)
            z=scalar(ref,envs[()])
            if terminals[0]==terminals[1] or not math.isfinite(z) or z<=0:
                raise ValueError("每个端口需要两个不同节点和正实数参考阻抗。")
            ports.append(terminals);references.append(z)
        elements=[]
        size=len(keys)-1
        for path,scope in graph.scopes.items():
            env=envs[path]
            for dev in scope.cell.devices:
                if not dev.pins:continue
                kind=dev.master
                nodes=tuple(keys[scope.nets[n.casefold()][1]] for n in dev.nodes)
                if kind in ("R","C","L"):
                    # Reuse the strict SPICE syntax validator; never discard model/temperature options.
                    from flat_spice import _value_tail
                    tail=dev.statement.split(None,3)[-1]
                    resolved=_value_tail(tail,env,kind).split()
                    value=float(resolved[0])
                    mult=next((float(p[2:]) for p in resolved[1:] if p.startswith("M=")),1.)
                    if value<0 or mult<=0:raise ValueError(f"{dev.name} 的被动参数无效。")
                    value=value*mult if kind=="C" else value/mult
                    if kind=="C" and value==0:continue
                    if kind in ("R","L") and not value:
                        elements.append(("V",(*nodes,size),0.))
                        size+=1
                    else:elements.append((kind,nodes,value))
                elif kind in ("E","G"):
                    fields=shlex.split(dev.statement)
                    if len(fields)!=6:raise ValueError(f"{dev.name} 支持常数线性增益。")
                    gain=scalar(fields[-1],env)
                    if kind=="E":
                        nodes=(*nodes,size);size+=1
                    elements.append((kind,nodes,gain))
                elif kind=="T":
                    tail=dev.statement.split(None,5)[-1]
                    if set(dev.parameters)!={"z0","td"} or _ASSIGN.sub("",tail).strip():
                        raise ValueError(f"{dev.name} 需要 Z0 和 TD 表示理想无损传输线。")
                    z0=scalar(dev.parameters["z0"],env);td=scalar(dev.parameters["td"],env)
                    if z0<=0 or td<0:raise ValueError("传输线阻抗须为正，延时须非负。")
                    elements.append((kind,(*nodes,size,size+1),(z0,td)));size+=2
                else:
                    raise ValueError(f"{dev.name} 属于 {kind}，当前线性求解支持 R/C/L、E/G 和理想 T 线。")
        if size>96:raise ValueError("当前双端口求解器最多支持 96 个节点及辅助电流未知量。")
        return Circuit(size,elements,ports,tuple(references))


@dataclass
class Circuit:
    size: int
    components: list
    ports: list
    refs: tuple

    def at(self,f):
        if f<=0 or not math.isfinite(f):raise ValueError("AC 频率须为正且有限。")
        omega=math.tau*f
        rows=[{} for _ in range(self.size)]
        def put(i,j,v):
            if i>=0 and j>=0:rows[i][j]=rows[i].get(j,0)+v
        def pair(row,a,b,k):
            put(row,a,k);put(row,b,-k)
        def branch(a,b,c,d,k):
            pair(a,c,d,k);pair(b,c,d,-k)
        for (a,b),r in zip(self.ports,self.refs):branch(a,b,a,b,1/r)
        for kind,n,v in self.components:
            a,b,*extra=n
            if kind in ("R","C","L"):
                y=1/v if kind=="R" else 1j*omega*v if kind=="C" else 1/(1j*omega*v)
                branch(a,b,a,b,y)
            elif kind=="G":branch(a,b,*extra,v)
            elif kind in ("V","E"):
                i=extra[-1]
                put(a,i,1);put(b,i,-1)
                pair(i,a,b,1)
                if kind=="E":pair(i,*extra[:2],-v)
            else:
                c,d,i,j=extra
                z,delay=v
                co=math.cos(omega*delay);js=1j*math.sin(omega*delay)
                # [V1, I1] = ABCD [V2, -I2]. This stays finite at half wavelengths.
                put(a,i,1);put(b,i,-1);put(c,j,1);put(d,j,-1)
                pair(i,a,b,1);pair(i,c,d,-co);put(i,j,z*js)
                put(j,i,1);pair(j,c,d,-js/z);put(j,j,co)
        cols=[]
        for drive,((a,b),r) in enumerate(zip(self.ports,self.refs)):
            rhs=[0j]*self.size
            current=2/math.sqrt(r)
            if a>=0:rhs[a]+=current
            if b>=0:rhs[b]-=current
            x=_dense(rows,rhs)
            norm=max(abs(v) for v in rhs)
            residual=max(abs(sum(value*x[j] for j,value in row.items())-rhs[i]) for i,row in enumerate(rows))
            if not math.isfinite(residual) or residual>2e-8*norm:raise ValueError(f"{f:g} Hz 处节点矩阵病态。")
            x.append(0j)  # -1 indexes the reference node.
            cols.append([(x[a]-x[b])/math.sqrt(z)-int(k==drive) for k,((a,b),z) in enumerate(zip(self.ports,self.refs))])
        return tuple(cols[j][i] for i in (0,1) for j in (0,1))


def frequencies(start,stop,count,spacing):
    if type(count) is not int or not 2<=count<=20001 or not all(map(math.isfinite,(start,stop))) or not 0<start<stop:
        raise ValueError("频率范围须为正且递增，点数 2 至 20001。")
    if spacing not in ("linear","log"):raise ValueError("横轴应为 linear 或 log。")
    values=[start+(stop-start)*(i/(count-1)) if spacing=="linear" else
            math.exp(math.log(start)+(math.log(stop)-math.log(start))*(i/(count-1))) for i in range(count)]
    values[0],values[-1]=start,stop
    return values
