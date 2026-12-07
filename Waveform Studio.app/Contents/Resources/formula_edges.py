"""Threshold timing using individual data edges, a sampled clock or an ideal edge grid."""
import bisect
import math
import statistics
from formula_math import Wave

EDGE_FUNCTIONS=set("""setup_times setup_times2 hold_times hold_times2 delayvst slewratevst
    jvst_freq jvst_ideal jvst_llse jvst_refsig""".split())
EDGE_WORDS=set("both same opposite positive negative trigger width period cycle nperiod ncycle".split())
_DIRECTION={"rise":1,"fall":-1,"both":0,"either":0}


def edges(w,rising,falling=None,duplicates=False):
    """Include each intersecting segment once, retaining threshold sample repetitions when requested."""
    falling=rising if falling is None else falling
    found=[]
    for t,u,a,b in zip(w.time,w.time[1:],w.values,w.values[1:]):
        if a==b:continue
        direction=1 if b>a else -1
        level=rising if direction==1 else falling
        if not min(a,b)<=level<=max(a,b):continue
        x=t if a==level else u if b==level else t+(u-t)*(level-a)/(b-a)
        if duplicates or not found or found[-1][0]!=x:
            found.append((x,direction,t,u))
    return found


def real(w):
    if not isinstance(w,Wave) or any(isinstance(z,complex) or not math.isfinite(z) for z in w.values):
        raise ValueError("时序测量需要连续有效的实数波形")
    return w


def direction(value):
    if value not in _DIRECTION:raise ValueError("边沿类型应为 rise、fall 或 both")
    return _DIRECTION[value]


def selected(items,d):
    return [e for e in items if not d or d==e[1]]


def paired_inputs(w,other):
    real(w);real(other)
    if w.axis_unit!=other.axis_unit:raise ValueError("数据与参考波形的横轴单位须一致")


def result(w,points):
    from formula_dsp import series
    return series(w,points)


def setup_hold(w,args,scale,op):
    from formula_dsp import options,number,threshold
    if op.endswith("2"):
        ref,p,sd,sc,de,ce,start,end,pct=options(args,[None,None,None,None,"rise","rise",None,None,0],4)
    else:
        ref,p,sd,de,ce,start,end,pct=options(args,[None,None,None,"rise","rise",None,None,0],3)
        sc=sd
    paired_inputs(w,ref)
    target=edges(w,threshold(w,sd,pct))
    clock=selected(edges(ref,threshold(ref,sc,pct)),direction(ce))
    lo=max(w.time[0],ref.time[0]) if start is None else number(start)/scale
    hi=min(w.time[-1],ref.time[-1]) if end is None else number(end)/scale
    if not lo<hi:raise ValueError("无效的建立或保持时间区间")
    p=number(p)/scale
    if p<=0:
        rises=selected(edges(ref,threshold(ref,sc,pct)),1)
        if len(rises)<2:raise ValueError("时钟边沿不足以估算周期")
        p=statistics.median(b[0]-a[0] for a,b in zip(rises,rises[1:]))
    dtimes=[v[0] for v in target]
    dd=direction(de)
    setup=op.startswith("setup")
    out=[]
    for clock_index,(t,*_) in enumerate(clock):
        if not lo<=t<=hi:continue
        i=bisect.bisect_right(dtimes,t)-1 if setup else bisect.bisect_left(dtimes,t)
        if not 0<=i<len(target):continue
        x,d,_,_=target[i]
        if (not dd or d==dd) and lo<=x<=hi and abs(t-x)<=p:
            pt=x,abs(x-t)*scale
            out.append(pt)
            if clock_index==len(clock)-1:out.append(pt)
    return result(w,out)


