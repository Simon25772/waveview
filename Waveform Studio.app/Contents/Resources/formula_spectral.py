"""DFT, Welch power spectra, and evaluation of a Fourier series on a time axis."""
import bisect
import cmath
import math
from analysis_tools import TIME_SCALE, radix2_fft
from formula_math import Wave,combine

SPECTRAL_NAMES={"dft","dftbb","psd","psdbb","ift","fourEval","spectralPower","sPowerDiffVI","sPowerDiffVR"}
WINDOWS=("rectangle","rectangular","hann","hanning","hamming","blackman","bartlett","welch","gaussian","kaiser","kaiserbessel","parzen","blkharris","blackharris")


def bessel_i0(x):
    value=term=1.
    k=0
    while term>value*1e-16:
        k+=1
        term*=(x/(2*k))**2
        value+=term
    return value


def weights(n,window,sampling,alpha=3):
    if window not in WINDOWS:
        raise ValueError("频谱窗支持 "+", ".join(WINDOWS))
    if window in ("rectangle","rectangular"):
        return [1.]*n
    if n%2:
        return weights(n-1,window,sampling,alpha)+[1.]
    length=n+1 if sampling=="periodic" else n
    if window in ("gaussian","kaiser","kaiserbessel"):
        if type(alpha) not in (float,int) or not 0<=alpha<=20:
            raise ValueError("窗参数 alpha 须为 0 至 20 的有限数值")
        beta=math.pi*alpha
        norm=bessel_i0(beta)
    result=[]
    for i in range(n):
        fraction=i/(length-1)
        theta=2*math.pi*fraction
        if window in ("hann","hanning"): value=.5-.5*math.cos(theta)
        elif window=="hamming": value=.54-.46*math.cos(theta)
        elif window=="blackman": value=.42323-.49755*math.cos(theta)+.07922*math.cos(2*theta)
        elif window in ("blkharris","blackharris"):
            value=.35875-.48829*math.cos(theta)+.14128*math.cos(2*theta)-.01168*math.cos(3*theta)
        elif window=="parzen":
            x=abs(2*i/n-1)
            value=2*(1-x)**3 if x>.5 else 1-6*x*x+6*x**3
        elif window in ("kaiser","kaiserbessel","gaussian"):
            dist=abs(i-n//2) if window=="kaiser" else abs(i-(n-1)/2)-.5
            x=2*dist/n
            value=math.exp(-.5*(alpha*x/2)**2) if window=="gaussian" else bessel_i0(beta*math.sqrt(max(0.,1-x*x)))/norm
        elif window=="bartlett": value=1-abs(2*fraction-1)
        else: value=1-((2*i-length+1)/(length+1))**2
        result.append(value)
    return result


def discrete_fourier(buffer):
    """In-place forward DFT. Bluestein converts other lengths to a radix-2 convolution."""
    n=len(buffer)
    if not n & (n-1):
        radix2_fft(buffer)
        return
    size=1<<(2*n-2).bit_length()
    chirp=[cmath.exp(-1j*math.pi*((i*i)%(2*n))/n) for i in range(n)]
    left=[v*z for v,z in zip(buffer,chirp)]+[0j]*(size-n)
    right=[0j]*size
    for i,z in enumerate(chirp):
        right[i]=right[-i]=z.conjugate()
    radix2_fft(left)
    radix2_fft(right)
    work=[(a*b).conjugate() for a,b in zip(left,right)]
    radix2_fft(work)
    buffer[:]=[z*work[i].conjugate()/size for i,z in enumerate(chirp)]


def polar_at(w,x):
    i=bisect.bisect_right(w.time,x)-1
    if i<0 or x>w.time[-1]:return math.nan
    a=w.values[i]
    if x==w.time[i] or i==len(w.time)-1:return a
    b=w.values[i+1]
    t=(x-w.time[i])/(w.time[i+1]-w.time[i])
    pa,pb=cmath.phase(a),cmath.phase(b)
    return cmath.rect((1-t)*abs(a)+t*abs(b),pa+t*math.remainder(pb-pa,2*math.pi))


def sampled(w,start,stop,n,scale,polar=False):
    from formula_dsp import section
    if w.axis_unit and w.axis_unit not in TIME_SCALE:
        raise ValueError("频谱变换需要时域数据")
    source=w
    w=section(w,start,stop,scale)
    if not all(cmath.isfinite(v) for v in w.values):
        raise ValueError("频谱区间含有未知数值")
    duration=(w.time[-1]-w.time[0])*scale
    getter=(lambda x:polar_at(source,x)) if polar else source.at
    v=[getter(w.time[0]+(w.time[-1]-w.time[0])*i/n) for i in range(n)]
    return v,duration


def transform(w,args,scale,op="fft"):
    from formula_dsp import choice,index,number,options
    a,b,n,window,alpha,norm,reference,suppress,dual,gain,factor,span,sampling=options(
        args,[None,None,None,"rectangle",3,"none",1,"false","false","none",0,1,"symmetric"],3)
    n=index(n,262144)
    if n<2 or op=="fft" and n & (n-1):
        raise ValueError("FFT 需要至少两个点且为 2 的幂，其他点数可用 dft")
    choice(sampling,("symmetric","periodic"))
    choice(gain,("none","default","magnitude"))
    choice(norm,("none","normalized","user-defined"))
    dual=choice(dual,("true","false"))=="true"
    suppress=choice(suppress,("true","false"))=="true"
    span=number(span)
    if span<=0:raise ValueError("ADC 满量程须为正")
    complex_input=any(isinstance(z,complex) for z in w.values)
    v,duration=sampled(w,a,b,n,scale,complex_input and op!="dftbb")
    if op=="dft" and n&(n-1) and complex_input:
        # Native non-radix-2 DFT takes the real projection after polar interpolation.
        # dftbb retains both quadratures for arbitrary sample counts.
        v=[z.real for z in v]
    window_weights=weights(n,window,sampling,alpha)
    baseline=sum(v)/n if suppress else 0.
    buffer=[weight*((y-baseline)/span) for y,weight in zip(v,window_weights)]
    discrete_fourier(buffer)
    g=math.fsum(window_weights)/n if gain=="default" else number(factor) if gain=="magnitude" else 1.
    if g<=0:raise ValueError("相干增益须为正")
    baseband=op=="dftbb"
    bins=range(1-(n+1)//2,n//2) if dual else range(n if baseband else n//2)
    values=[buffer[k]*(1 if dual or baseband or not k else 2)/(n*g) for k in bins]
    if norm!="none":
        divisor=max(map(abs,values)) if norm=="normalized" else number(reference)
        if divisor<=0:raise ValueError("归一化参考值须为正")
        values=[z/divisor for z in values]
    return Wave([k/duration for k in bins],values,axis_unit="Hz")


def power_density(w,args,scale,baseband):
    from formula_dsp import choice,index,number,options
    a,b,n,window,alpha,length,trend,gain,factor=options(
        args,[None,None,None,"rectangle",1,256,"none","none",0],3)
    n=index(n,262144)
    length=1<<(index(length,262144)-1).bit_length()
    if length<2:raise ValueError("PSD 窗长至少为 2")
    n=max(n,length)
    choice(trend,("none","mean","linear"))
    choice(gain,("none","default","magnitude"))
    v,duration=sampled(w,a,b,n,scale)
    if not baseband and any(isinstance(y,complex) and y.imag for y in v):
        raise ValueError("复数功率谱请使用 psdbb 的 I/Q 输入")
    window_weights=weights(length,window,"periodic",alpha)
    g=math.fsum(window_weights)/length if gain=="default" else number(factor) if gain=="magnitude" else 1.
    if g<=0:raise ValueError("相干增益须为正")
    bins=range(1-length//2,length//2) if baseband else range(length//2)
    power=[0.]*len(bins)
    segments=0
    center=(length-1)/2
    variance=length*(length*length-1)/12
    for i in range(0,n-length+1,length//2):
        data=v[i:i+length]
        if trend!="none":
            intercept=sum(data)/length
            slope=sum((j-center)*y for j,y in enumerate(data))/variance if trend=="linear" else 0.
            data=[y-intercept-(j-center)*slope for j,y in enumerate(data)]
        buffer=[y*weight for y,weight in zip(data,window_weights)]
        radix2_fft(buffer)
        for j,k in enumerate(bins):
            power[j]+=abs(buffer[k])**2*(1 if baseband or k==0 else 2)
        segments+=1
    factor=(duration/n)/(segments*math.fsum(y*y for y in window_weights)*g*g)
    return Wave([k*n/(length*duration) for k in bins],[value*factor for value in power],axis_unit="Hz")


def inverse(w,args,scale):
    from formula_dsp import number,options
    freq,harm=options(args,[None,None],2)
    freq=number(freq)
    harm=number(harm)
    if freq<=0 or int(harm)!=harm or not 0<=harm<=131072:raise ValueError("基频须为正，最高谐波须为 0 至 131072 的整数")
    harm=int(harm)
    n=max(4,1<<(max(1,harm*2)-1).bit_length())
    bins=[0j]*n
    for k in range(min(harm+1,n//2)):
        x=k*freq/scale
        if x>w.time[-1] and not math.isclose(x,w.time[-1],rel_tol=1e-14):break
        z=polar_at(w,min(x,w.time[-1]))
        if not cmath.isfinite(z):raise ValueError("所选谐波频点无有效频谱值")
        if k==0 or 2*k==n:
            bins[k]=z.real
        else:
            bins[k]=z.conjugate()/2
            bins[-k]=z/2
    radix2_fft(bins)
    return Wave([i/(n*freq) for i in range(n)],[v.real for v in bins],axis_unit="s")


def fourier_series(w,args,scale):
    from formula_dsp import number,options
    a,b,dt,baseband=options(args,[None,None,None,0],3)
    a,b,dt=number(a),number(b),number(dt)
    if baseband not in (0,1,"false","true"):raise ValueError("baseband 参数须为 0 或 1")
    if b<a or dt<=0 or (b-a)/dt>1_000_000:
        raise ValueError("无效的逆变换时间区间或采样间隔")
    n=math.floor((b-a)/dt)+1
    if n*len(w.values)>30_000_000:raise ValueError("傅里叶级数评估点数过多，可使用 ift 或增大时间步长")
    t=[a+i*dt for i in range(n)]
    if math.isclose(t[-1],b,rel_tol=1e-14): t[-1]=b
    elif t[-1]<b:t.append(b)
    if not all(cmath.isfinite(z) for z in w.values):raise ValueError("频谱含未知的系数")
    values=[]
    for x in t:
        z=sum(c*cmath.exp(2j*math.pi*(f*scale)*x) for f,c in zip(w.time,w.values))
        values.append(abs(z) if baseband in (1,"true") else z.real)
    return Wave(t,values,axis_unit="s")


def spectral_function(op,args,scale):
    from formula_dsp import options,number
    w,*params=args
    if op in ("spectralpower","spowerdiffvi","spowerdiffvr"):
        expect={"spectralpower":2,"spowerdiffvi":4,"spowerdiffvr":3}[op]
        if len(args)!=expect or not all(isinstance(v,Wave) for v in args[:expect-(op=="spowerdiffvr")]):
            raise ValueError(f"{op} 的信号参数数目无效")
        if op=="spectralpower": return combine(lambda i,v:.5*(v*i.conjugate()).real,*args)
        if op=="spowerdiffvi": return combine(lambda a,b,c,d:.5*((a-b)*(c-d).conjugate()).real,*args)
        r=number(args[-1])
        if r<=0:raise ValueError("负载电阻须为正")
        return combine(lambda a,b:.5*abs(a-b)**2/r,*args[:2])
    if op in ("dftbb","psdbb"):
        if not params or not isinstance(params[0],Wave):raise ValueError(f"{op} 需要 I、Q 两条波形")
        w=combine(complex,w,params[0])
        params=params[1:]
    if op in ("dft","dftbb"):return transform(w,params,scale,op)
    if op in ("psd","psdbb"):return power_density(w,params,scale,op=="psdbb")
    if op=="ift":return inverse(w,params,scale)
    return fourier_series(w,params,scale)
