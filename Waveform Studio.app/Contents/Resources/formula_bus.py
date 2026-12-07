"""Assemble an equation bus in argument order, preserving four-state words."""
import ast

from formula_math import Wave,convert
from processing_tools import combine


def create_bus(node,evaluate,signals,dataset,unit,end):
    if node.keywords or not 3<=len(node.args)<=32:
        raise ValueError("create_bus 需要一个名称及 2 至 31 个数字输入")
    first=node.args[0]
    if isinstance(first,ast.Name):
        label=signals[first.id].name if first.id in signals else first.id
    elif isinstance(first,ast.Constant) and isinstance(first.value,str):
        label=first.value.strip()
    else:
        raise ValueError("总线名应为标识符或字符串")
    if not label:
        raise ValueError("总线名不能为空")
    inputs=[]
    for argument in node.args[1:]:
        if isinstance(argument,ast.Constant) and isinstance(argument.value,str):
            name=argument.value
            exact=[s for s in dataset.signals if name in (s.name,getattr(s,"native_name",s.name))]
            matches=exact or [s for s in dataset.signals if name==s.name.split(".")[-1]]
            if len(matches)!=1:
                raise ValueError(f"数字输入 {name} 有 {len(matches)} 个匹配项")
            wave=convert(matches[0],end,unit)
        else:
            wave=evaluate(argument)
        if not isinstance(wave,Wave) or wave.logic is None or wave.axis_unit!=unit:
            raise ValueError("总线分量须为同一横轴上的数字信号")
        inputs.append(wave.logic)
    bus=combine(inputs,(min(s.time[0] for s in inputs),max(s.time[-1] for s in inputs)))
    bus.name=label
    bus.formula_label=label
    return convert(bus,end,unit)