def delay_curve(w,args,scale):
    from formula_dsp import options,threshold,section,choice
    ref,sd,sc,pct,dsel,csel,x1,x2,r1,r2,premise=options(args,
        [None,None,None,0,"either","either",None,None,None,None,"either"],3)
    paired_inputs(w,ref)
    sw=section(w,x1,x2,scale);cw=section(ref,r1,r2,scale)
    data=selected(edges(sw,threshold(sw,sd,pct),duplicates=True),direction(dsel))
    clock=edges(cw,threshold(cw,sc,pct))
    choice(premise,("either","positive","negative"))
    if csel in ("same","opposite"):
        if not direction(dsel):
            raise ValueError("same、opposite 模式需要指定数据上升沿或下降沿")
        cd=direction(dsel)*(1 if csel=="same" else -1)
    else:cd=direction(csel)
    refs=[x for x,*_ in selected(clock,cd)]
    values=[x for x,*_ in data]
    if premise=="either":
        pairs=zip(values,refs)
    elif premise=="positive":
        pairs=[]
        i=0
        for t in refs:
            i=bisect.bisect_left(values,t,i)
            if i==len(values):break
            pairs.append((values[i],t));i+=1
    else:
        pairs=[]
        for x in values:
            i=bisect.bisect_left(refs,x)
            if i<len(refs):pairs.append((x,refs[i]))
    return result(w,[(x,(x-t)*scale) for x,t in pairs])


def slew_curve(w,args,scale):
    from formula_dsp import options,threshold,section,transition
    lo,hi,pct,start,end,kind=options(args,[None,None,0,None,None,"either"],2)
    sw=real(section(w,start,end,scale))
    lo,hi=sorted((threshold(sw,lo,pct),threshold(sw,hi,pct)))
    if hi==lo:raise ValueError("压摆率要求不同的幅度阈值")
    out=[]
    polarity=direction(kind)
    for d in (1,-1):
        if polarity and d!=polarity: continue
        levels=[lo,hi] if d==1 else [hi,lo]
        if not selected(edges(sw,levels[0]),d) or not selected(edges(sw,levels[1]),d):continue
        curve=transition(sw,levels,scale,"risevst" if d==1 else "fallvst")
        out.extend((x,d*(hi-lo)/duration) for x,duration in zip(curve.time,curve.values) if duration)
    return result(w,sorted(out))


def fit_period(items):
    if len(items)<2:raise ValueError("有效边沿不足，无法拟合时钟周期")
    center=(len(items)-1)/2
    mean=statistics.fmean(e[0] for e in items)
    return math.fsum((i-center)*(e[0]-mean) for i,e in enumerate(items))/(len(items)*(len(items)**2-1)/12)


def clock_grid(lo,hi,period,origin):
    first=max(0,math.ceil((lo-origin)/period-1e-12))
    last=math.floor((hi-origin)/period+1e-12)
    if last-first>2_000_000:raise ValueError("理想参考时钟超过 200 万个边沿")
    return [origin+i*period for i in range(first,last+1)]


def nearest(items,times,t,limit,forward):
    i=bisect.bisect_left(times,t)
    candidates=items[i:i+1] if forward else items[max(0,i-1):i+1]
    if not candidates:return None
    edge=min(candidates,key=lambda e:abs(e[0]-t))
    if edge[2]>t+limit+4*math.ulp(t+limit) or edge[3]<t-limit-4*math.ulp(t-limit):return None
    return edge


