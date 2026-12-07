"""Harmonic-balance sweep projections, output power and extrapolated compression/IPn."""
import ast
import bisect
import math

from formula_math import Wave,WaveFamily,convert
from frequency_metrics import complex_pairs,complex_signal

HARMONIC_NAMES={"imProd","ipnhVRI","ipnhVRICurves","dBCPhVRI","dBCPVRICurves"}
HARMONIC_OPS={name.lower() for name in HARMONIC_NAMES}
PROJECTIONS={"improd","signalatfreq","get_harmonic_freq"}


def named_source(node,signals):
    if isinstance(node,ast.Name) and node.id in signals:return signals[node.id]
    return None


def lookup(d,name):
    matches=[s for s in d.signals if s.name==name]
    if len(matches)==1:return matches[0]
    if not matches and (pair:=complex_pairs(d).get(name)):return complex_signal(name,pair)
    raise ValueError(f"扫描轨迹中缺少唯一信号 {name}")


def harmonic_value(data,signal,orders):
    columns=[]
    for k in range(len(orders)):
        columns.append(lookup(data,f"n{k}").values)
    indices=[i for i,row in enumerate(zip(*columns)) if tuple(row)==orders]
    if len(indices)!=1:
        raise ValueError(f"谐波索引 {orders} 匹配到 {len(indices)} 个频点")
    return signal.values[indices[0]]


def order_vector(value):
    if isinstance(value,str):
        try:parts=[float(p) for p in value.split()]
        except ValueError as err:raise ValueError("谐波索引须为空格分隔的整数") from err
    else:parts=[value]
    if not parts or any(type(n) not in (int,float) or not math.isfinite(n) or n!=int(n) for n in parts):
        raise ValueError("谐波索引须为空格分隔的整数")
    return tuple(int(n) for n in parts)


def watt(dbm):return 10**((dbm-30)/10)


def dbm(power):
    if not math.isfinite(power) or power<=0:raise ValueError("对数功率需要正的有限值")
    return 10*math.log10(power)+30


def sweep_values(runs,name):
    raw=[d.sweep_parameters[name] for d in runs]
    physical=[watt(x) for x in raw] if "dbm" in name.lower() else raw
    return raw,physical


def projections(op,name,args,runs,param):
    from formula_dsp import number,options
    if op=="improd":
        f,selector=options(args,[None,param],1)
        if selector not in runs[0].sweep_parameters:raise ValueError("扫描数据中找不到参数 "+str(selector))
        param=selector
        _,x=sweep_values(runs,param)
        f=number(f)
        result=[]
        for d in runs:
            w=convert(lookup(d,name),d.end,d.unit)
            mags=w.trace(w.time,[abs(v) for v in w.values])
            result.append(mags.at(f))
    elif op=="get_harmonic_freq":
        k,=options(args,[None],1)
        k=int(number(k))
        if not all(0<=k<len(lookup(d,name).time) for d in runs):raise ValueError("谐波索引超出范围")
        return Wave(list(range(1,len(runs)+1)),[lookup(d,name).time[k] for d in runs],axis_unit="index")
    else:
        f,=options(args,[-1.],0)
        f=number(f)
        curves=[convert(lookup(d,name),d.end,d.unit) for d in runs]
        x=[d.sweep_parameters[param] for d in runs]
        if f<0:return WaveFamily(tuple(f"{param}={v:.12g}" for v in x),curves)
        result=[]
        for w in curves:
            j=bisect.bisect_left(w.time,f)
            i=min(range(max(0,j-1),min(j+1,len(w.time))),key=lambda k:abs(w.time[k]-f))
            result.append(w.values[i])
    xy=sorted(zip(x,result),key=lambda pair:pair[0])
    return Wave([a for a,_ in xy],[b for _,b in xy],axis_unit="W" if op=="improd" and "dbm" in param.lower() else param)


def amplitude_curves(datasets,voltage,current,order,r,using_current):
    values=[]
    for data in datasets:
        v=harmonic_value(data,lookup(data,voltage),order)
        if using_current and current:
            i=harmonic_value(data,lookup(data,current),order)
            power=.5*(v*i.conjugate()).real
        else:
            power=.5*abs(v)**2/r
        values.append(dbm(power))
    return values


def reference(x,power,anchor,units):
    anchor=(x[0] if anchor is None else float(anchor) if units=="dbm" else dbm(float(anchor)))
    w=Wave(x,power)
    y=w.at(min(x[-1],max(x[0],anchor)))
    return anchor,y


