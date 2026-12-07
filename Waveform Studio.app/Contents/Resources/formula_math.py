"""Evaluate scalar and sampled formula nodes, preserving each subexpression's X grid."""
import ast
import bisect
import cmath
from dataclasses import dataclass
import math
import operator
import statistics

from analysis_tools import TIME_SCALE
from monitors import interval_stats,crossings


@dataclass
class Wave:
    time: list
    values: list
    kind: str = "analog"
    axis_unit: str | None = None
    logic: object = None

    def trace(self,t,y):
        return Wave(t,y,axis_unit=self.axis_unit)

    def at(self,x,left=False):
        t,y=self.time,self.values
        if left:
            j=bisect.bisect_left(t,x)
            if j<len(t) and t[j]==x:
                return y[j]
        i=bisect.bisect_right(t,x)-1
        if i<0 or x>t[-1]:
            return math.nan
        if t[i]==x or i+1>=len(t):
            return y[i]
        f=(x-t[i])/(t[i+1]-t[i])
        return (1-f)*y[i]+f*y[i+1]


@dataclass
class WaveFamily:
    """A named collection of sampled traces with independent grids."""
    labels: tuple
    members: list


def map_family(fn,args):
    family=next(a for a in args if isinstance(a,WaveFamily))
    if any(a.labels!=family.labels for a in args if isinstance(a,WaveFamily)):
        raise ValueError("两组波形的曲线名称和顺序须一致")
    results=[fn([a.members[i] if isinstance(a,WaveFamily) else a for a in args])
             for i in range(len(family.labels))]
    if all(isinstance(value,Wave) for value in results):
        return WaveFamily(family.labels,results)
    if all(isinstance(value,(float,int,complex)) for value in results):
        return Wave(list(range(1,len(results)+1)),results,axis_unit="index")
    raise ValueError("每条曲线需要返回相同类型的结果")


def convert(sig,end,unit=None):
    if hasattr(sig,"family_members"):
        return WaveFamily(sig.family_labels,[convert(part,end,unit) for part in sig.family_members])
    axis_unit=getattr(sig,"axis_unit",None) or unit
    end=getattr(sig,"source_end",end)
    if not sig.time:
        raise ValueError("波形没有采样点")
    if axis_unit!=unit and unit in TIME_SCALE and axis_unit in TIME_SCALE:
        from copy import copy
        sig=copy(sig)
        factor=TIME_SCALE[axis_unit]/TIME_SCALE[unit]
        sig.time=[x*factor for x in sig.time]
        end*=factor
        axis_unit=unit
    if sig.kind in ("analog","complex"):
        return Wave(sig.time,sig.values,axis_unit=axis_unit)
    t,y=[],[]
    for i,(x,v) in enumerate(zip(sig.time,sig.values)):
        if i:
            t.append(x)
            y.append(y[-1])
        t.append(x)
        y.append(math.nan if any(c not in "01" for c in v) else float(int(v,2)))
    if t[-1]<end:
        t.append(end)
        y.append(y[-1])
    return Wave(t,y,axis_unit=axis_unit,logic=sig)


def safe(fn,*args):
    if not all(cmath.isfinite(v) for v in args):
        return math.nan
    try:
        result=fn(*args)
        return result if cmath.isfinite(result) else math.nan
    except (ArithmeticError,ValueError,TypeError):
        return math.nan


def combine(fn,*args,allow_unknown=False):
    if any(isinstance(a,WaveFamily) for a in args):
        return map_family(lambda row:combine(fn,*row,allow_unknown=allow_unknown),args)
    waves=[v for v in args if isinstance(v,Wave)]
    calc=fn if allow_unknown else lambda *v:safe(fn,*v)
    if not waves:
        return calc(*args)
    if len({w.axis_unit for w in waves if w.axis_unit is not None})>1:
        raise ValueError("波形横轴单位不一致")
    if all(w.time is waves[0].time for w in waves):
        t=waves[0].time
        return waves[0].trace(t,[calc(*(v.values[i] if isinstance(v,Wave) else v for v in args)) for i in range(len(t))])
    knots,jumps=set(),set()
    for v in waves:
        for i,x in enumerate(v.time):
            knots.add(x)
            if i and v.time[i-1]==x:
                jumps.add(x)
    t,y=[],[]
    for x in sorted(knots):
        for left in ((True,False) if x in jumps else (False,)):
            t.append(x)
            y.append(calc(*(v.at(min(v.time[-1],max(v.time[0],x)),left)
                            if isinstance(v,Wave) else v for v in args)))
    return waves[0].trace(t,y)