def jitter_curve(w,args,scale,op):
    from formula_dsp import options,threshold,number,choice,index
    real(w)
    common=[None,None,"rise","same",1,0,None,0,0]
    if op=="jvst_refsig":
        mode,ref,r,f,ce,de,cr,cf,n,forward,limit,flip,pct=options(
            args,[None,None,None,None,"rise","same",None,None,1,0,None,0,0],4)
        paired_inputs(w,ref)
        cr=r if cr is None else cr
        cf=f if cf is None else cf
        ref_events=edges(ref,threshold(ref,cr,pct),threshold(ref,cf,pct))
    elif op=="jvst_freq":
        mode,frequency,r,f,ce,de,n,forward,limit,flip,pct=options(args,[None,None,*common],4)
        frequency=number(frequency)
        if frequency<=0:raise ValueError("参考频率须为正")
        period=1/(frequency*scale)
        origin,width=0.,period/2
    elif op=="jvst_ideal":
        mode,offset,cycle,pulse,r,f,ce,de,n,forward,limit,flip,pct=options(args,[None,None,None,None,*common],6)
        origin,period,width=[number(v)/scale for v in (offset,cycle,pulse)]
        if not 0<width<period:raise ValueError("理想时钟的脉宽须在零与周期之间")
    else:
        mode,r,f,ce,de,n,forward,limit,flip,pct=options(args,[None,*common],3)
    choice(mode,("trigger","width","period","cycle","nperiod","ncycle"))
    ce_dir=direction(ce)
    if de not in ("same","rise","fall"):raise ValueError("数据边沿应为 same、rise 或 fall")
    forward=choice(forward,(0,1))
    flip=choice(flip,(0,1))
    n=index(n)
    if mode.startswith("n") and n<2:raise ValueError("nperiod 与 ncycle 要求至少 2 个周期")
    n=n if mode.startswith("n") else 1
    raw=edges(w,threshold(w,r,pct),threshold(w,f,pct),duplicates=True)
    out=[]
    for cd in (1,-1):
        if ce_dir and ce_dir!=cd:continue
        dd=cd if de=="same" else direction(de)
        all_data=selected(raw,dd)
        target=[e for i,e in enumerate(all_data) if not i or e[0]!=all_data[i-1][0]]
        times=[e[0] for e in target]
        opposite=[e[0] for e in selected(raw,-dd)]
        if not times:continue
        if op=="jvst_refsig":
            refs=[e[0] for e in selected(ref_events,cd)]
            ref_opp=[e[0] for e in selected(ref_events,-cd)]
            if len(refs)<2:continue
            period=statistics.median(b-a for a,b in zip(refs,refs[1:]))
        else:
            if op=="jvst_llse":
                period=fit_period(selected(raw,cd))
                if period<=0:raise ValueError("拟合得到的周期无效")
                origin,width=0.,period/2
            refs=clock_grid(w.time[0],w.time[-1],period,origin+(width if cd<0 else 0.))
        bound=period/2 if limit is None else number(limit)/scale
        if bound<0:raise ValueError("搜索范围须为非负数")
        last_target=-1
        for j,t in enumerate(refs):
            hit=nearest(target,times,t,bound,forward)
            if hit is None:continue
            i=bisect.bisect_left(times,hit[0])
            if i<=last_target:continue
            last_target=i
            if mode.startswith("n") and i%n:continue
            if mode=="trigger":
                y=times[i]-t
            elif mode=="width":
                oi=bisect.bisect_right(opposite,times[i])
                if oi==len(opposite):continue
                if op=="jvst_refsig":
                    ri=bisect.bisect_right(ref_opp,t)
                    if ri==len(ref_opp):continue
                    span=ref_opp[ri]-t
                else:
                    span=width if cd==1 else period-width
                y=opposite[oi]-times[i]-span
            elif i+n>=len(times):
                continue
            elif mode in ("period","nperiod"):
                if op=="jvst_refsig" and j+n>=len(refs):continue
                span=refs[j+n]-t if op=="jvst_refsig" else n*period
                y=times[i+n]-times[i]-span
            else:
                if i+2*n>=len(times):continue
                y=2*times[i+n]-times[i]-times[i+2*n]
            out.append((t,y*scale*(-1 if flip else 1)))
    return result(w,sorted(out))


def edge_function(op,w,args,scale):
    if op.startswith(("setup_","hold_")):return setup_hold(w,args,scale,op)
    if op=="delayvst":return delay_curve(w,args,scale)
    if op=="slewratevst":return slew_curve(w,args,scale)
    return jitter_curve(w,args,scale,op)
