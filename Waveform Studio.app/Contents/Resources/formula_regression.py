"""DC transfer metrics, ordered parameter regressions and tabular equation inputs."""
import csv
import math
from pathlib import Path

from formula_math import Wave,combine
from statistical_tools import NORMALIZE,regress

REGRESSION_FUNCTIONS={'dcgain','dcgamos','dcswing','bestfit','signalcompare','pareto_r','pareto_r2','pareto_s','text2wave'}


def transfer(op,w,threshold,percent=0):
    if not isinstance(w,Wave) or len(w.time)<3:
        raise ValueError('输入至少需要三个直流扫描点')
    x=w.time
    y=[abs(v) if isinstance(v,complex) else v for v in w.values]
    if any(b<=a for a,b in zip(x,x[1:])) or not all(map(math.isfinite,y)):
        raise ValueError('直流增益要求横轴严格递增且采样有效')
    slope=[(v-u)/(b-a) for a,b,u,v in zip(x,x[1:],y,y[1:])]
    if op=='dcgamos':
        span=max(y)-min(y)
        if percent:threshold*=span/100.
        if not 0<=threshold<=span:raise ValueError('要求的输出摆幅超出范围')
        if threshold==span:return 0.
        level=(max(y)+min(y))/2
        def gain_at(target):
            for i,(a,b) in enumerate(zip(y,y[1:])):
                tol=2*math.ulp(target)
                if min(a,b)-tol<=target<=max(a,b)+tol and a!=b:return abs(slope[i])
            raise ValueError('找不到摆幅端点')
        return min(gain_at(level-threshold/2),gain_at(level+threshold/2))
    if percent:raise ValueError('该增益函数仅接受两个参数')
    if threshold<=0:raise ValueError('最小增益须为正')
    # The native DC plot assigns a segment slope to its right-hand sample.
    gain=Wave(x,[slope[0],*slope])
    cuts=[]
    for a,b,lo,hi in zip(x,x[1:],gain.values,gain.values[1:]):
        if (lo<threshold<=hi) or (hi<threshold<=lo):
            at=a+(threshold-lo)*(b-a)/(hi-lo)
            if not cuts or at!=cuts[-1]:cuts.append(at)
    if len(cuts)!=2:raise ValueError('最小增益应与一段有效增益区间产生两个交点')
    a,b=cuts
    delta=abs(Wave(x,y).at(b)-Wave(x,y).at(a))
    return delta if op=='dcswing' else delta/(b-a)


def pareto(op,w,filename,norm='Param/Meas',sort=None,s_filter=0,r2_filter=0,r_filter=0,
           histbar=1,scatter=0,textwin=0,textfile=''):
    from file_input import load_plots
    if not isinstance(w,Wave):raise ValueError('请选择响应波形')
    if scatter or textwin:raise ValueError('请在扫描与蒙特卡洛统计窗口查看散点及统计表')
    if sort is not None and str(sort).lower()!=op.split('_')[1]:
        raise ValueError('排序列须与所选 Pareto 函数一致')
    normalization={'un-normalized':0,'unnormalized':0,'param/meas':1,'abs(param/meas)':2,'param':3,'1/meas':4}
    if str(norm).lower() not in normalization:raise ValueError('未知的灵敏度归一化方式')
    import re
    path=Path(re.sub(r'^D\d+:','',str(filename),flags=re.I)).expanduser()
    datasets=load_plots(path)
    if len(datasets)!=1:raise ValueError('请选择单个参数表')
    results=[]
    for idx,s in enumerate(datasets[0][1].signals,1):
        if s.kind!='analog' or len(s.values)!=len(w.values):continue
        _,_,r,_,r2,sens=regress(s.values,w.values,NORMALIZE[normalization[str(norm).lower()]])
        if None in (r,r2,sens) or abs(sens)<s_filter or r2<r2_filter or abs(r)<r_filter:continue
        results.append((idx,s.name,r,r2,sens))
    if not results:raise ValueError('参数表没有可回归的等长有效列')
    col={'pareto_s':4,'pareto_r':2,'pareto_r2':3}[op]
    results.sort(key=lambda row:abs(row[col]),reverse=True)
    if textfile:
        from workspace_io import write_text_atomically
        with write_text_atomically(Path(textfile)) as stream:
            writer=csv.writer(stream)
            writer.writerow(('parameter_id','parameter','R','adjusted R2','sensitivity'))
            writer.writerows(results)
    # Keep a monotone plotting axis. Native lists expose the original parameter index.
    wave=Wave(list(range(1,len(results)+1)),[r[col] for r in results],axis_unit='rank')
    wave.point_ids=[r[0] for r in results]
    wave.parameter_names=[r[1] for r in results]
    return wave