def crop(w,a,b):
    lo,hi=max(a,w.time[0]),min(b,w.time[-1])
    if lo>hi:
        raise ValueError("所选区间与波形无交集")
    s=bisect.bisect_right(w.time,lo)
    e=bisect.bisect_right(w.time,hi)
    t,v=[lo,*w.time[s:e]],[w.at(lo),*w.values[s:e]]
    if t[-1]<hi:
        t.append(hi)
        v.append(w.at(hi))
    return w.trace(t,v)


def running(w,op,scale):
    v=w.values
    t=w.time
    if op=="derivative":
        if len(t)<2:
            raise ValueError("求导至少需要两个采样点")
        def slope(i,j):
            return (v[j]-v[i])/((t[j]-t[i])*scale) if t[j]!=t[i] else math.nan
        segments=[slope(i,i+1) for i in range(len(t)-1)]
        return w.trace(t,[segments[0],*((a+b)/2 for a,b in zip(segments,segments[1:])),segments[-1]])
    area=0.
    y=[v[0] if op=="average" else 0.]
    for i in range(1,len(t)):
        area+=(v[i]+v[i-1])*.5*(t[i]-t[i-1])*scale
        length=(t[i]-t[0])*scale
        y.append(area if op=="integral" else area/length if length else v[i])
    return w.trace(t,y)


_MATH={
    "abs":abs,"mag":abs,"sqrt":math.sqrt,"sin":math.sin,"cos":math.cos,"tan":math.tan,
    "asin":math.asin,"acos":math.acos,"atan":math.atan,"atan2":math.atan2,"sinh":math.sinh,
    "cosh":math.cosh,"tanh":math.tanh,"asinh":math.asinh,"acosh":math.acosh,"atanh":math.atanh,
    "exp":math.exp,"ln":math.log,"log":math.log,"log10":math.log10,"floor":math.floor,
    "ceil":math.ceil,"int":int,"round":round,"sgn":lambda x:(x>0)-(x<0),
    "db":lambda x:20*math.log10(abs(x)),"db10":lambda x:10*math.log10(x),"db20":lambda x:20*math.log10(x),
    "dbm":lambda x:30+10*math.log10(x),"pwr":math.pow,"min":min,"max":max,"complex":complex,
    "real":lambda z:z.real,"imag":lambda z:z.imag,"conjugate":lambda z:z.conjugate(),
    "phase":lambda z:math.degrees(cmath.phase(z)),
}
_BASIC={ast.Add:operator.add,ast.Sub:operator.sub,ast.Mult:operator.mul,ast.Div:operator.truediv,
        ast.Pow:operator.pow,ast.Mod:operator.mod,ast.Lt:operator.lt,ast.Gt:operator.gt,
        ast.LtE:operator.le,ast.GtE:operator.ge,ast.NotEq:operator.ne,ast.Eq:operator.eq}
_STATS={"xmin","xmax","x_at_ymax","x_at_ymin","peak2peak","p2p","pk2pk","rmsval","rms","mean",
        "ymin","ymax","minimum","maximum","integ","variance","stddev","avgdev","median_val",
        "globalmax","globalmin","globalmean"}


