"""Clock and conditional comparison grids, masked timing violations and analog logic conversion."""
import math
import re
from analysis_tools import TIME_SCALE
from timing_tools import edge_runs


def lookup(data,name):
    return next((s for s in data.signals if name in (s.name,getattr(s,'native_name',None))),None)


def thresholds(values):
    from wave_checks import scalar
    if isinstance(values,str):values=values.split()
    if len(values) not in (1,2):raise ValueError('A/D 阈值需要一个电平或上下界')
    lo,hi=scalar(values[0]),scalar(values[-1])
    if lo>hi:raise ValueError('A/D 阈值的低界高于高界')
    return lo,hi


def logic_at(signal,stamp,factor,limits):
    from wave_checks import analog_at,logic_at as digital_at
    if signal.kind!='analog':return digital_at(signal,stamp/factor)
    v=analog_at(signal,stamp/factor)
    if not math.isfinite(v):return None
    low,high=limits
    if v>=high:return '1'
    if v<=low:return '0'
    return 'x'


def prepare(master,target,opts):
    from wave_checks import analog_at,logic_at as digital_at,scalar
    out=dict(opts)
    if 'ref_clock' in opts:
        name,edge=opts['ref_clock']
        source=master
        clk=lookup(source,name)
        if clk is None:
            source=target
            clk=lookup(source,name)
        if clk is None or clk.kind=='bus':raise ValueError('未找到可用的参考时钟 '+name)
        if edge not in ('rise','fall','cross'):raise ValueError('时钟边沿须为 rise、fall 或 cross')
        level=scalar(opts['ref_threshold']) if 'ref_threshold' in opts else sum(thresholds(opts.get('a2d_threshold',['1.5'])))/2
        scale=TIME_SCALE.get(source.unit,1.)
        ticks=[]
        for up in (True,False):
            if edge=='cross' or (up and edge=='rise') or (not up and edge=='fall'):
                runs,_=edge_runs(clk,(source.start,source.end),up,level if clk.kind=='analog' else .5)
                ticks.extend(x*scale for run in runs for x in run.edges)
        out['sample_points']=sorted(set(ticks))
        for k in ('start','stop','step'):out.pop(k,None)
    elif 'x_values' in opts:
        out['sample_points']=sorted(set(scalar(v) for v in opts['x_values']))
    if 'when' in opts:
        match=re.fullmatch(r'\s*(\S+?)\s*(==|!=)\s*(\S+)\s*',opts['when'])
        if not match:raise ValueError('when 需要 信号 == 值 或 信号 != 值')
        name,op,value=match.groups()
        sources=[target] if opts.get('when_target') else [master,target]
        for data in sources:
            sig=lookup(data,name)
            if sig is not None:break
        else:raise ValueError('找不到 when 条件信号 '+name)
        factor=TIME_SCALE.get(data.unit,1.)
        def eligible(t):
            if sig.kind=='analog':
                v=analog_at(sig,t/factor)
                valid=math.isfinite(v) and math.isclose(v,scalar(value),rel_tol=1e-12,abs_tol=1e-15)
            else:
                v=digital_at(sig,t/factor)
                valid=v==value.lower()
            return valid if op=='==' else not valid
        out['when_matches']=eligible
    return out