def text_columns(path,x_column=1,y_column=2,x_skip=0,y_skip=0,x_label='',y_label='',x_unit='',y_unit=''):
    from text_wave_import import engineering_number
    nums=(x_column,y_column,x_skip,y_skip)
    if any(v!=int(v) for v in nums) or min(nums[:2])<1 or min(nums[2:])<0:
        raise ValueError('列号从 1 开始，跳过行数须为非负整数')
    xcol,ycol,xskip,yskip=map(int,nums)
    xs,ys=[],[]
    with Path(path).expanduser().open(encoding='utf-8-sig') as stream:
        for i,line in enumerate(stream):
            cols=next(csv.reader([line])) if ',' in line else line.split()
            if not cols or line.lstrip().startswith(('#','*',';')):continue
            for column,skip,values in ((xcol,xskip,xs),(ycol,yskip,ys)):
                if i<skip:continue
                try:values.append(engineering_number(cols[column-1].strip()))
                except (IndexError,ValueError) as exc:raise ValueError(f'第 {i+1} 行第 {column} 列无有效数值') from exc
    n=min(len(xs),len(ys))
    if not n or any(b<a for a,b in zip(xs[:n],xs[1:n])):raise ValueError('文本波形需要有序采样')
    w=Wave(xs[:n],ys[:n],axis_unit=str(x_unit or x_label or 'index'))
    w.y_label=y_label
    w.y_unit=y_unit
    return w


def regression_call(op,args,kwargs):
    if op=='bestfit':return bestfit(*args,**kwargs)
    if op in ('dcgain','dcswing','dcgamos'):return transfer(op,*args,**kwargs)
    if op=='signalcompare':
        if not 2<=len(args)<=4 or kwargs.keys()-{'absolute_tolerance','relative_tolerance'}:
            raise ValueError('signalcompare 需要两个波形及可选的绝对和相对容差')
        a,b,*tolerances=args
        if not all(isinstance(s,Wave) for s in (a,b)) or any(t<0 for t in [*tolerances,*kwargs.values()]):
            raise ValueError('需要两个波形和非负容差')
        return combine(lambda y,z:y-z,a,b)
    if op in ('pareto_r','pareto_r2','pareto_s'):return pareto(op,*args,**kwargs)
    return text_columns(*args,**kwargs)


def bestfit(w,kind='Polynomial fitting',power=1):
    """Least-squares fit on a scaled x grid, using orthogonalized polynomial columns."""
    if not isinstance(w,Wave):raise ValueError('拟合需要实数波形')
    x=list(w.time)
    y=list(w.values)
    if len(x)<2 or any(isinstance(v,complex) or not math.isfinite(v) for v in [*x,*y]):
        raise ValueError('拟合需要至少两个有限实数采样')
    mode=str(kind).lower()
    degree=int(power)
    if not 1<=degree<=10 or float(power)!=degree or len(x)<=degree:raise ValueError('多项式阶数须在 1 到 10 之间且小于样本数')
    if mode.startswith('exp'):
        if min(y)<=0:raise ValueError('指数拟合需要正幅值')
        y=[math.log(v) for v in y]
    elif mode.startswith('log'):
        if min(x)<=0:raise ValueError('对数拟合需要正横坐标')
        x=[math.log(v) for v in x]
    elif mode not in ('polynomial fitting','polynominal fitting','polynomial'):
        raise ValueError('支持多项式、指数或对数拟合')
    half=(max(x)-min(x))/2
    if not half:raise ValueError('拟合的横轴范围为零')
    mid=min(x)+half
    normalized=[(v-mid)/half for v in x]
    basis=[]
    fit=[0.]*len(x)
    column=[1.]*len(x)
    for order in range(degree+1):
        q=column[:]
        for v in basis:
            coeff=math.fsum(a*b for a,b in zip(q,v))
            q=[a-coeff*b for a,b in zip(q,v)]
        norm=math.sqrt(math.fsum(t*t for t in q))
        if norm<1e-12:raise ValueError('拟合矩阵秩不足')
        q=[a/norm for a in q]
        basis.append(q)
        coeff=math.fsum(a*b for a,b in zip(q,y))
        fit=[a+coeff*b for a,b in zip(fit,q)]
        column=[a*b for a,b in zip(column,normalized)]
    if mode.startswith('exp'):fit=[math.exp(v) for v in fit]
    return w.trace(w.time,fit)