def function(op,args,scale):
    if any(isinstance(a,WaveFamily) for a in args):
        return map_family(lambda row:function(op,row,scale),args)
    if op=="where" and len(args)==3:
        return combine(lambda c,a,b:(a if c else b) if math.isfinite(c) else math.nan,*args,allow_unknown=True)
    if op in _MATH:
        sizes={"min":(2,64),"max":(2,64),"pwr":(2,2),"complex":(2,2),"atan2":(2,2)}
        lo,hi=sizes.get(op,(1,1))
        if not lo<=len(args)<=hi:
            raise ValueError(f"{op} 参数数目无效")
        return combine(_MATH[op],*args)
    if args and isinstance(args[0],Wave) and args[0].axis_unit is not None:
        scale=TIME_SCALE.get(args[0].axis_unit,1.)
    from formula_curves import curve_function
    result=curve_function(op,args,scale)
    if result is not NotImplemented:
        return result
    from formula_dsp import dsp_function
    result=dsp_function(op,args,scale)
    if result is not NotImplemented:
        return result
    if not args or not isinstance(args[0],Wave) or any(isinstance(v,(Wave,complex)) for v in args[1:]):
        raise ValueError(f"{op} 需要波形及数值参数")
    w,*params=args
    if op in _STATS or op in ("clip","integral","derivative","average"):
        if params:
            if len(params)!=2 or op in ("integral","derivative"):
                raise ValueError(f"{op} 区间需要起点和终点")
            w=crop(w,params[0]/scale,params[1]/scale)
        if op=="clip":
            return w
        if op in ("average","integral","derivative"):
            return running(w,op,scale)
        if any(isinstance(v,complex) for v in w.values):
            w=w.trace(w.time,[abs(v) for v in w.values])
        data=w.values
        if not all(math.isfinite(v) for v in data):
            raise ValueError(f"{op} 区间含未知值或复数")
        if op in ("xmin","xmax"): return w.time[0 if op=="xmin" else -1]*scale
        if op in ("ymin","minimum","globalmin"): return min(data)
        if op in ("ymax","maximum","globalmax"): return max(data)
        if op in ("x_at_ymin","x_at_ymax"):
            extreme=(min if op=="x_at_ymin" else max)(data)
            return next(t*scale for t,y in zip(w.time,data) if y==extreme)
        if op in ("p2p","pk2pk","peak2peak"): return max(data)-min(data)
        if op=="median_val": return statistics.median(data)
        if op=="globalmean": return statistics.fmean(data)
        if op=="variance": return statistics.variance(data) if len(data)>1 else 0.
        if op=="stddev": return statistics.stdev(data) if len(data)>1 else 0.
        if op=="avgdev":
            mean=statistics.fmean(data)
            return sum(abs(v-mean) for v in data)/(len(data)-1) if len(data)>1 else 0.
        lo,hi,mean,rms=interval_stats(w,(w.time[0],w.time[-1]))
        if mean is None:
            raise ValueError("有效测量区间的长度为零")
        if op in ("rms","rmsval"): return rms
        return mean*((w.time[-1]-w.time[0])*scale) if op=="integ" else mean
    if op in ("root","cross") and len(params) in (2,3):
        level,index=params[:2]
        if int(index)!=index or index==0:
            raise ValueError("当前交点索引应为非零整数")
        lo,hi=w.time[0],w.time[-1]
        if len(params)==3:
            if index>0: lo=params[2]/scale
            else: hi=params[2]/scale
        points=crossings(w,level,lo,hi)
        pos=int(index)-1 if index>0 else int(index)
        if not -len(points)<=pos<len(points):
            raise ValueError("指定交点不存在")
        return points[pos]*scale
    if op=="xval" and not params: return w.trace(w.time,[x*scale for x in w.time])
    if op=="flip" and not params: return w.trace([0. if x==0 else -x for x in reversed(w.time)],list(reversed(w.values)))
    if op=="xscale" and len(params)==1 and params[0]>0: return w.trace([x*params[0] for x in w.time],w.values)
    if op=="xshift" and len(params)==1: return w.trace([x+params[0]/scale for x in w.time],w.values)
    if op=="yvalue" and len(params)==1: return w.at(params[0]/scale)
    if op=="sample" and len(params) in (2,3):
        start,step=params[0]/scale,params[1]/scale
        if step<=0: raise ValueError("采样步长须为正")
        n=math.floor((w.time[-1]-start)/step)+1 if len(params)==2 else params[2]
        if not (0<n<=10_000_000 and n==int(n)): raise ValueError("无效重采样点数")
        t=[start+i*step for i in range(int(n))]
        return w.trace(t,[w.at(x) for x in t])
    raise ValueError(f"不支持的函数或参数 {op}")


