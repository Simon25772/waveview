"""ACE signal transformation and coherent ADC subcommands."""
import bisect
import math
from analysis_tools import TIME_SCALE, sample
from adc_tools import dynamic_metrics
from processing_tools import logic_at, logic_width
from tcl_views import number

COMMANDS=("sx_wf_fft","sx_adc_ac_noise","sx_a2d","sx_d2a")
UNKNOWN_AS_ZERO=str.maketrans("xz","00")


def assignments(args,allowed):
    out={}
    for token in args:
        key,sep,value=token.partition("=")
        if not sep or key not in allowed or key in out:
            raise ValueError(f"无效的转换参数 {token}")
        out[key]=number(value)
    return out


def conversion_grid(start,stop,step,scale):
    """ACE A/D advances its sampling clock in physical seconds."""
    if not math.isfinite(step) or step<=0 or (stop-start)/step>2_000_000:
        raise ValueError("采样步长须为正，每次转换最多支持 200 万个采样点")
    x,limit,delta=start*scale,stop*scale,step*scale
    while x<=limit:
        yield x/scale
        if x+delta<=x: raise ValueError("采样步长小于当前横轴分辨率")
        x+=delta


def quantize_signal(signal,scale,start,stop,bits,low,high,step=None,single=None,quantized_one=False):
    from waveview import Signal
    if signal.kind!="analog" or not signal.time or not 1<=bits<=24 or int(bits)!=bits:
        raise ValueError("A/D 需要模拟信号，位数须在 1 至 24 之间")
    bits=int(bits)
    if not signal.time[0]<=start<stop<=signal.time[-1]:
        raise ValueError("无效的 A/D 时间区间")
    if single is None and high<=low: raise ValueError("高阈值须大于低阈值")
    if single is not None and bits!=1: raise ValueError("vth 适用于 1 位 A/D")
    maximum=(1<<bits)-1
    def code(v):
        if not math.isfinite(v): return "x"*bits
        if single is not None: return str(int(v>single))
        if bits==1 and not quantized_one: return "0" if v<=low else "1" if v>=high else "x"
        k=math.floor(max(0.,min(1.,(v-low)/(high-low)))*maximum+.5)
        return format(k,f"0{bits}b")
    times,words=[],[]
    def emit(x,v,force=False):
        if times and times[-1]==x:
            words[-1]=v
        elif force or not words or v!=words[-1]:
            times.append(x)
            words.append(v)
    if step is not None:
        for x in conversion_grid(start,stop,step,scale):
            emit(x,code(sample(signal,x)),bits>1)
    else:
        t=[start,*signal.time[bisect.bisect_right(signal.time,start):bisect.bisect_left(signal.time,stop)],stop]
        y=[sample(signal,start),*signal.values[bisect.bisect_right(signal.time,start):bisect.bisect_left(signal.time,stop)],sample(signal,stop)]
        emit(start,code(y[0]))
        for t1,t2,a,b in zip(t,t[1:],y,y[1:]):
            if a!=b and math.isfinite(a) and math.isfinite(b):
                rising=b>a
                if bits==1 and not quantized_one:
                    levels=[(single,"1" if rising else "0")] if single is not None else (
                        [(low,"x"),(high,"1")] if rising else [(high,"x"),(low,"0")])
                    for level,word in levels:
                        if (a<=level<b if rising else b<=level<a):
                            emit(t1+(t2-t1)*(level-a)/(b-a),word)
                else:
                    n1=(min(a,b)-low)/(high-low)*maximum
                    n2=(max(a,b)-low)/(high-low)*maximum
                    first=max(0,math.ceil(n1-.5))
                    last=min(maximum-1,math.floor(n2-.5))
                    if last-first+len(times)>2_000_000:
                        raise ValueError("转换事件超过 200 万，请指定采样步长")
                    iterator=range(first,last+1) if rising else range(last,first-1,-1)
                    for k in iterator:
                        level=low+(k+.5)*(high-low)/maximum
                        emit(t1+(t2-t1)*(level-a)/(b-a),format(k+1,f"0{bits}b"),True)
            emit(t2,code(b),t2==stop)
    return Signal(f"A2D({signal.name})",times,words,"digital" if bits==1 else "bus")


