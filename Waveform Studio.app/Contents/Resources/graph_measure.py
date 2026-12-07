"""Graphical measurement text for an attached trace and an optional data coordinate."""
import math
from bisect import bisect_left
from statistics import fmean, stdev

from analysis_tools import sample
from power_measure import POWER, options_dict, power_result
from monitors import interval_stats, slope
from tcl_measurements import MeasurementCommands, yield_summary

EXTRA = {"acrms","amplitude","baseline","topline","yrange","mean3stddev","mean_3stddev",
         "data","slope","freq","width","risefall","slewrate","cpk","yield","dpu","duty","diff",
         "overshoot","undershoot","lowpass","highpass","bandpass","stopband","settletime",
         "fvst","jitter","length","delay","ydiff"} | POWER


def limits_option(opts, signal, bounds, key, default, number):
    text=opts.get(key)
    kind=opts.get("-ytype","level").lower()
    if kind not in ("level","percentage","percent"):
        raise ValueError("阈值单位须为 level 或 percentage")
    if text is not None and kind=="level":
        return number(text)
    range_opt=opts.get("-yrange","pktopk").lower()
    if range_opt in ("pktopk","topbase","signal"):
        source={}
    elif "," in range_opt:
        source={"-yrange":",".join(str(x) for x in sorted(number(x) for x in range_opt.split(",")))}
    else:
        raise ValueError("支持信号峰峰值或明确指定上下限的阈值范围")
    return MeasurementCommands.threshold(signal,bounds,dict(source,**{key:str(default if text is None else text),"-ytype":"percentage"}),key,default)


def metric_number(value,eng):
    return eng(value) if math.isfinite(value) else str(value)


def anchor_value(signal,x):
    i=bisect_left(signal.time,x)
    # SI suffix conversion can move a coordinate one ULP across a sampled edge.
    for k in (i,i-1):
        if 0<=k<len(signal.time) and abs(signal.time[k]-x)<=2*math.ulp(x):
            x=signal.time[k]
            break
    return sample(signal,x)