def vri(op,name,args,runs,param):
    from formula_dsp import options,number,choice
    ip=op.startswith("ipn")
    curves=op.endswith("curves")
    if ip:
        defaults=[None,None,None,50.,1.,3.,None,None,"dbm"]
        order1,order2,current,r,m1,m2,anchor1,anchor2,units,*referred=options(args,defaults+([] if curves else ["input"]),2)
        m1,m2=number(m1),number(m2)
        if m1==m2:raise ValueError("两条外推直线的阶数须不同")
    else:
        defaults=[None,None,50.,1.,None,"dbm","power"]
        order1,current,r,drop,anchor1,units,style,*referred=options(args,defaults+([] if curves else ["input"]),1)
        drop=number(drop)
        choice(style,("power","gain"))
    if referred:choice(referred[0],("input","output"))
    units=choice(units,("dbm","w","none"))
    r=number(r)
    if r<=0:raise ValueError("负载电阻须为正")
    _,power_in=sweep_values(runs,param)
    sorted_rows=sorted(zip(power_in,runs),key=lambda pair:pair[0])
    x=[v if units=="dbm" else dbm(v) for v,_ in sorted_rows]
    if any(a>=b for a,b in zip(x,x[1:])):raise ValueError("输入功率扫描须有唯一的坐标")
    datasets=[d for _,d in sorted_rows]
    p=amplitude_curves(datasets,name,current,order_vector(order1),r,not ip)
    axis=param if units=="dbm" else "dBm"
    left,y1=reference(x,p,anchor1,units)
    if ip:
        p2=amplitude_curves(datasets,name,current,order_vector(order2),r,False)
        right,y2=reference(x,p2,anchor2,units)
        b1,b2=y1-m1*left,y2-m2*right
        cross=(b1-b2)/(m2-m1)
        out=m1*cross+b1
        if not curves:return watt(cross if referred[0]=="input" else out)
        def line(slope,intercept):
            xx=sorted((x[0],cross))
            return Wave(xx,[slope*v+intercept for v in xx],axis_unit=axis)
        return WaveFamily(("基波功率","互调功率","基波外推","互调外推"),
                          [Wave(x,p,axis_unit=axis),Wave(x,p2,axis_unit=axis),line(m1,b1),line(m2,b2)])
    ideal_intercept=y1-left-drop
    measured=[y-v for v,y in zip(x,p)] if style=="gain" else p
    def ideal(v):return ideal_intercept+(v if style=="power" else 0.)
    if curves:
        xx=[min(x[-1],max(x[0],left)),x[-1]]
        return WaveFamily(("测量","外推"),[Wave(x,measured,axis_unit=axis),Wave(xx,[ideal(v) for v in xx],axis_unit=axis)])
    diff=[y-ideal(v) for v,y in zip(x,measured)]
    for i,(a,b) in enumerate(zip(diff,diff[1:])):
        if a!=b and a*b<=0:
            t=-a/(b-a);v=x[i]+t*(x[i+1]-x[i])
            if referred[0]=="input":return v
            if style=="gain":raise ValueError("输出压缩功率请使用 power 格式")
            return ideal(v)
    raise ValueError("扫描区间未穿越增益压缩阈值")


def harmonic_call(op,node,ev,signals,data):
    if not node.args:return NotImplemented
    source=named_source(node.args[0],signals)
    if source is None and isinstance(node.args[0],ast.Constant) and isinstance(node.args[0].value,str):
        source=lookup(data,node.args[0].value)
    group=getattr(source,"sweep_family",None) or getattr(data,"sweep_family",None)
    if not group or source is None:
        if op in HARMONIC_OPS:raise ValueError("需要一组参数扫描的频谱数据")
        return NotImplemented
    if len(group[0].sweep_parameters)!=1:raise ValueError("请提取一个独立扫描变量的谐波响应")
    if node.keywords:raise ValueError("谐波方程采用位置参数")
    args=[]
    for a in node.args[1:]:
        operand=named_source(a,signals)
        if operand:args.append(operand.name)
        elif isinstance(a,ast.Constant) and isinstance(a.value,str):args.append(a.value)
        elif isinstance(a,ast.Name):args.append(a.id.lower())
        else:args.append(ev(a))
    param=next(iter(group[0].sweep_parameters))
    if op in PROJECTIONS:return projections(op,source.name,args,group,param)
    return vri(op,source.name,[s.lower() if isinstance(s,str) and s.lower() in ("dbm","w","none","power","gain","input","output") else s for s in args],group,param)
