"""Sample filters, phase-folded statistics and domain-changing curve equations."""
from bisect import bisect_left, bisect_right, insort
from itertools import accumulate
import math
import statistics

from formula_math import Wave
from formula_dsp import events, index, number, real_wave, section

CURVE_FUNCTIONS=set('median smooth pwc repeat tangent concat join correlation x_at_y peak pavg prms pstddev func slope yvsi'.split())


def moving_median(w,window):
    radius=index(window)
    values=w.values
    stop=min(len(values),radius+1)
    ordered=sorted(values[:stop])
    filtered=[]
    for i in range(len(values)):
        if i>radius:
            ordered.pop(bisect_left(ordered,values[i-radius-1]))
        if i and i+radius<len(values):
            insort(ordered,values[i+radius])
        filtered.append(ordered[len(ordered)//2])
    return w.trace(w.time,filtered)


def smooth(w,halfwidth):
    if halfwidth<=0:raise ValueError('平滑窗口须为正')
    t,y=w.time,w.values
    areas=list(accumulate(((b-a)*(v+u)/2 for a,b,v,u in zip(t,t[1:],y,y[1:])),initial=0.))
    def area_to(x):
        if x<=t[0]:return (x-t[0])*y[0]
        if x>=t[-1]:return areas[-1]+(x-t[-1])*y[-1]
        j=bisect_right(t,x)-1
        return areas[j]+(x-t[j])*(y[j]+w.at(x))/2
    return w.trace(t,[(area_to(x+halfwidth)-area_to(x-halfwidth))/(2*halfwidth) for x in t])


def phase_stats(op,w,args,scale):
    if not 2<=len(args)<=4:raise ValueError('按周期统计需要区间，可指定周期和采样因子')
    start,stop=(number(v)/scale for v in args[:2])
    if math.isclose(start,w.time[0],rel_tol=4e-15):start=w.time[0]
    if math.isclose(stop,w.time[-1],rel_tol=4e-15):stop=w.time[-1]
    period=(number(args[2])/scale if len(args)>2 else stop-start)
    factor=number(args[3]) if len(args)>3 else 1
    if not w.time[0]<=start<stop<=w.time[-1] or not 0<period<=stop-start or factor<=0:
        raise ValueError('采样范围、周期或因子无效')
    deltas=(b-a for a,b in zip(w.time,w.time[1:]) if b>a)
    shortest=min(deltas,default=period)
    bins=max(1,int(period/shortest*factor))
    cycles=int((stop-start)/period+1e-12)
    if (bins+1)*cycles>12000000:raise ValueError('周期统计超过 1200 万个采样')
    times=[start+period*j/bins for j in range(bins+1)]
    out=[]
    for t in times:
        values=[w.at(min(stop,t+k*period)) for k in range(cycles)]
        if op=='pavg':out.append(statistics.fmean(values))
        elif op=='prms':out.append(math.sqrt(statistics.fmean(a*a for a in values)))
        else:out.append(statistics.pstdev(values))
    return w.trace(times,out)


def curve_function(op,args,scale):
    if op not in CURVE_FUNCTIONS:return NotImplemented
    if op=='concat':
        if not 2<=len(args)<=32:raise ValueError('concat 接受 2 至 32 个输入')
        values=[v for item in args for v in (item.values if isinstance(item,Wave) else [item])]
        return Wave(list(range(1,len(values)+1)),values,axis_unit='index')
    if not args or not isinstance(args[0],Wave):raise ValueError(f'{op} 需要波形')
    w,*p=args
    if op in ('func','join') and len(p)==1 and isinstance(p[0],Wave):
        other=p[0]
        if other.axis_unit!=w.axis_unit:raise ValueError('自变量的单位不一致')
        if op=='join':
            a,b=sorted((w,other),key=lambda q:q.time[0])
            i=bisect_right(b.time,a.time[-1])
            return a.trace(list(a.time)+list(b.time[i:]),list(a.values)+list(b.values[i:]))
        pairs=[(other.at(t),v) for t,v in zip(w.time,w.values) if other.time[0]<=t<=other.time[-1]]
        if not pairs or any(not math.isfinite(x) for x,_ in pairs):raise ValueError('横轴没有有效公共采样')
        if any(b[0]<a[0] for a,b in zip(pairs,pairs[1:])):
            raise ValueError('非单调参数横轴请使用 X-Y 图或面板的「指定 X 变量」')
        return Wave([x for x,_ in pairs],[y for _,y in pairs],axis_unit='value')
    w=real_wave(w)
    if w.axis_unit:
        from analysis_tools import TIME_SCALE
        scale=TIME_SCALE.get(w.axis_unit,1.)
    t,y=w.time,w.values
    if op=='yvsi' and not p:return Wave(list(range(1,len(t)+1)),y,axis_unit='index')
    if op=='median' and len(p)==1:return moving_median(w,p[0])
    if op=='smooth' and len(p)==1:return smooth(w,number(p[0])/scale)
    if op=='pwc' and not p:
        return w.trace([t[0]]+[x for x in t[1:] for _ in (0,1)],
                       [y[0]]+[v for a,b in zip(y,y[1:]) for v in (a,b)])
    if op=='repeat' and len(p)==2:
        period=number(p[0])/scale
        if period<=0:raise ValueError('重复周期须为正')
        n=index(p[1])+1
        limit=len(t) if t[0]+period>=t[-1] else bisect_left(t,t[0]+period)
        if n*limit>10000000:raise ValueError('重复后的采样点过多')
        return w.trace([x+i*period for i in range(n) for x in t[:limit]],list(y[:limit])*n)
    if op=='tangent' and len(p)<=3:
        origin=t[0] if not p else number(p[0])/scale
        v=w.at(origin) if len(p)<2 else number(p[1])
        m=number(p[2]) if len(p)==3 else 1.
        if not math.isfinite(v):raise ValueError('切点横坐标超出波形')
        return w.trace([t[0],t[-1]],[v+(x-origin)*m*scale for x in (t[0],t[-1])])
    if op=='slope' and len(p)==1:
        x=number(p[0])/scale
        if not t[0]<=x<=t[-1] or len(t)<2:raise ValueError('斜率坐标超出波形')
        i=min(len(t)-1,max(1,bisect_left(t,x)))
        return (y[i]-y[i-1])/((t[i]-t[i-1])*scale)
    if op=='correlation' and not p:
        if len(t)<2 or min(y)==max(y) or t[0]==t[-1]:return 0.
        return statistics.correlation(t,y)
    if op=='x_at_y' and len(p)==1:
        stamps=[x for x,_ in events(w,number(p[0]))]
        return w.trace(stamps,[x*scale for x in stamps])
    if op=='peak' and len(p)<=5:
        if len(p)==1:raise ValueError('峰值区间须同时给出起止坐标')
        if p:w=section(w,p[0],p[1],scale)
        tx=number(p[2])/scale if len(p)>2 else 0.
        ty=number(p[3]) if len(p)>3 else 0.
        if tx<0 or ty<0:raise ValueError('峰值容差须非负')
        t,y=w.time,w.values
        px,py=[],[]
        for i in range(1,len(y)-1):
            if y[i]>=y[i-1] and y[i]>=y[i+1] and (y[i]>y[i-1] or y[i]>y[i+1]):
                if px and (t[i]-px[-1]<tx or abs(y[i]-py[-1])<ty):continue
                px.append(t[i]);py.append(y[i])
        return w.trace(px,py)
    if op in ('pavg','prms','pstddev'):return phase_stats(op,w,p,scale)
    raise ValueError(f'{op} 参数类型或数目无效')