def signal_metric(op,line,samples,opts,eng,number,ref):
    signal=line.signal
    a,b=samples[0][0],samples[-1][0]
    ordinate={"-ytype","-yrange"}
    req={
        "duty":{"-x","-y"}|ordinate,
        "diff":{"-x1","-x2"},
        "length":{"-x1","-x2"},
        "fvst":{"-x1","-x2","-y","-ylock","-showyrange"}|ordinate,
        "jitter":{"-x","-width","-crosstype","-y","-ylock","-showyrange"}|ordinate,
        "ydiff":{"-x"},
        "delay":{"-x1","-x2","-y1","-y2","-trigger","-reftrigger","-showyrange","-showrefyrange"}|ordinate,
        "lowpass":{"-y","-offset"}|ordinate,
        "highpass":{"-y","-offset"}|ordinate,
        "bandpass":{"-y","-offset"}|ordinate,
        "stopband":{"-y","-offset"}|ordinate,
        "settletime":{"-y","-band","-bandtype"}|ordinate,
    }
    for name in ("cpk","yield","dpu","overshoot","undershoot"):
        req[name]={"-y1","-y2"}|ordinate|({"-result"} if name in ("overshoot","undershoot") else set())
    if op not in req:
        return None
    if opts.keys()-req[op]:
        raise ValueError("不支持此测量选项")
    vals=[y for _,y in samples if math.isfinite(y)]
    def level(key,default):
        return limits_option(opts,signal,(a,b),key,default,number)
    if op in ("cpk","yield","dpu","overshoot","undershoot"):
        low,high=sorted((level("-y1",10 if op in ("overshoot","undershoot") else 0),
                         level("-y2",90 if op in ("overshoot","undershoot") else 100)))
        if op in ("cpk","yield","dpu"):
            val=yield_summary(vals,low,high)[op]
            label=op.upper() if op!="yield" else "Yield"
            return f"{label}: Upper:{eng(high)} Lower:{eng(low)} {label}:{metric_number(val,eng)}"
        value=max(0,max(vals)-high if op=="overshoot" else low-min(vals))
        style=opts.get("-result","absolute")
        if style in ("percent","percentage"):
            if high<=low:
                raise ValueError("百分比过冲需要不同的基线和顶线")
            value=100*value/(high-low)
        elif style!="absolute":
            raise ValueError("使用 absolute 或 percentage")
        return f"{op.capitalize()}: {value:.3g}"+("%" if style!="absolute" else "")
    if op in ("fvst","jitter"):
        level_y=level("-y",50)
        if op=="jitter":
            if opts.get("-crosstype","rising") not in ("rising","falling","hcrossing","vcrossing"):
                raise ValueError("无效的交点方向")
            if "-width" in opts and number(opts["-width"])<=0:
                raise ValueError("交点统计宽度须为正值")
        for key in ("-x","-x1","-x2"):
            if key in opts:
                number(opts[key])
        return ("FvsT" if op=="fvst" else "Jitter")+": Y="+(f"{level_y:.3g}" if .01<=abs(level_y)<1000 else eng(level_y))
    if op=="delay":
        edges=delay_points(line,ref or line,opts,number)
        if not edges:
            return "Delay: "
        anchor=number(opts["-x1"]) if "-x1" in opts else (a/2+b/2)*line.scale
        return "Delay: Delay:"+eng(min(edges,key=lambda pt:abs(pt[0]-anchor))[1])
    if op=="ydiff":
        if ref is None:
            raise ValueError("纵向差值需要扫描信号")
        x=number(opts["-x"]) if "-x" in opts else (a/2+b/2)*line.scale
        y1,y2=anchor_value(signal,x/line.scale),anchor_value(ref.signal,x/ref.scale)
        return f"YDiff: X:{eng(x)} D:{metric_number(y2-y1,eng)}"
    if op in ("diff","length"):
        ref=ref or line
        u=number(opts["-x1"]) if "-x1" in opts else (a/2+b/2)*line.scale
        v=number(opts["-x2"]) if "-x2" in opts else u
        if not (a<=u/line.scale<=b and ref.signal.time[0]<=v/ref.scale<=ref.signal.time[-1]):
            raise ValueError("两端坐标须在对应源信号的采样范围内")
        y1,y2=anchor_value(signal,u/line.scale),anchor_value(ref.signal,v/ref.scale)
        if not all(map(math.isfinite,(y1,y2))):
            raise ValueError("锚点位于信号缺口")
        dx,dy=v-u,y2-y1
        slope="0.0" if dy==0 else metric_number(dy/dx,eng) if dx else "inf"
        ordinate=lambda value:f"{value:.3g}" if .01<=abs(value)<1000 else eng(value)
        if op=="length":
            return f"Length: P1:{eng(u)},{ordinate(y1)} P2:{eng(v)},{ordinate(y2)} LEN:{eng(math.hypot(dx,dy))}"
        return f"Diff: P1:{eng(u)},{ordinate(y1)} P2:{eng(v)},{ordinate(y2)} delta:{eng(dx)},{ordinate(dy)} S:{slope}"
    threshold=level("-y",50)
    if op=="settletime":
        if "-y" not in opts:
            raise ValueError("进入稳态的目标值须由 -y 指定")
        band=number(opts.get("-band","5"))
        band_kind=opts.get("-bandtype","settlelevel")
        if band_kind in ("settlelevel","level","percent","percentage"):
            band=abs(threshold)*band/100
        elif band_kind=="p2p":
            band=(max(vals)-min(vals))*band/100
        elif band_kind!="absolute":
            raise ValueError("使用 settlelevel、p2p 或 absolute")
        if band<0:
            raise ValueError("稳定带宽须为非负值")
        last=next((i for i in reversed(range(len(samples))) if not math.isfinite(samples[i][1]) or abs(samples[i][1]-threshold)>band),-1)
        if last<0:
            t=a
        elif last+1==len(samples):
            t=b
        else:
            t0,y0=samples[last]
            t1,y1=samples[last+1]
            if signal.kind=="digital" or not math.isfinite(y0) or y0==y1:
                t=t1
            else:
                edge=threshold+band if y0>threshold else threshold-band
                t=t0+(t1-t0)*((edge-y0)/(y1-y0))
        return "SettleTime: ST:"+eng(t*line.scale)

    offset=number(opts.get("-offset","0"))
    runs=MeasurementCommands.runs(signal,(a,b),threshold+offset)
    if op=="duty":
        target=number(opts["-x"]) if "-x" in opts else (a/2+b/2)*line.scale
        points=list(MeasurementCommands.cycles("duty",runs,{},line.scale))
        return "DutyCycle: "+(f"{min(points,key=lambda p:abs(p[0]-target))[1]:.3g}%" if points else "")
    signed=f"+{eng(offset)}" if offset>=0 else eng(offset)
    if op in ("bandpass","stopband"):
        target=threshold+offset
        peak=op=="bandpass"
        extremum=max(vals) if peak else min(vals)
        anchor=next(t for t,y in samples if y==extremum)
        for rising,falling in runs:
            first,second=(rising,falling) if peak else (falling,rising)
            left=max((t for t in first if t<=anchor),default=None)
            right=min((t for t in second if t>=anchor),default=None)
            if left is not None and right is not None and left<right:
                return f"{op.capitalize()}: {op}:{eng((right-left)*line.scale)} Topline{signed}: {eng(target)}"
        return op.capitalize()+": "
    crossings=[edge for rise,fall in runs for edge in (fall if op=="lowpass" else rise)]
    label=op.capitalize()
    if not crossings:
        return label+": "
    low=op=="lowpass"
    edge=(min(crossings) if low else max(crossings))*line.scale
    return f"{label}: {'flow' if low else 'fhigh'}:{eng(edge)} Topline{signed}: {eng(threshold+offset)}"


