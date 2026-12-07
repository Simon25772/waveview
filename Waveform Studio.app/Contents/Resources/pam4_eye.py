"""Finite-record PAM4 eyes, conditional threshold errors and Gray-decoded BER."""
from array import array
from bisect import bisect_right
from dataclasses import dataclass
import csv
import math
from statistics import fmean,pstdev

from analysis_tools import numeric,sample

GRAY=(0,1,3,2)


@dataclass
class Opening:
    threshold: float
    left: float
    right: float
    phase: float
    lower: float
    upper: float
    n: int
    crossings: int
    compared: int
    errors: int
    reference_height: float | None

    @property
    def width(self):
        return self.right-self.left

    @property
    def height(self):
        return max(0.,self.upper-self.lower)


def classify_levels(values):
    valid=[x for x in values if math.isfinite(x)]
    if len(set(valid))<4:
        raise ValueError("有效采样未显现四个不同电平")
    low,high=min(valid),max(valid)
    centers=[low+(high-low)*i/3 for i in range(4)]
    for _ in range(64):
        cuts=[(a+b)/2 for a,b in zip(centers,centers[1:])]
        sums=[0.]*4
        counts=[0]*4
        for x in valid:
            i=bisect_right(cuts,x)
            counts[i]+=1
            sums[i]+=x
        if not all(counts):
            raise ValueError("有空电平组，请手动指定四个电平或调整采样相位")
        changed=[a/n for a,n in zip(sums,counts)]
        if max(abs(a-b) for a,b in zip(changed,centers))<=(high-low)*1e-10:
            break
        centers=changed
    return changed


def reference_symbol(ref,t):
    if ref is None or not ref.time or not ref.time[0]<=t<=ref.time[-1]:
        return None
    if ref.kind in ("digital","bus"):
        i=bisect_right(ref.time,t)-1
        value=ref.values[i]
        if any(c not in "01" for c in value):
            return None
        n=int(value,2)
    else:
        val=sample(ref,t)
        if not math.isfinite(val):
            return None
        n=round(val)
        if abs(val-n)>1e-4:
            return None
    return n if 0<=n<=3 else None


def crossing_window(phases,at):
    """Circular interval free of observed crossings that contains the sampling phase."""
    if not phases:
        return at,at
    left=max((x for x in phases if x<=at),default=max(phases)-1)
    right=min((x for x in phases if x>at),default=min(phases)+1)
    return left,right


