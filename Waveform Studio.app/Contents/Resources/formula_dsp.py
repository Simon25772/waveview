"""Sampled waveform measurements and transforms for equation expressions."""
import bisect
import cmath
import itertools
import math

from loadpull import CONTOUR_NAMES
from formula_harmonic import HARMONIC_NAMES
from formula_adc import ADC_LINEARITY,DAC_OPTIONS,converter_linearity
from formula_linearity import POWER_NAMES,POWER_OPS,power_equation
from formula_spectral import SPECTRAL_NAMES, spectral_function, transform
from formula_transient import TRANSIENT_NAMES,transient_function
from formula_edges import EDGE_FUNCTIONS,EDGE_WORDS,edge_function
from formula_math import Wave, combine, crop

DSP_FUNCTIONS = set("""risetrig falltrig crossings risetime falltime slewrate
    risevst fallvst dutycycle duty_vs_t avgfreq fvst bw bw3db gain1_f gbp
    histo gdelay fft snr sndr sfdr thd enb a2d d2a create_bus""".split())
SPECTRAL_OPS={name.lower() for name in SPECTRAL_NAMES}
DSP_FUNCTIONS.update(SPECTRAL_OPS | EDGE_FUNCTIONS | POWER_OPS | POWER_NAMES | ADC_LINEARITY | HARMONIC_NAMES | TRANSIENT_NAMES | CONTOUR_NAMES)
OPTION_WORDS = set("""either rise fall time idx x y cycle_begin cycle_end highpass lowpass
    bandpass stopband firstpoint detect standard cumulativebox cumulativeline
    rectangle rectangular hann hanning hamming blackman normalized none magnitude
    default true false periodic symmetric db10 db20 bartlett welch mean linear parzen kaiser kaiserbessel gaussian blkharris blackharris""".split())
OPTION_WORDS.update(EDGE_WORDS | set("input output rising falling auto user end fit abs lsb single multiple absolute percentage".split()))


def named_arguments(op, args, keywords):
    """Resolve verified named options while rejecting duplicates and unknown settings."""
    if op=="settling_t":
        required=3
        tail=[("settle_band",None),("xend",None),("start_by","x"),("stop_by","x"),("half_error_band","false"),("occurrences","single"),("output_xaxistype","time")]
    elif op in ADC_LINEARITY:
        required,tail=2,DAC_OPTIONS
    elif op in ("bw","bw3db"):
        required=2 if op=="bw" else 1
        tail=[("band_type","lowpass"),("topline","firstpoint"),("percent",0)]
    elif op=="histo":
        required=1
        tail=[("nbins",10),("min",None),("max",None),("type","standard")]
    else:
        raise ValueError(f"{op} 的此选项须使用位置参数")
    if len(args)<required or len(args)>required+len(tail):
        raise ValueError(f"{op} 参数数目无效")
    filled=[*args,*[default for _,default in tail[len(args)-required:]]]
    positions={key:required+i for i,(key,_) in enumerate(tail)}
    for key,value in keywords:
        if key not in positions or positions[key]<len(args):
            raise ValueError(f"{op} 选项重复或不受支持：{key}")
        filled[positions.pop(key)]=value
    return filled


def number(value):
    if type(value) not in (int, float) or not math.isfinite(value):
        raise ValueError("需要有限数值参数")
    return value


def index(value, upper=None):
    value = number(value)
    if value < 1 or value != int(value) or (upper is not None and value > upper):
        raise ValueError("索引或采样点数超出允许范围")
    return int(value)


def choice(value, options):
    if value not in options:
        raise ValueError("支持的选项为 " + "、".join(str(v) for v in options))
    return value


def options(args, defaults, required):
    if not required <= len(args) <= len(defaults):
        raise ValueError(f"需要 {required} 至 {len(defaults)} 个参数（不含波形）")
    return [*args, *defaults[len(args):]]


def real_wave(w):
    if not all(cmath.isfinite(v) for v in w.values):
        raise ValueError("测量区间含未知值，请用 clip 选择连续有效的区间")
    if any(isinstance(v, complex) for v in w.values):
        return w.trace(w.time, [abs(v) for v in w.values])
    return w


def section(w, start, stop, scale):
    a = w.time[0] if start is None else number(start) / scale
    b = w.time[-1] if stop is None else number(stop) / scale
    # Inputs in seconds can round away from a native sample by one ulp.
    if math.isclose(a, w.time[0], rel_tol=4e-15): a = w.time[0]
    if math.isclose(b, w.time[-1], rel_tol=4e-15): b = w.time[-1]
    if not w.time[0] <= a < b <= w.time[-1]:
        raise ValueError("测量区间超出横轴范围或长度为零")
    return w if a == w.time[0] and b == w.time[-1] else crop(w, a, b)