def delay_points(line,ref,opts,number):
    first,second=line.signal,ref.signal
    def edges(s,scale,key):
        bounds=s.time[0],s.time[-1]
        threshold=limits_option(opts,s,bounds,key,50,number)
        return sorted((t*scale,side) for up,dn in MeasurementCommands.runs(s,bounds,threshold)
                      for side,seq in (("rise",up),("fall",dn)) for t in seq)
    primary=edges(first,line.scale,"-y1")
    reference=edges(second,ref.scale,"-y2")
    trigger=opts.get("-trigger","either")
    rtrigger=opts.get("-reftrigger","either")
    if trigger not in ("rise","fall","either") or rtrigger not in ("rise","fall","either","same","opposite"):
        raise ValueError("无效的触发沿")
    by_side={side:[t for t,d in reference if side in (d,"either")] for side in ("rise","fall","either")}
    result=[]
    for t,side in primary:
        if trigger not in (side,"either"):
            continue
        selected=side if rtrigger=="same" else ("fall" if side=="rise" else "rise") if rtrigger=="opposite" else rtrigger
        times=by_side[selected]
        i=bisect_left(times,t)
        candidates=times[max(0,i-1):i+1]
        if candidates:
            r=min(candidates,key=lambda u:abs(t-u))
            result.append((t,t-r))
    return result


