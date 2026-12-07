"""Equation Builder operations spanning the traces of a parametric sweep."""
import ast
import math
import statistics
from copy import copy

from analysis_tools import TIME_SCALE
from formula_math import Wave,combine,compute
from text_wave_import import engineering_number

SWEEP_FUNCTIONS={'sweepavg','sweepmin','sweepmax','trace','swapsweep','parametric'}


def bind_groups(plots):
    groups={}
    for title,data in plots:
        if data.sweep_parameters:
            key=(title.partition(' · ')[0],data.unit,tuple(data.sweep_parameters))
            groups.setdefault(key,[]).append(data)
    for group in groups.values():
        for data in group:data.sweep_family=group
    return plots


def plain(node):
    if isinstance(node,ast.Constant) and isinstance(node.value,str):return node.value
    if isinstance(node,ast.Name):return node.id
    raise ValueError('扫描参数名称或条件应为字符串')


def measure_group(op,node,signals,unit,end,dataset,library,variables,stack):
    if node.keywords or not node.args:raise ValueError(f'{op} 需要扫描数据')
    used={a.id for a in ast.walk(node.args[0]) if isinstance(a,ast.Name) and a.id in signals}
    groups={id(family):family for key in used if (family:=getattr(signals[key],'sweep_family',None))}
    if len(groups)>1:raise ValueError('一次只可沿一个扫描组求值')
    group=next(iter(groups.values()),getattr(dataset,'sweep_family',None))
    if not group or not used:raise ValueError('未找到与输入信号关联的参数扫描')
    def ev(d):
        mapping=dict(signals)
        for key in used:
            s=signals[key]
            if getattr(s,'sweep_family',group) is not group:continue
            matches=[part for part in d.signals if part.name==s.name]
            if len(matches)!=1:raise ValueError('某个扫描条件缺少唯一的输入信号 '+s.name)
            value=copy(matches[0])
            value.axis_unit=d.unit
            mapping[key]=value
        return compute(node.args[0],mapping,d.unit,d.end,d,library,variables,stack)
    if op=='trace' and len(node.args)==2:
        conditions={}
        for pair in plain(node.args[1]).replace(',',' ').split():
            k,sep,v=pair.partition('=')
            if not sep or not k:raise ValueError('扫描条件使用 参数=值')
            conditions[k.casefold()]=engineering_number(v)
        choice=[]
        for d in group:
            params={k.casefold():v for k,v in d.sweep_parameters.items()}
            if all(k in params and math.isclose(params[k],v,rel_tol=1e-7) for k,v in conditions.items()):choice.append(d)
        if len(choice)!=1:raise ValueError(f'扫描条件匹配到 {len(choice)} 条轨迹')
        return ev(choice[0])
    if op in ('sweepavg','sweepmin','sweepmax') and len(node.args)==1:
        curves=[ev(d) for d in group]
        if not all(isinstance(v,Wave) for v in curves):raise ValueError('需要输入扫描波形')
        funcs={'sweepavg':statistics.fmean,'sweepmin':min,'sweepmax':max}
        return combine(lambda *values:funcs[op](values),*curves)
    if ((op=='parametric' and len(node.args)==2) or (op=='swapsweep' and len(node.args)==3)):
        name=plain(node.args[1])
        x=compute(node.args[2],signals,unit,end,dataset,library,variables,stack) if op=='swapsweep' else None
        rows=[]
        for d in group:
            params={k.casefold():v for k,v in d.sweep_parameters.items()}
            if name.casefold() not in params:raise ValueError('未知扫描参数 '+name)
            value=ev(d)
            if op=='swapsweep':
                if not isinstance(value,Wave):raise ValueError('swapsweep 需要扫描波形')
                value=value.at(x/TIME_SCALE.get(d.unit,1.))
            elif isinstance(value,Wave):raise ValueError('parametric 需要每次扫描返回一个标量')
            rows.append((params[name.casefold()],value))
        rows.sort(key=lambda row:row[0])
        if len(set(p for p,_ in rows))<len(rows):raise ValueError('参数多重组合，请先限定其他扫描条件')
        return Wave([p for p,_ in rows],[v for _,v in rows],axis_unit=name)
    raise ValueError(f'{op} 扫描参数无效')