def weighted_mean(w):
    return math.fsum((a+b)*.5*(t-s) for a,b,s,t in
                     zip(w.values,w.values[1:],w.time,w.time[1:])) / (w.time[-1]-w.time[0])


def threshold(w, value, percent, low=None, high=None):
    value = number(value)
    if choice(percent, (0,1)):
        a = min(w.values) if low is None else number(low)
        b = max(w.values) if high is None else number(high)
        value = a+(b-a)*value/100
    return value


def events(w, level):
    """Directional intersections, including entry and departure at flat thresholds."""
    found = [(w.time[0],0)] if w.values[0] == level else []
    for t,u,a,b in zip(w.time,w.time[1:],w.values,w.values[1:]):
        if a == b or not (a <= level <= b or b <= level <= a):
            continue
        x = t if a == level else u if b == level else t + (u-t)*((level-a)/(b-a))
        if not found or x != found[-1][0]:
            found.append((x, 1 if b>a else -1))
    return found


def in_direction(found,direction):
    return [x for x,d in found if d in (0,direction)]


def occurrence(items, n):
    i = index(n)-1
    if i >= len(items):
        raise ValueError("指定的波形事件不存在")
    return items[i]


def series(w, points, axis="time", offset=1):
    if not points:
        raise ValueError("所选区间没有完整事件")
    t,y = map(list,zip(*points))
    if choice(axis, ("idx","time")) == "idx":
        return Wave(list(range(offset,offset+len(t))),y,axis_unit="index")
    return w.trace(t,y)


def transition(w, args, scale, op):
    if op in ("risevst","fallvst"):
        a,b,p,start,stop = options(args,[None,None,0,None,None],2)
        nth,low,high = 1,None,None
    elif op == "slewrate":
        a,b,p,low,high = options(args,[None,None,0,None,None],2)
        nth,start,stop = 1,None,None
    else:
        a,b,start,p,nth,low,high = options(args,[None,None,None,0,1,None,None],2)
        stop = None
    w = real_wave(section(w,start,stop,scale))
    a,b = threshold(w,a,p,low,high),threshold(w,b,p,low,high)
    direction = 1 if b>a else -1
    if a==b or op.startswith("rise") and direction<0 or op.startswith("fall") and direction>0:
        raise ValueError("请按边沿方向指定起止阈值")
    starts = in_direction(events(w,a),direction)
    finishes = in_direction(events(w,b),direction)
    pairs = []
    start_index = finish_index = 0
    while start_index < len(starts) and finish_index < len(finishes):
        s,e = starts[start_index],finishes[finish_index]
        if e < s:
            finish_index += 1
            continue
        pairs.append((s,(e-s)*scale))
        finish_index += 1
        start_index = bisect.bisect_right(starts,e)
    if op in ("risevst","fallvst"):
        return series(w,pairs)
    duration = occurrence(pairs,nth)[1]
    if op == "slewrate":
        if duration == 0: raise ValueError("边沿时间为零，无法计算压摆率")
        return (b-a)/duration
    return duration


def cycles(w,args,scale,op):
    threshold_value = None
    start = stop = None
    percent,nth,axis,when = 0,1,"time","cycle_end"
    if op == "avgfreq":
        start,stop = options(args,[None,None],0)
        edge = "either"
    elif op == "fvst":
        threshold_value,start,stop,percent,edge,axis,when = options(
            args,[None,None,None,0,"either","time","cycle_end"],0)
        choice(edge,("either","rise","fall"))
    else:
        if op == "duty_vs_t":
            threshold_value,rise,start,stop,percent,axis,when = options(
                args,[None,0,None,None,0,"time","cycle_end"],2)
        else:
            threshold_value,rise,nth,percent = options(args,[None,0,1,0],0)
        edge = "rise" if choice(rise,(0,1)) else "fall"
    w = real_wave(section(w,start,stop,scale))
    level = weighted_mean(w) if threshold_value is None else threshold(w,threshold_value,percent)
    all_events = events(w,level)
    if edge == "either":
        direction = next((d for _,d in all_events if d),1)
    else:
        direction = 1 if edge=="rise" else -1
    starts = in_direction(all_events,direction)
    other = in_direction(all_events,-direction)
    choice(when,("cycle_begin","cycle_end"))
    points=[]
    for a,b in zip(starts,starts[1:]):
        if b <= a:
            continue
        if op.startswith("duty"):
            i = bisect.bisect_right(other,a)
            if i==len(other) or other[i] >= b:
                continue
            value = (other[i]-a if direction == 1 else b-other[i])/(b-a)
        else:
            value = 1/((b-a)*scale)
        points.append((a if when=="cycle_begin" else b,value))
    if op == "dutycycle":
        return occurrence(points,nth)[1]
    if op == "avgfreq" and points:
        return math.fsum(p[1] for p in points)/len(points)
    return series(w,points,axis,0 if op=="duty_vs_t" else 1)


