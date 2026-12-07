"""Two-port network matrix conversion and dataset-aware RF equation operators."""
import cmath
import math
import re
from formula_math import Wave
from rf_circles import NOISE_OPS,RF_SWEEP_NAMES,noise_result,family_circles

RF_FUNCTIONS=set("sp zp yp hp zm vswr kf b1f mu1 mu2 ga gp gt gmsg gmax gumx".split())
PARAMETERS=("S","Z","Y","H","G")
RF_FUNCTIONS.update(NOISE_OPS | RF_SWEEP_NAMES)
PORTS=((1,1),(1,2),(2,1),(2,2))
_EYE=((1.,0.),(0.,1.))


def right_divide(output,drive):
    """Return output @ inverse(drive) for two-row voltage/current mappings."""
    (a,b),(c,d)=drive
    determinant=a*d-b*c
    if not determinant:
        raise ValueError("所选网络表示在该频点奇异")
    return tuple(((u*d-v*c)/determinant,(v*a-u*b)/determinant) for u,v in output)


def impedance_pair(values):
    if len(values)!=2 or any(type(v) not in (float,int) or not math.isfinite(v) or v<=0 for v in values):
        raise ValueError("两个参考阻抗均须为有限正电阻 (Ω)")
    return tuple(values)


def convert_matrix(matrix,source,target,refs=(50.,50.),target_refs=None):
    """Convert V/I representations using real positive per-port power-wave references."""
    target_refs=refs if target_refs is None else target_refs
    if source not in PARAMETERS or target not in PARAMETERS:
        raise ValueError("支持 S、Z、Y、H、G 双端口网络")
    if source==target and (source!="S" or refs==target_refs):
        return matrix
    if source=="S":
        roots=[math.sqrt(z) for z in impedance_pair(refs)]
        v=tuple(tuple(roots[i]*(_EYE[i][j]+matrix[i][j]) for j in range(2)) for i in range(2))
        current=tuple(tuple((_EYE[i][j]-matrix[i][j])/roots[i] for j in range(2)) for i in range(2))
    elif source=="Z":
        v,current=matrix,_EYE
    elif source=="Y":
        v,current=_EYE,matrix
    elif source=="H":
        v,current=(matrix[0],_EYE[1]),(_EYE[0],matrix[1])
    else:
        v,current=(_EYE[0],matrix[1]),(matrix[0],_EYE[1])
    if target=="S":
        r=[math.sqrt(z) for z in impedance_pair(target_refs)]
        incident=tuple(tuple(v[i][j]/r[i]+current[i][j]*r[i] for j in range(2)) for i in range(2))
        reflected=tuple(tuple(v[i][j]/r[i]-current[i][j]*r[i] for j in range(2)) for i in range(2))
        return right_divide(reflected,incident)
    if target=="Z": return right_divide(v,current)
    if target=="Y": return right_divide(current,v)
    if target=="H": return right_divide((v[0],current[1]),(current[0],v[1]))
    return right_divide((current[0],v[1]),(v[0],current[1]))


def standard_invariants(a,b,c,d):
    delta=a*d-b*c
    coupling=abs(b*c)
    k=(1-abs(a)**2-abs(d)**2+abs(delta)**2)/(2*coupling) if coupling else None
    ratio=abs(c/b) if b else None
    mag=ratio/(k+math.sqrt(k-1)*math.sqrt(k+1)) if k is not None and k>1 else None
    return delta,k,ratio,mag


def compatibility_gain(op,a,b,c,d):
    delta,k,ratio,mag=standard_invariants(a,b,c,d)
    if op=="kf": return math.inf if k is None else k
    if op=="b1f": return 1+abs(a)**2-abs(d)**2-abs(delta)**2
    if op=="gmsg": return ratio if ratio is not None else math.inf
    if op=="gmax": return mag if mag is not None else (ratio if ratio is not None else math.inf)
    if op in ("mu1","mu2"):
        # Native S-2021.09 equation output is complex. The RF panel separately
        # reports real Edwards–Sinsky source/load stability factors.
        return (1-abs(a if op=="mu1" else d)**2)/(abs(d-delta*a)+b*c)
    if op=="gumx": return abs(c)**2/((1-abs(a)**2)*(1-abs(d)**2))
    if op=="gt": return abs(c)**2
    if op=="gp": return abs(c)**2/(1-abs(a)**2)
    if op=="ga": return abs(c)**2/(1-abs(d)**2)
    raise ValueError(f"不支持 RF 函数 {op}")


def network_channels(data):
    groups={}
    for sig in data.signals:
        m=re.fullmatch(r"([SZYHG])\((\d+),\s*(\d+)\) · (Re|Im)",sig.name,re.I)
        if m:
            groups.setdefault(m[1].upper(),{}).setdefault((int(m[2]),int(m[3])),{})[m[4].lower()]=sig
    return groups


