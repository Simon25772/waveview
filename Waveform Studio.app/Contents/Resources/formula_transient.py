"""Trigger delay and transient-response error expressed on physical time axes."""
from bisect import bisect_left,bisect_right
import math
from formula_math import Wave
from formula_edges import edges,real,selected,paired_inputs

TRANSIENT_NAMES={"delay","overshoot","settling_t"}


def edge_sign(label):
    if label in ("rise","fall","either"):return {"rise":1,"fall":-1,"either":0}[label]
    raise ValueError("延时的边沿选项应为 rise、fall 或 either")


def sequence(w,level,start,stop,edge,raw,index,stride):
    from formula_dsp import number
    index=number(index);stride=number(stride)
    if index!=int(index) or stride<1 or stride!=int(stride):raise ValueError("边沿序号和周期步数须为整数")
    events=selected(edges(w,level,duplicates=raw),edge_sign(edge))
    hits=[e[0] for e in events if start<=e[0]<=stop]
    return hits[max(0,int(index)-1)::int(stride)]


def propagation(w,args,scale):
    from formula_dsp import options,choice,number,threshold,series
    ref,a,b,ia,ib,start,pct,tstart,relative,stop,se,re,sp,rp,ta,tb,occ,axis=options(args,
        [None,None,None,None,None,None,0,None,"time",None,"either","either",1,1,0,0,"single","time"],5)
    paired_inputs(w,ref)
    t0=w.time[0] if start is None else number(start)/scale
    t1=t0 if tstart is None else number(tstart)/scale
    end=max(w.time[-1],ref.time[-1]) if stop is None else number(stop)/scale
    choice(occ,("single","multiple"));choice(axis,("time","cycle","idx"))
    if relative not in ("time","trigger","absolute"):raise ValueError("目标窗口起点请使用 time 或 trigger")
    if number(ta) or number(tb):raise ValueError("延时方程当前支持零交越容差")
    trigger=sequence(w,threshold(w,a,pct),t0,end,se,False,ia,sp)
    target=sequence(ref,threshold(ref,b,pct),t1,end,re,True,ib,rp)
    points=[(t,(u-t)*scale) for t,u in zip(trigger,target)]
    if not points:raise ValueError("未找到匹配的触发边沿和目标边沿")
    if occ=="single":return points[0][1]
    return series(w,points,"idx" if axis=="cycle" else "time",0)


def range_values(w,start,stop):
    left=bisect_right(w.time,start)
    right=bisect_left(w.time,stop)
    return [w.at(start),*w.values[left:right],w.at(stop)]


def transition_starts(w,lo,hi):
    sign=1 if hi>lo else -1
    hits=[t for t,*_ in selected(edges(w,lo),sign)]
    if w.values[0]==lo and (not hits or hits[0]!=w.time[0]):hits.insert(0,w.time[0])
    return hits


def overshoot(w,args,scale):
    from formula_dsp import options,choice,threshold,series
    lo,hi,pct,start_by,stop_by,occ,axis,unit=options(args,
        [None,None,0,"user","user","single","time","absolute"],2)
    real(w);choice(start_by,("y","user"));choice(stop_by,("y","user"))
    choice(occ,("single","multiple"));choice(axis,("time","idx"));choice(unit,("absolute","percentage"))
    lo,hi=threshold(w,lo,pct),threshold(w,hi,pct)
    if lo==hi or min(lo,hi)<min(w.values) or max(lo,hi)>max(w.values):raise ValueError("过冲电平须在信号范围内且互不相同")
    factor=100. if unit=="percentage" else 1.
    extremum=max if hi>lo else min
    if occ=="single":return max(0.,(extremum(w.values)-hi)/(hi-lo))*factor
    starts=transition_starts(w,lo,hi)
    out=[]
    for start,stop in zip(starts,starts[1:]+[w.time[-1]]):
        extreme=extremum(range_values(w,start,stop))
        ratio=(extreme-hi)/(hi-lo)
        if ratio>=0:out.append((start,ratio*factor))
    return series(w,out,axis)


def last_entry(w,left,right,low,high):
    """Last inward boundary passage or exact touch before the requested end."""
    grid=[left,*w.time[bisect_right(w.time,left):bisect_left(w.time,right)],right]
    previous=w.at(left)
    hit=left if low<=previous<=high else None
    for t,u in zip(grid,grid[1:]):
        value=w.at(u)
        eps=4*max(math.ulp(low),math.ulp(high),math.ulp(value))
        if abs(value-low)<=eps or abs(value-high)<=eps:hit=u
        elif previous<low<value:hit=t+(u-t)*(low-previous)/(value-previous)
        elif previous>high>value:hit=t+(u-t)*(high-previous)/(value-previous)
        previous=value
    return hit


def settling(w,args,scale):
    from formula_dsp import options,choice,number,series
    start,stop,band,end,sm,em,half,occ,axis=options(args,[None,None,None,None,"x","x","false","single","time"],3)
    real(w);choice(sm,("x","y"));choice(em,("x","y"));choice(occ,("single","multiple"));choice(axis,("time","cycle","idx"))
    choice(half,(0,1,"false","true"))
    if number(band)<=0:raise ValueError("稳定误差带必须为正百分比")
    start,stop=number(start),number(stop)
    end=w.time[-1] if end is None else min(w.time[-1],number(end)/scale)
    if sm=="x" and not w.time[0]<=start/scale<=end:raise ValueError("起点超出测量范围")
    if em=="x" and not w.time[0]<=stop/scale<=w.time[-1]:raise ValueError("终点超出测量范围")
    y1=w.at(start/scale) if sm=="x" else start
    y2=w.at(stop/scale) if em=="x" else stop
    if y1==y2:raise ValueError("稳定时间要求不同的起始和目标电平")
    width=abs(y2-y1)*band*(.01 if half in (1,"true") else .005)
    lefts=[start/scale] if sm=="x" else [x for x in transition_starts(w,y1,y2) if x<=end]
    right=min(end,stop/scale) if em=="x" else end
    if occ=="single":lefts=lefts[:1]
    out=[]
    for left,limit in zip(lefts,lefts[1:]+[right]):
        if left>=limit:continue
        hit=last_entry(w,left,limit,y2-width,y2+width)
        if hit is not None:out.append((left,hit*scale))
    if not out:raise ValueError("时间窗口中没有有效的稳定时间事件")
    if occ=="single":return out[0][1]
    return series(w,out,"idx" if axis=="cycle" else "time",0)


def transient_function(op,w,args,scale):
    if op=="delay":return propagation(w,args,scale)
    if op=="overshoot":return overshoot(w,args,scale)
    return settling(w,args,scale)