def compute(node,signals,unit,end,dataset=None,library=None,variables=None,stack=()):
    if isinstance(node,ast.Constant) and type(node.value) in (int,float):
        return float(node.value)
    if isinstance(node,ast.Name):
        if variables and node.id in variables:return variables[node.id]
        if node.id in signals:
            source=signals[node.id]
            from tcl_eye import Eye
            if isinstance(source,Eye):return source
            value=convert(source,end,unit)
            value.carrier_magnitude=getattr(source,"carrier_magnitude",getattr(dataset,"carrier_magnitude",None))
            return value
        if library and node.id in library.constants:
            return library.expand(node.id,[],signals,unit,end,dataset,stack)
        if node.id in ("pi","e"): return getattr(math,node.id)
    def ev(child): return compute(child,signals,unit,end,dataset,library,variables,stack)
    if isinstance(node,ast.BinOp) and type(node.op) in _BASIC:
        return combine(_BASIC[type(node.op)],ev(node.left),ev(node.right))
    if isinstance(node,ast.UnaryOp) and type(node.op) in (ast.USub,ast.UAdd,ast.Not):
        return combine({ast.USub:operator.neg,ast.UAdd:operator.pos,ast.Not:operator.not_}[type(node.op)],ev(node.operand))
    if isinstance(node,ast.Compare) and len(node.ops)==1 and type(node.ops[0]) in _BASIC:
        return combine(_BASIC[type(node.ops[0])],ev(node.left),ev(node.comparators[0]))
    if isinstance(node,ast.BoolOp) and type(node.op) in (ast.And,ast.Or):
        func=all if isinstance(node.op,ast.And) else any
        return combine(lambda *v:func(v),*(ev(x) for x in node.values))
    if isinstance(node,ast.Call) and isinstance(node.func,ast.Name):
        from formula_dsp import DSP_FUNCTIONS, OPTION_WORDS, named_arguments
        op=node.func.id.lower()
        if library and library.contains(node.func.id):
            if node.keywords:raise ValueError("自定义函数仅接受位置参数")
            args=[a.value if isinstance(a,ast.Constant) and isinstance(a.value,str) else ev(a) for a in node.args]
            return library.expand(node.func.id,args,signals,unit,end,dataset,stack)
        from formula_eye import EYE_FUNCTIONS,eye_call
        if op in EYE_FUNCTIONS:return eye_call(op,node,ev,signals)
        from formula_regression import REGRESSION_FUNCTIONS,regression_call
        if op in REGRESSION_FUNCTIONS:
            def arg(val):
                return val.value if isinstance(val,ast.Constant) and isinstance(val.value,str) else ev(val)
            try:
                return regression_call(op,[arg(a) for a in node.args],{k.arg:arg(k.value) for k in node.keywords})
            except (OSError,TypeError) as exc:
                raise ValueError(f"{op}：{exc}") from exc
        from loadpull import CONTOUR_OPS,contour_call
        if op in CONTOUR_OPS:return contour_call(op,node,ev,signals,dataset)
        from formula_harmonic import HARMONIC_OPS,PROJECTIONS,harmonic_call
        if op in HARMONIC_OPS or op in PROJECTIONS:
            value=harmonic_call(op,node,ev,signals,dataset)
            if value is not NotImplemented:return value
        if op=="create_bus":
            from formula_bus import create_bus
            return create_bus(node,ev,signals,dataset,unit,end)
        from rf_circles import CIRCLE_OPS,circle_result
        if op in CIRCLE_OPS and dataset is not None and not node.keywords:
            args=[a.value if isinstance(a,ast.Constant) and isinstance(a.value,str) else ev(a) for a in node.args]
            return circle_result(dataset,op,args)
        from formula_sweeps import SWEEP_FUNCTIONS,measure_group
        if op in SWEEP_FUNCTIONS:
            return measure_group(op,node,signals,unit,end,dataset,library,variables,stack)
        if op=="rf":
            from formula_rf import rf_wave
            if (dataset is None or not node.args or node.keywords or not isinstance(node.args[0],ast.Constant)
                    or not isinstance(node.args[0].value,str)):
                raise ValueError("rf 需要网络数据和带引号的功能名")
            return rf_wave(dataset,node.args[0].value,[ev(a) for a in node.args[1:]])
        def argument(a):
            if op in DSP_FUNCTIONS:
                if isinstance(a,ast.Name) and a.id not in signals and a.id.lower() in OPTION_WORDS:
                    return a.id.lower()
                if isinstance(a,ast.Constant) and isinstance(a.value,str):
                    return a.value.lower()
            return ev(a)
        args=[argument(a) for a in node.args]
        if node.keywords:
            args=named_arguments(op,args,[(k.arg,argument(k.value)) for k in node.keywords])
        return function(op,args,TIME_SCALE.get(unit,1.))
    raise ValueError("方程含未知变量或不支持的运算")