def bandwidth(w,args,scale,op):
    w = real_wave(w)
    if op == "gain1_f":
        options(args,[],0)
        magnitude = w.trace(w.time,[abs(v) for v in w.values])
        return occurrence(events(magnitude,1),1)[0]*scale
    defaults = [3,"lowpass","firstpoint",0]
    if op == "gbp": args=options(args,[3],0)
    if op == "bw3db": args=[3,*args]
    bound,mode,ref,percent = options(args,defaults,1)
    if number(bound)<=0:
        raise ValueError("dB 衰减必须为正")
    choice(mode,("lowpass","highpass","bandpass","stopband"))
    if any(v==0 for v in w.values):
        raise ValueError("带宽的 dB 插值要求所选区间内的幅值非零")
    db = w.trace(w.time,[20*math.log10(abs(v)) for v in w.values])
    if ref == "firstpoint":
        top = db.values[0]
    elif ref == "detect":
        raise ValueError("请指定 firstpoint 或明确的参考 dB 电平")
    else:
        top = threshold(db,ref,percent)
    level = top-bound
    points = events(db,level)
    direction = 1 if mode in ("highpass","bandpass") else -1
    first = occurrence(in_direction(points,direction),1)
    if mode in ("bandpass","stopband"):
        following = [x for x,d in points if x>first and d==-direction]
        value=(occurrence(following,1)-first)*scale
    else:
        value=first*scale
    return value * 10**(level/20) if op=="gbp" else value


def histogram(w,args):
    w = real_wave(w)
    bins,a,b,kind = options(args,[10,None,None,"standard"],0)
    n = index(bins,262144)
    a = min(w.values) if a is None else number(a)
    b = max(w.values) if b is None else number(b)
    if b <= a: raise ValueError("直方图要求上限大于下限")
    width=(b-a)/n
    bounds=[a+i*width for i in range(1,n)]
    counts=[0]*n
    for v in w.values:
        if a<=v<=b:
            counts[bisect.bisect_left(bounds,v)]+=1
    if choice(kind,("standard","cumulativeline","cumulativebox")) != "standard":
        counts=list(itertools.accumulate(counts))
    return Wave([a+(i+.5)*width for i in range(n)],counts,axis_unit="amplitude")


def adc_equation(w,args,scale,op):
    from adc_tools import db_ratio
    start,stop,n,frequency,band,window=options(args,[None,None,None,None,None,"rectangle"],4)
    choice(window,("rectangle","rectangular"))
    frequency=number(frequency)
    # Equation Builder marks direct harmonic multiples in the displayed
    # spectrum. A harmonic outside the passband that folds back is a spur.
    trace=transform(w,[start,stop,n,window,3,"none",1,"true"],scale)
    if len(trace.time)<3: raise ValueError("ADC 频谱至少需要 8 个采样点")
    resolution=trace.time[1]
    target=frequency/resolution
    k=round(target)
    if k<1 or k>=len(trace.time) or not math.isclose(target,k,rel_tol=1e-8):
        raise ValueError("需指定落在整频点上的相干输入频率")
    stop_bin=len(trace.time)-1 if band is None else min(len(trace.time)-1,math.floor(number(band)/resolution+1e-12))
    if stop_bin<=k:
        raise ValueError("测量带宽应覆盖基波及至少一个其它频点")
    factor=max(abs(z) for z in trace.values[1:stop_bin+1])
    if not factor or not abs(trace.values[k]): raise ValueError("所选区间没有基波")
    powers=[(abs(z)/factor)**2 for z in trace.values[:stop_bin+1]]
    harmonics=math.fsum(powers[2*k::k])
    noise=math.fsum(v for i,v in enumerate(powers) if i%k)
    others=[v for i,v in enumerate(powers) if i>0 and i!=k]
    if op=="thd":return db_ratio(harmonics,powers[k])
    if op=="snr":return db_ratio(powers[k],noise)
    if op=="sfdr":return db_ratio(powers[k],max(others))
    sndr=db_ratio(powers[k],noise+harmonics)
    return (sndr-1.76)/6.02 if op=="enb" else sndr


