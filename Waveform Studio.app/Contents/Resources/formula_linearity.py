"""Power-sweep compression and intercepts, discrete spectral bins and loop margins."""
from bisect import bisect_left
import math
from formula_math import Wave

POWER_NAMES={"dBCP","ipn","snr_f","get_harmonic_freq","signalAtFreq","gain_m","phase_m","dBc2V2","v2todBc"}
POWER_OPS={s.lower() for s in POWER_NAMES}


def compression(w,loss,anchor,referred):
    from formula_dsp import real_wave
    w=real_wave(w)
    y0=w.at(anchor)
    if not (anchor>0 and math.isfinite(y0) and y0>0):
        raise ValueError("外推点的输入和输出功率须为正，且位于扫描区间内")
    log_gain=math.log10(y0)-math.log10(anchor)
    last=None
    for x,y in zip(w.time,w.values):
        if x<=0 or y<=0:
            last=None
            continue
        lx,ly=math.log10(x),math.log10(y)
        delta=10*(log_gain+lx-ly)-loss
        if delta==0:return x if referred=="input" else y
        if last:
            px,py,prior=last
            if (prior<0<delta) or (delta<0<prior):
                f=-prior/(delta-prior)
                return 10**(px+f*(lx-px) if referred=="input" else py+f*(ly-py))
        last=lx,ly,delta
    raise ValueError("扫描区间内未找到指定的增益压缩点")


def intercept(w,other,order,anchor,referred):
    from formula_dsp import real_wave
    if not isinstance(other,Wave) or w.axis_unit!=other.axis_unit:
        raise ValueError("ipn 需要相同横轴的基波和互调响应")
    if order<0 or order==1:
        raise ValueError("阶数须为非负且不等于 1 的整数")
    y=real_wave(w).at(anchor)
    ref=real_wave(other).at(anchor)
    if not (y>0 and ref>0 and anchor>0 and math.isfinite(y) and math.isfinite(ref)):
        raise ValueError("外推点的输入和两路输出功率须为正，且位于共同扫描范围内")
    f=math.exp((math.log(y)-math.log(ref))/(order-1))
    return (anchor if referred=="input" else y)*f


def band_snr(w,limits):
    sf,st,nf,nt=limits
    if sf>st or nf>nt:
        raise ValueError("信号和噪声区间需按从低到高填写")
    signal=[]
    noise=[]
    for x,y in zip(w.time,w.values):
        if sf<=x<=st:signal.append(abs(y))
        elif nf<=x<=nt:noise.append(abs(y))
    if not all(map(math.isfinite,signal)) or not all(map(math.isfinite,noise)):
        raise ValueError("频带中含无效采样点")
    def level(v):
        peak=max(v,default=0.)
        if peak==0:raise ValueError("所选频带没有非零功率，请检查频点和区间")
        return 20*math.log10(peak)+10*math.log10(math.fsum((y/peak)**2 for y in v))
    return level(signal)-level(noise)


def power_equation(op,w,args,scale):
    from formula_dsp import options,number,choice
    if op in ("dbc2v2","v2todbc"):
        options(args,[],0)
        carrier=getattr(w,"carrier_magnitude",None)
        if carrier is None or not math.isfinite(carrier) or carrier<=0:
            raise ValueError("此频谱没有有效的载波幅度元数据")
        if any(isinstance(v,complex) for v in w.values):
            raise ValueError("噪声密度转换需要实值频谱")
        reference_db=20*math.log10(carrier)
        if op=="dbc2v2":
            values=[10**((v+reference_db)/10) for v in w.values]
        else:
            if any(v<0 for v in w.values):raise ValueError("平方电压谱密度不能为负")
            values=[10*math.log10(v)-reference_db if v else -math.inf for v in w.values]
        out=w.trace(w.time,values)
        out.carrier_magnitude=carrier
        return out
    if op in ("phase_m","gain_m"):
        from frequency_metrics import first_margin
        base,=options(args,[-180.],0)
        base=number(base)
        if op=="gain_m":base=-180. if base else 0.
        value=first_margin(w.values,op,base)
        if value is None:raise ValueError("响应未穿越指定相位或单位增益")
        return value
    if op=="dbcp":
        loss,anchor,referred=options(args,[None,None,"output"],2)
        return compression(w,number(loss),number(anchor)/scale,choice(referred,("input","output")))*(
            scale if referred=="input" else 1.)
    if op=="ipn":
        ref,order,anchor,referred=options(args,[None,None,None,"output"],3)
        order=number(order)
        if order!=int(order):raise ValueError("互调阶数须为整数")
        return intercept(w,ref,int(order),number(anchor)/scale,choice(referred,("input","output")))*(
            scale if referred=="input" else 1.)
    if op=="snr_f":
        return band_snr(w,[number(x)/scale for x in options(args,[None]*4,4)])
    if op=="get_harmonic_freq":
        index,=options(args,[None],1)
        i=number(index)
        if not 0<=i<len(w.time):raise ValueError("谐波索引超出范围")
        return w.time[int(i)]*scale
    freq,=options(args,[-1.],0)
    freq=number(freq)/scale
    if freq<0:return w
    j=bisect_left(w.time,freq)
    i=min(range(max(0,j-1),min(j+1,len(w.time))),key=lambda k:abs(w.time[k]-freq))
    return w.trace([w.time[i]],[w.values[i]])