def extended(op,line,samples,options,eng,number,ref=None):
    opts=options_dict(options)
    if op in POWER:
        return power_result(op,line,ref,opts,eng,number)
    value=signal_metric(op,line,samples,opts,eng,number,ref)
    if value is not None:
        return value
    if opts.keys()-({"-x","-y"} if op in ("freq","width") else {"-x"} if op in ("data","slope","risefall","slewrate") else set()):
        raise ValueError("此测量不支持这些选项")
    signal=line.signal
    a,b=samples[0][0],samples[-1][0]
    ys=[y for t,y in samples if math.isfinite(y)]
    low,high=min(ys),max(ys)
    x=min(b,max(a,number(opts["-x"])/line.scale if "-x" in opts else a/2+b/2))
    if op=="data":
        val=sample(signal,x)
        return f"XY: X:{eng(x*line.scale)} Y:{eng(val)}" if math.isfinite(val) else "XY: "
    if op=="slope":
        value=slope(signal,x)
        return "Slope: "+("Slope:"+eng(value/line.scale) if value is not None else "")
    if op in ("baseline","topline"):
        label=op.capitalize()
        return f"{label}: {label}:{eng(low if op=='baseline' else high)}"
    if op=="amplitude":
        return f"Amplitue: Topline:{eng(high)} Baseline:{eng(low)} Amplitude:{eng(high-low)}"
    if op in ("mean3stddev","mean_3stddev"):
        sign="+" if op=="mean3stddev" else "-"
        deviation=stdev(ys)*3
        return f"Mean{sign}3STD: Mean{sign}3sd:{eng(fmean(ys)+(deviation if sign=='+' else -deviation))}"
    if op in ("acrms","yrange"):
        _,_,average,rms=interval_stats(signal,(a,b))
        if average is None:
            raise ValueError("测量需要非零时长")
        if op=="yrange":
            return f"YRange: {signal.name:<9}P-P:{eng(high-low)} MIN:{eng(low)} MAX:{eng(high)} AVG:{eng(average)} RMS:{eng(rms)}"
        # ACE AC RMS integrates the squared deviations of adjoining sample points.
        norm=max(abs(low-average),abs(high-average)) or 1
        total=duration=0.
        for (t,y),(u,z) in zip(samples,samples[1:]):
            if not math.isfinite(y) or not math.isfinite(z):
                continue
            dt=u-t
            total+=dt*(((y-average)/norm)**2+((z-average)/norm)**2)/2
            duration+=dt
        return "ACRMS: ACRMS:"+eng(norm*math.sqrt(total/duration))
    if op in ("risefall","slewrate"):
        points=list(MeasurementCommands.risefall(signal,(a,b),{"-edgetype":"up"},line.scale,op=="slewrate"))
        label="RiseTime" if op=="risefall" else "SlewRate"
    else:
        if "-y" not in opts:
            raise ValueError("请通过 -y 指定测量阈值")
        level=number(opts["-y"])
        runs=MeasurementCommands.runs(signal,(a,b),level)
        points=list(MeasurementCommands.cycles(op,runs,{},line.scale))
        label="Frequency" if op=="freq" else "Width"
    if not points:
        return label+": "
    target=x*line.scale
    _,value=min(points,key=lambda point:abs(point[0]-target))
    if op=="freq":
        return f"Frequency: F:{eng(value)} T:{eng(1/value)}"
    return f"{label}: {eng(value)}"


def versus_signals(metric,line,number,serial):
    from waveview import Signal
    op=metric.op
    if op not in ("freq","duty"):
        raise ValueError("横轴扫描支持频率与占空比测量")
    opts=dict(zip(metric.options[::2],metric.options[1::2]))
    signal=line.signal
    bounds=signal.time[0],signal.time[-1]
    threshold=limits_option(opts,signal,bounds,"-y",50,number)
    runs=MeasurementCommands.runs(signal,bounds,threshold)
    groups=[("FVST","freq"),("PVST","period")] if op=="freq" else [("DVST","duty")]
    out=[]
    for prefix,method in groups:
        samples=list(MeasurementCommands.cycles(method,runs,{},line.scale))
        if not samples:
            raise ValueError("指定电平没有完整周期")
        samples.sort()
        x,y=zip(*samples)
        out.append(Signal(f"FVST.{prefix}_{serial}|{line.base or line.signal.name}",list(x),list(y)))
    return out