def logic_conversion(w,args,scale,op):
    from formula_math import convert
    from tcl_dsp import quantize_signal, reconstruct_signal
    from waveview import Signal
    if op=="a2d":
        lo,hi,bits,step,start,stop=options(args,[None,None,1,None,None,None],2)
        bits=index(bits,24)
        if w.logic is not None: raise ValueError("a2d 需要模拟输入")
        source=Signal("A",w.time,w.values)
        converter=lambda a,b:quantize_signal(source,scale,a,b,bits,number(lo),number(hi),
                                              None if step is None else number(step)/scale,quantized_one=True)
    else:
        lo,hi,glitch,step,start,stop=options(args,[None,None,0,None,None,None],2)
        if w.logic is None: raise ValueError("d2a 需要数字信号或总线")
        if number(glitch)!=0: raise ValueError("d2a 当前支持最小毛刺时长为零")
        source=getattr(w.logic,"full_logic",w.logic)
        include_stop=stop is None
        converter=lambda a,b:reconstruct_signal(source,scale,a,b,number(lo),number(hi),
                                                 None if step is None else number(step)/scale,include_stop)
    start=source.time[0] if start is None else number(start)/scale
    stop=source.time[-1] if stop is None else number(stop)/scale
    if start>=stop: raise ValueError("无效的转换区间")
    result=converter(start,stop)
    result.compress_display=op=="a2d"
    return convert(result,stop,w.axis_unit)


def dsp_function(op,args,scale):
    if op not in DSP_FUNCTIONS: return NotImplemented
    if not args or not isinstance(args[0],Wave):
        raise ValueError(f"{op} 第一个参数须为波形")
    if op in SPECTRAL_OPS:return spectral_function(op,args,scale)
    w,*args=args
    if op in TRANSIENT_NAMES:return transient_function(op,w,args,scale)
    if op in ADC_LINEARITY:return converter_linearity(op,w,args,scale)
    if op in EDGE_FUNCTIONS:return edge_function(op,w,args,scale)
    if op in POWER_OPS:return power_equation(op,w,args,scale)
    if op in ("a2d","d2a"): return logic_conversion(w,args,scale,op)
    if op in ("snr","sndr","sfdr","thd","enb"):return adc_equation(w,args,scale,op)
    if op=="fft": return transform(w,args,scale)
    if op=="histo": return histogram(w,args)
    if op in ("bw","bw3db","gain1_f","gbp"): return bandwidth(w,args,scale,op)
    if op in ("dutycycle","duty_vs_t","avgfreq","fvst"): return cycles(w,args,scale,op)
    if op in ("risetime","falltime","risevst","fallvst","slewrate"): return transition(w,args,scale,op)
    if op=="gdelay":
        options(args,[],0)
        if not all(cmath.isfinite(z) and z!=0 for z in w.values):
            raise ValueError("群延时要求连续有效且非零的复数响应")
        phases=[cmath.phase(z) for z in w.values]
        if len(phases)<2 or any(b<=a for a,b in zip(w.time,w.time[1:])):
            raise ValueError("群延时要求两个以上严格递增的横轴点")
        slopes=[-math.remainder(q-p,2*math.pi)/(2*math.pi*(b-a)*scale)
                for p,q,a,b in zip(phases,phases[1:],w.time,w.time[1:])]
        return w.trace(w.time,[slopes[0],*slopes])
    if op=="crossings":
        level,edge,ordinate,axis=options(args,[None,"either","y","time"],1)
        base=real_wave(w)
        if isinstance(level,Wave):
            diff=real_wave(combine(lambda a,b:a-b,base,real_wave(level)))
            crossings=events(diff,0)
        else:
            crossings=events(base,number(level))
        choice(edge,("either","rise","fall"))
        choice(ordinate,("x","y"))
        direction={"rise":1,"fall":-1,"either":0}[edge]
        points=[(x,base.at(x) if ordinate=="y" else x*scale) for x,d in crossings
                if not direction or d in (0,direction)]
        return series(w,points,axis)
    value,n,start,percent=options(args,[None,None,None,0],2)
    part=real_wave(section(w,start,None,scale))
    points=events(part,threshold(part,value,percent))
    return occurrence(in_direction(points,1 if op=="risetrig" else -1),n)*scale