class Network:
    def __init__(self,data):
        groups=network_channels(data)
        complete=[name for name,items in groups.items() if set(items)==set(PORTS) and
                  all(set(parts)=={"re","im"} for parts in items.values())]
        if len(complete)!=1:
            raise ValueError("请选择含完整 S、Z、Y、H 或 G 双端口矩阵的单个数据集")
        self.source=complete[0]
        self.channels=[groups[self.source][p][q] for p in PORTS for q in ("re","im")]
        self.x=self.channels[0].time
        if not self.x or any(s.time is not self.x and list(s.time)!=list(self.x) for s in self.channels):
            raise ValueError("端口参数须使用同一频率采样网格")
        self.refs=impedance_pair(getattr(data,"port_impedances",()) or (50.,50.))
        self.unit=data.unit

    def matrices(self,target,source_refs=None,target_refs=None):
        cols=[s.values for s in self.channels]
        for i,row in enumerate(zip(*cols)):
            values=[complex(a,b) for a,b in zip(row[::2],row[1::2])]
            if not all(cmath.isfinite(z) for z in values):
                yield ((complex(math.nan),)*2,)*2
                continue
            try:
                yield convert_matrix((tuple(values[:2]),tuple(values[2:])),self.source,target,
                                     source_refs or self.refs,target_refs or self.refs)
            except (ArithmeticError,ValueError) as e:
                raise ValueError(f"{self.x[i]:.9g} {self.unit} 处转换失败：{e}") from e


def port(value):
    if type(value) not in (float,int) or value not in (1,2): raise ValueError("双端口索引须为 1 或 2")
    return int(value)-1


def rf_wave(dataset,op,args):
    if op not in RF_FUNCTIONS:
        raise ValueError(f"不支持的 RF 方程 {op}")
    if op in RF_SWEEP_NAMES:return family_circles(dataset,op,args)
    if op in NOISE_OPS:return noise_result(dataset,op,args)
    net=Network(dataset)
    if op in ("sp","zp","yp","hp","zm","vswr"):
        low=1 if op in ("zm","vswr") else 2
        high=3 if op in ("zp","yp","hp") else low
        if not low<=len(args)<=high:
            raise ValueError(f"rf('{op}') 的端口或阻抗参数不完整")
        i=port(args[0])
        j=port(args[1]) if low==2 else i
        kind="S" if op=="vswr" else op[0].upper()
        refs=impedance_pair((args[2],args[2])) if len(args)==3 else net.refs
        values=[m[i][j] for m in net.matrices(kind,source_refs=refs)]
        if op=="vswr":
            values=[(1+abs(v))/(1-abs(v)) if abs(v)!=1 else math.inf for v in values]
    else:
        count={"ga":1,"gt":1,"gp":2}.get(op,0)
        if len(args)!=count or any(type(v) not in (float,int) or not math.isfinite(v) or v<=0 for v in args):
            raise ValueError(f"rf('{op}') 需要 {count} 个有效的实数阻抗参数")
        values=[]
        for (a,b),(c,d) in net.matrices("S"):
            try:
                values.append(compatibility_gain(op,a,b,c,d))
            except ArithmeticError:
                values.append(math.nan)
    return Wave(net.x,values,axis_unit=net.unit)


def converted_dataset(data,target,refs):
    from waveview import Dataset,Signal
    net=Network(data)
    refs=impedance_pair(refs)
    values=[[] for _ in range(8)]
    for matrix in net.matrices(target,target_refs=refs):
        for n,(i,j) in enumerate(PORTS):
            value=matrix[i-1][j-1]
            values[2*n].append(value.real)
            values[2*n+1].append(value.imag)
    signals=[Signal(f"{target}({i},{j}) · {suffix}",net.x,values[2*n+k])
             for n,(i,j) in enumerate(PORTS) for k,suffix in enumerate(("Re","Im"))]
    return Dataset(signals,data.start,data.end,data.unit,port_impedances=refs)


def open_conversion(viewer,data):
    import tkinter as tk
    from tkinter import ttk
    win=tk.Toplevel(viewer.root)
    win.title("双端口网络矩阵转换")
    body=ttk.Frame(win,padding=12)
    body.pack(fill="both",expand=True)
    status=tk.StringVar(win)
    try:
        net=Network(data)
    except ValueError as exc:
        ttk.Label(body,text=str(exc)).pack()
        return win
    ttk.Label(body,text=f"输入 {net.source} 矩阵，参考阻抗 {net.refs[0]:g} / {net.refs[1]:g} Ω").grid(
        row=0,columnspan=2,sticky="w",pady=5)
    kind=ttk.Combobox(body,values=PARAMETERS,state="readonly",width=10)
    kind.set("Z" if net.source=="S" else "S")
    ttk.Label(body,text="输出参数").grid(row=1,column=0,sticky="w")
    kind.grid(row=1,column=1,sticky="w")
    fields=[]
    for i,z in enumerate(net.refs):
        ttk.Label(body,text=f"新网络端口 {i+1} 参考阻抗 (Ω)").grid(row=2+i,column=0,sticky="w")
        box=ttk.Entry(body,width=12)
        box.insert(0,f"{z:g}")
        box.grid(row=2+i,column=1)
        fields.append(box)
    ttk.Label(body,textvariable=status,wraplength=370).grid(row=4,columnspan=2)
    def apply():
        try:
            result=converted_dataset(data,kind.get(),tuple(float(f.get()) for f in fields))
            viewer.load(result,f"网络矩阵 · {net.source} → {kind.get()}")
            win.destroy()
        except (ValueError,ArithmeticError) as exc:
            status.set(str(exc))
    ttk.Button(body,text="打开转换后的数据集",command=apply).grid(row=5,columnspan=2,pady=5)
    return win
