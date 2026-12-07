"""Coordinate-based graph measurement results for export and generated panels."""
import math
from statistics import fmean, stdev

from analysis_tools import numeric
from graph_measure import anchor_value, delay_points, limits_option
from monitors import interval_stats
from power_measure import options_dict
from tcl_measurements import MeasurementCommands
from waveview import Signal


def sample_result(op, line, ref, options, number):
    s = line.signal
    opts = options_dict(options)
    if op in ("data", "ydiff"):
        x = number(opts["-x"]) if "-x" in opts else (s.time[0]/2+s.time[-1]/2)*line.scale
        val = anchor_value(s,x/line.scale)
        if op == "ydiff":
            val = anchor_value(ref.signal,x/ref.scale)-val
        return ("XY_Y" if op == "data" else "YDiff"),val
    vals = [n for i in range(len(s.time)) if math.isfinite(n := numeric(s,i))]
    if not vals:
        raise ValueError("该扫描轨道没有有效样点")
    if op in ("average","rms","acrms"):
        avg,rms=interval_stats(s,(s.time[0],s.time[-1]))[2:]
        if avg is None:
            raise ValueError("积分区间为空")
        if op == "acrms":
            integral=duration=0.
            for i in range(1,len(s.time)):
                a,b = numeric(s,i-1),numeric(s,i)
                if math.isfinite(a) and math.isfinite(b):
                    dt=s.time[i]-s.time[i-1]
                    integral+=dt*((a-avg)**2+(b-avg)**2)/2
                    duration+=dt
            return "ACRMS",math.sqrt(integral/duration)
        return ("Average",avg) if op=="average" else ("RMS",rms)
    if op in ("xatmin","xatmax"):
        extreme=(min if op=="xatmin" else max)(vals)
        idx=next(i for i in range(len(s.time)) if numeric(s,i)==extreme)
        return ("XMin" if op=="xatmin" else "XMax"),s.time[idx]*line.scale
    stats={"mean":("Mean",fmean),"min":("Min",min),"max":("Max",max),"stddev":("STD",stdev),
           "baseline":("Baseline",min),"topline":("Topline",max),"peak2peak":("P2P",lambda v:max(v)-min(v))}
    if op not in stats:
        raise ValueError("该图形测量尚不支持逐参数导出")
    name,func=stats[op]
    return name,func(vals)


def threshold_series(op,line,options,number,family=()):
    opts=options_dict(options)
    s=line.signal
    a,b=s.time[0],s.time[-1]
    y=limits_option(opts,s,(a,b),"-y",50,number)
    if op=="fvst":
        lo=number(opts["-x1"])/line.scale if "-x1" in opts else a
        hi=number(opts["-x2"])/line.scale if "-x2" in opts else b
        if lo>hi:
            lo,hi=hi,lo
        runs=MeasurementCommands.runs(s,(max(lo,a),min(hi,b)),y)
        signals=[]
        for name,key in (("频率","freq"),("周期","period")):
            rows=sorted(MeasurementCommands.cycles(key,runs,{},line.scale))
            if not rows:
                raise ValueError("选定的区间内没有完整周期")
            signals.append(Signal(name+" · "+s.name,[t for t,_ in rows],[v for _,v in rows]))
        return signals
    x=number(opts["-x"]) if "-x" in opts else (a/2+b/2)*line.scale
    kind=opts.get("-crosstype","rising")
    width=number(opts["-width"]) if "-width" in opts else (b-a)*line.scale/10
    hits=[]
    for member in family or (line,):
        sig=member.signal
        if kind=="vcrossing":
            value=anchor_value(sig,x/member.scale)
            if abs(value-y)<=width/2:
                hits.append(value)
        else:
            for up,down in MeasurementCommands.runs(sig,(sig.time[0],sig.time[-1]),y):
                edges=up if kind=="rising" else down if kind=="falling" else (*up,*down)
                hits.extend(t*member.scale for t in edges if abs(t*member.scale-x)<=width/2)
    if not hits:
        raise ValueError("选定范围内没有交点")
    return [Signal("交点 · "+s.name,list(range(len(hits))),sorted(hits))]