def reconstruct_signal(signal,scale,start,stop,low,high,step=None,include_stop=True):
    from waveview import Signal
    width=logic_width(signal)
    if not signal.time or not signal.time[0]<=start<=stop or high<=low:
        raise ValueError("无效的 D/A 电平或时间区间")
    def value(word):
        # The ACE DAC treats each undriven or unknown bit as a zero bit.
        code=int(word.translate(UNKNOWN_AS_ZERO),2)
        return low+(high-low)*code/((1<<width)-1)
    if step is not None:
        if not math.isfinite(step) or step<=0 or (stop-start)/step>2_000_000:
            raise ValueError("D/A 采样间隔无效或点数超限")
        count=math.ceil((stop-start)/step)
        t=[start+i*step for i in range(count)]
        if include_stop and math.isclose(start+count*step,stop,rel_tol=0.,abs_tol=4*math.ulp(stop)):
            t.append(stop)
        if not t: raise ValueError("D/A 区间没有采样点")
        return Signal(f"D2A({signal.name})",t,[value(logic_at(signal,x,width)) for x in t])
    begin=bisect.bisect_right(signal.time,start)
    end=bisect.bisect_right(signal.time,stop)
    t=[start,*signal.time[begin:end]]
    y=[value(logic_at(signal,start,width)),*[value(v) for v in signal.values[begin:end]]]
    if width==1:
        indices=[i for i,word in enumerate(y) if i==0 or i==len(y)-1 or word!=y[i-1]]
        t,y=[t[i] for i in indices],[y[i] for i in indices]
        out_t,out_y=[t[0]],[y[0]]
        for i in range(1,len(t)):
            if y[i]!=y[i-1]:
                # Native single-bit D/A uses a 10 ps edge. Fit it before the next transition.
                edge=min(1e-11/scale, t[i+1]-t[i] if i+1<len(t) else math.inf)
                out_t.extend((t[i],t[i]+edge))
                out_y.extend((y[i-1],y[i]))
            else:
                out_t.append(t[i]);out_y.append(y[i])
        t,y=out_t,out_y
    return Signal(f"D2A({signal.name})",t,y)