def analyze(signal,ui,*,origin=None,phase=.5,levels=None,reference=None,bins=65,rows=96,timing="fixed",bounds=None):
    if timing not in ("fixed","width","height","middle"):
        raise ValueError("不支持的眼中心定位方式")
    if signal.kind!="analog" or len(signal.time)<2:
        raise ValueError("PAM4 需要有足够采样点的模拟信号")
    if not (math.isfinite(ui) and ui>0 and math.isfinite(phase) and 0<=phase<1 and 9<=bins<=257 and 16<=rows<=256):
        raise ValueError("检查 UI、采样相位与网格尺寸")
    first,last=signal.time[0],signal.time[-1]
    origin=first if origin is None else origin
    if bounds is not None:
        if len(bounds)!=2 or not all(map(math.isfinite,bounds)) or bounds[0]>=bounds[1]:
            raise ValueError("分析区间须递增且有限")
        first,last=max(first,bounds[0]),min(last,bounds[1])
    if not math.isfinite(origin):
        raise ValueError("时钟原点需要有限数值")
    start_ratio=(first-origin)/ui
    end_ratio=(last-origin)/ui
    # HSPICE POST coordinates are rounded. Admit an endpoint within the last
    # stored significant digit, while excluding partially captured symbols.
    start=math.ceil(start_ratio-1e-7)
    end=math.floor(end_ratio+1e-7)
    count=end-start
    if count<4:
        raise ValueError("录制区间至少需要四个完整符号")
    if count*bins>25_000_000:
        raise ValueError("时间窗超过 2500 万个折叠采样点，请裁剪数据或调低相位网格")
    tcenter=[origin+(i+phase)*ui for i in range(start,end)]
    centers=array('d',(sample(signal,t) for t in tcenter))
    if levels is None:
        levels=classify_levels(centers)
    if len(levels)!=4 or not all(map(math.isfinite,levels)) or any(a>=b for a,b in zip(levels,levels[1:])):
        raise ValueError("四个判决电平必须有限且严格递增")
    cuts=[(a+b)/2 for a,b in zip(levels,levels[1:])]
    classes=[bisect_right(cuts,val) if math.isfinite(val) else None for val in centers]
    readings=[[y for y,k in zip(centers,classes) if k==j] for j in range(4)]
    if not all(readings):
        raise ValueError("当前相位和电平设置没有观测到四个不同符号")
    means=[fmean(values) for values in readings]
    floor=min(min(values) for values in readings)
    ceiling=max(max(values) for values in readings)
    lo_t,hi_t=origin+start*ui,origin+end*ui
    phases=[[] for _ in cuts]
    prev=None
    for i,t in enumerate(signal.time):
        y=numeric(signal,i)
        if math.isfinite(y):
            if lo_t<=t<=hi_t:
                floor=min(floor,y)
                ceiling=max(ceiling,y)
            if prev is not None:
                a,b=prev
                for n,cut in enumerate(cuts):
                    if b<cut<=y or y<=cut<b:
                        xt=a+(t-a)*(cut-b)/(y-b)
                        if lo_t<=xt<hi_t:
                            phases[n].append(((xt-origin)/ui)%1)
            prev=t,y
        else:
            prev=None
    margin=max((ceiling-floor)*.02,1e-15)
    floor-=margin
    ceiling+=margin
    grid=[[0]*rows for _ in range(bins)]
    minima=[[math.inf]*4 for _ in range(bins)]
    maxima=[[-math.inf]*4 for _ in range(bins)]
    true_min=[[math.inf]*4 for _ in range(bins)]
    true_max=[[-math.inf]*4 for _ in range(bins)]
    threshold_errors=[[0]*3 for _ in range(bins)]
    compared=[0]*bins
    bit_errors=[0]*bins
    symbol_errors=[0]*bins
    times=[(b+.5)/bins for b in range(bins)]
    phase_index=min(range(bins),key=lambda i:abs(times[i]-phase))
    times[phase_index]=phase
    for j,c in enumerate(classes):
        # A reference is a symbol decision at the fixed receiver phase, independent
        # of which phase we are testing on the captured analog waveform.
        expected=reference_symbol(reference,tcenter[j])
        for b,fraction in enumerate(times):
            t=origin+(start+j+fraction)*ui
            y=centers[j] if b==phase_index else sample(signal,t)
            if not math.isfinite(y):
                continue
            row=max(0,min(rows-1,int((y-floor)/(ceiling-floor)*rows)))
            grid[b][row]+=1
            if c is not None:
                minima[b][c]=min(minima[b][c],y)
                maxima[b][c]=max(maxima[b][c],y)
            if expected is not None:
                true_min[b][expected]=min(true_min[b][expected],y)
                true_max[b][expected]=max(true_max[b][expected],y)
                decoded=bisect_right(cuts,y)
                compared[b]+=1
                symbol_errors[b]+=int(decoded!=expected)
                bit_errors[b]+=(GRAY[decoded]^GRAY[expected]).bit_count()
                for n in range(3):
                    threshold_errors[b][n]+=int((expected>n)!=(decoded>n))
    def widest_center(crossings):
        if not crossings:return phase
        xs=sorted(set(crossings))
        gaps=[(a,b) for a,b in zip(xs,xs[1:]+[xs[0]+1])]
        left,right=max(gaps,key=lambda p:p[1]-p[0])
        return ((left+right)/2)%1
    def height(k,b):
        return min(minima[b][k+1:])-max(maxima[b][:k+1])
    eyes=[]
    for k,cut in enumerate(cuts):
        if timing=="fixed":
            bi=phase_index
        elif timing=="height":
            bi=max(range(bins),key=lambda b:(height(k,b) if math.isfinite(height(k,b)) else -math.inf,
                                              -abs(times[b]-phase)))
        else:
            target=widest_center(phases[k if timing=="width" else 1])
            bi=min(range(bins),key=lambda b:abs(times[b]-target))
        left,right=crossing_window(phases[k],times[bi])
        low=max(maxima[bi][:k+1])
        high=min(minima[bi][k+1:])
        if not math.isfinite(low) or not math.isfinite(high):
            raise ValueError("所选眼中心缺少上下电平的有效样本")
        conditional=min(true_min[bi][k+1:])-max(true_max[bi][:k+1])
        eyes.append(Opening(cut,left,right,times[bi],low,high,sum(grid[bi]),len(phases[k]),
                            compared[bi],threshold_errors[bi][k],max(0.,conditional) if math.isfinite(conditional) else None))
    return dict(eyes=eyes,levels=list(levels),mean=means,rms=[pstdev(v) for v in readings],
                span=[max(v)-min(v) for v in readings],population=list(map(len,readings)),ui=ui,
                phase=phase,index=phase_index,count=count,phases=times,limits=(floor,ceiling),
                density=grid,compared=compared,bit_errors=bit_errors,symbol_errors=symbol_errors,
                threshold_errors=threshold_errors)


def export(path,result,unit):
    from workspace_io import write_text_atomically
    with write_text_atomically(path) as fp:
        w=csv.writer(fp)
        w.writerow(["UI",result["ui"],unit,"sample_phase_UI",result["phase"],"symbols",result["count"]])
        w.writerow(["eye","decision_threshold","width_UI","height","left_UI","right_UI","center_UI",
                    "sample_phase_UI","sample_population","crossings","reference_symbols","threshold_errors","reference_conditioned_height"])
        for i,e in enumerate(result["eyes"]):
            w.writerow([i,e.threshold,e.width,e.height,e.left,e.right,((e.left+e.right)/2)%1,e.phase,
                        e.n,e.crossings,e.compared,e.errors if e.compared else "",e.reference_height if e.reference_height is not None else ""])
        w.writerow(["level","mean","rms_deviation","peak_to_peak","population"])
        for values in zip(range(4),result["mean"],result["rms"],result["span"],result["population"]):
            w.writerow(values)
        w.writerow(["phase_UI","reference_symbols","Gray_bit_errors","symbol_errors",
                    "threshold_0_errors","threshold_1_errors","threshold_2_errors"])
        for i,t in enumerate(result["phases"]):
            n=result["compared"][i]
            w.writerow([t,n,*([result["bit_errors"][i],result["symbol_errors"][i],*result["threshold_errors"][i]] if n else [""]*5)])
        w.writerow(["phase_UI","amplitude_midpoint","count"])
        lo,hi=result["limits"]
        for t,counts in zip(result["phases"],result["density"]):
            for r,n in enumerate(counts):
                w.writerow([t,lo+(r+.5)*(hi-lo)/len(counts),n])
