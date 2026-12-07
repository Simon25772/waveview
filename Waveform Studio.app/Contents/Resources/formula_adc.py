"""Static DNL and INL from successive DAC output levels."""
import math
import statistics

from formula_math import Wave

ADC_LINEARITY={"dnl","inl"}
DAC_OPTIONS=[("cross","rising"),("mode","auto"),("thresh",None),("delay",0.),
             ("method","end"),("unit","abs"),("npts",None)]


def sample_levels(w,sampling,scale,edge,mode,threshold,delay,n):
    from formula_dsp import events,number,real_wave,weighted_mean
    low,high=w.time[0],w.time[-1]
    if isinstance(sampling,Wave):
        clock=real_wave(sampling)
        if w.axis_unit!=clock.axis_unit or len(clock.time)<2 or clock.time[0]==clock.time[-1]:
            raise ValueError("采样时钟需要两个以上不同时间的点，并与数据处于同一横轴")
        if mode=="user" and threshold is None:
            raise ValueError("用户阈值模式需给出时钟电平")
        level=weighted_mean(clock) if threshold is None else number(threshold)
        direction=1 if edge=="rising" else -1
        start=max(low,number(delay)/scale)
        times=[x for x,d in events(clock,level) if d==direction and start<=x<=high]
    elif isinstance(sampling,str):
        from text_wave_import import engineering_number
        times=[number(engineering_number(s))/scale for s in sampling.split()]
    else:
        step=number(sampling)/scale
        if step<=0:raise ValueError("采样间隔须为正数")
        intervals=(high-low)/step
        if not math.isfinite(intervals):raise ValueError("采样间隔过小")
        # The uniform sampler takes the first endpoint-clamped sample after the domain.
        intervals=round(intervals) if math.isclose(intervals,round(intervals),rel_tol=0.,abs_tol=4*math.ulp(intervals)) else intervals
        count=math.floor(intervals)+2
        if n is not None:count=min(n,count)
        if count>2_000_000:raise ValueError("采样数超过 200 万，请增大采样间隔")
        times=(low+i*step for i in range(count))
    if n is not None and isinstance(times,list):times=times[:n]
    return [w.at(min(high,max(low,x))) for x in times]


def converter_linearity(op,w,args,scale):
    from formula_dsp import choice,number,options,real_wave
    sampling,edge,mode,threshold,delay,method,unit,count=options(args,
        [None,*[default for _,default in DAC_OPTIONS]],1)
    choice(edge,("rising","falling"));choice(mode,("auto","user"))
    choice(method,("end","fit"));choice(unit,("abs","lsb"))
    if count is not None:
        count=int(number(count))
        if not 2<=count<=2_000_000:raise ValueError("DNL / INL 需要 2 至 200 万个采样点")
    levels=sample_levels(real_wave(w),sampling,scale,edge,mode,threshold,delay,count)
    n=len(levels)
    if n<2:raise ValueError("采样窗口内至少需要两个有效输出电平")
    if method=="end":
        slope=(levels[-1]-levels[0])/(n-1)
    else:
        middle=(n-1)/2
        mean=statistics.fmean(levels)
        slope=math.fsum((i-middle)*(y-mean) for i,y in enumerate(levels))/(n*(n*n-1)/12)
    if unit=="lsb" and slope==0:raise ValueError("理想 LSB 为零，无法归一化")
    norm=slope if unit=="lsb" else 1.
    if op=="dnl":errors=[(b-a-slope)/norm for a,b in zip(levels,levels[1:])]
    else:errors=[(y-levels[1]-i*slope)/norm for i,y in enumerate(levels[1:])]
    coords=levels[1:]
    # A descending or nonmonotonic converter still gives valid measured coordinates.
    # Display them in X order, keeping repeated output codes in acquisition order.
    if any(x>y for x,y in zip(coords,coords[1:])):
        coords,errors=map(list,zip(*sorted(zip(coords,errors),key=lambda point:point[0])))
    return Wave(coords,errors,axis_unit="amplitude")