class DSPCommands:
    def __init__(self,engine):
        self.e=engine
        for name,callback in zip(COMMANDS,(self.fft,self.adc_noise,self.a2d,self.d2a)):
            engine.register(name,callback)
        if engine.viewer is not None:
            engine.register("sx_dump_adc",self.dump_adc)

    def dump_adc(self,path,fmt):
        from adc_report import save_dashboard,show_dashboard
        save_dashboard(show_dashboard(self.e.viewer).canvas,path,fmt)

    def target(self,w):
        h=self.e.scanner.resolve(w)
        return h,self.e.signal(h),self.e.file_of(h).data

    def fft(self,w,n,window,start,stop):
        h,signal,data=self.target(w)
        from formula_spectral import WINDOWS
        key={"blackman-harris":"blkharris","kaiser-bessel":"kaiserbessel"}.get(window.lower(),window.lower())
        if key not in WINDOWS:raise ValueError("未知的 FFT 窗函数")
        return self.e.full_expression(f"dft({h},{number(start)!r},{number(stop)!r},{int(n)},{key})")

    def a2d(self,w,*args):
        h,s,d=self.target(w)
        p=assignments(args,{"bits","vth","vl","vh","ts","start"})
        scale=self.e.scale(h)
        bits=p.get("bits",1)
        if bits>1 and not {"vl","vh"}<=p.keys(): raise ValueError("多位 A/D 需要 vl 与 vh")
        single=p.get("vth",0. if bits==1 and not ("vl" in p or "vh" in p) else None)
        signal=quantize_signal(s,scale,p.get("start",s.time[0]*scale)/scale,s.time[-1],bits,
                               p.get("vl",0.),p.get("vh",1.),p["ts"]/scale if "ts" in p else None,single)
        signal.axis_unit=d.unit
        return self.e.publish_computed(signal,d)

    def d2a(self,w,*args):
        h,s,d=self.target(w)
        p=assignments(args,{"vl","vh","ts","start"})
        scale=self.e.scale(h)
        signal=reconstruct_signal(s,scale,p.get("start",s.time[0]*scale)/scale,
                                  s.time[-1],p.get("vl",0.),p.get("vh",1.),p["ts"]/scale if "ts" in p else None)
        signal.axis_unit=d.unit
        return self.e.publish_computed(signal,d)

    def adc_noise(self,w,*args):
        h,s,d=self.target(w)
        p=self.e.measurements.options(args,{"-numpts","-start","-fclk","-fin","-finnum","-stop","-thd","-snr",
            "-sampletype","-fftwinfnt","-numbits","-codemax","-codemin","-sigtype"},{
                "-measdata","-userf","-usestop","-byrange","-notcodevalue"})
        if (d.unit not in TIME_SCALE or s.kind!="analog" or p.get("-sigtype","sine").lower()!="sine" or
            p.get("-sampletype","coherent").lower()!="coherent" or
            p.get("-fftwinfnt","rect").lower()[:3]!="rec"):
            raise ValueError("ADC 频谱命令支持时域单音的相干矩形窗分析")
        n=int(p.get("-numpts",16384))
        if not 32<=n<=262144 or n & (n-1):
            raise ValueError("numpts 应为 32 至 262144 之间的 2 的幂")
        scale=self.e.scale(h)
        fs=number(p.get("-fclk",1))
        if fs<=0:raise ValueError("fclk 必须为正")
        if "-measdata" in p:
            i=int(p.get("-start",0))
            if i<0 or i+n>len(s.time): raise ValueError("记录超出有效样本范围")
            v=list(s.values[i:i+n])
            t=[x*scale for x in s.time[i:i+n]]
        else:
            a=number(p.get("-start",s.time[0]*scale))
            if "-usestop" in p:
                b=number(p.get("-stop",s.time[-1]*scale))
                if b<=a:raise ValueError("stop 应大于 start")
                fs=n/(b-a)
            t=[a+i/fs for i in range(n)]
            v=[sample(s,x/scale) for x in t]
        if not all(map(math.isfinite,v)): raise ValueError("记录中有未知样本")
        k=int(p["-finnum"]) if "-finnum" in p else None
        if k is None and "-fin" in p:
            bin_value=number(p["-fin"])*(t[-1]-t[0])*n/(n-1)
            k=round(bin_value)
            if not math.isclose(bin_value,k,abs_tol=1e-5):
                raise ValueError("输入频率需要与记录相干")
        if "-byrange" in p:
            if not {"-codemin","-codemax"}<=p.keys():raise ValueError("byrange 需要 codemin、codemax")
            low,high=int(p["-codemin"]),int(p["-codemax"])
        else:
            bits=int(p.get("-numbits",6))
            if not 1<=bits<=32:raise ValueError("numbits 应在 1 至 32 之间")
            low,high=0,(1<<bits)-1
        if low>=high:raise ValueError("无效的码值范围")
        if "-notcodevalue" in p:
            ymin,ymax=min(v),max(v)
            if ymin==ymax: raise ValueError("没有信号动态范围")
            codes=[min(high,low+math.floor((y-ymin)/(ymax-ymin)*(high-low+1))) for y in v]
        else:
            codes=[max(low,min(high,math.floor(y+.5))) for y in v]
        order=int(p.get("-thd",8))
        noise_order=int(p.get("-snr",8))
        spectra=[] if self.e.viewer is not None else None
        rows,_=dynamic_metrics(t,codes,"s",order,k,spectra)
        metrics={a:b for a,b,_ in rows}
        if noise_order!=order:
            metrics["SNR"]=next(b for a,b,_ in dynamic_metrics(t,codes,"s",noise_order,k)[0] if a=="SNR")
        if spectra is not None:
            from adc_report import ADCReport,dynamic_graphs
            rows=[(name,metrics[name],unit) for name,_,unit in rows]
            viewer=self.e.viewer
            viewer._adc_report=ADCReport(s.name,rows,dynamic_graphs(t,codes,"s",spectra[0],rows))
            dashboard=getattr(viewer,"_adc_dashboard",None)
            if dashboard and dashboard.window.winfo_exists():dashboard.update(viewer._adc_report)
        return tuple(f"{metrics[key]:.6f}" for key in ("ENOB（满量程正弦）","SINAD","SNR","THD","SFDR"))
