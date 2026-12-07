"""User-defined formula functions shared by the Equation Builder and its Tcl workbench."""
import ast
from pathlib import Path
import re
import tkinter as tk
from tkinter import filedialog,ttk

from formula_math import Wave,compute,convert
from workspace_io import write_text_atomically

IDENT=r'[A-Za-z_]\w*'
DEFINITION=re.compile(rf'({IDENT})\s*(?:\(([^()]*)\))?\s*=\s*(.+)')


class Library:
    def __init__(self):
        self.definitions={}
        self.constants=set()
        self.callbacks={}

    def contains(self,name):
        return name in self.definitions or name in self.callbacks

    def load_text(self,text):
        parsed={}
        for lineno,line in enumerate(text.splitlines(),1):
            line=line.strip()
            if not line or line.startswith('#'):continue
            match=DEFINITION.fullmatch(line)
            if not match:raise ValueError(f'第 {lineno} 行需要 名称(参数) = 表达式')
            name,params,body=match.groups()
            args=[s.strip() for s in params.split(',')] if params and params.strip() else []
            if len(set(args))!=len(args) or any(not re.fullmatch(IDENT,a) for a in args):
                raise ValueError(f'第 {lineno} 行的形参无效或重复')
            from equation_builder import normalize_math
            try:tree=ast.parse(normalize_math(body),mode='eval').body
            except SyntaxError as exc:raise ValueError(f'第 {lineno} 行宏语法错误') from exc
            if len(body)>4096 or len(args)>64:raise ValueError('宏定义过长')
            parsed[name]=(args,tree,line,params is None)
        self.definitions.update(parsed)
        self.constants={name for name,d in self.definitions.items() if d[3]}
        for name in parsed:self.callbacks.pop(name,None)

    def text(self):
        return '\n'.join(d[2] for d in self.definitions.values())

    def expand(self,name,values,signals,unit,end,dataset,stack):
        if name in stack or len(stack)>=24:raise ValueError('宏定义循环调用或嵌套过深')
        if name in self.callbacks:
            return self.callbacks[name](values,unit)
        params,tree,_,_=self.definitions[name]
        if len(values)!=len(params):raise ValueError(f'{name} 需要 {len(params)} 个参数')
        return compute(tree,signals,unit,end,dataset,self,dict(zip(params,values)),(*stack,name))

    def register(self,engine,name,*options):
        if not re.fullmatch(IDENT,name) or len(options)%2:raise ValueError('名称或选项无效')
        flags=dict(zip(options[::2],options[1::2]))
        if flags.keys()-{'-returntype','-arguments','-proc','-description'} or flags.get('-returntype') not in ('signal','scalar'):
            raise ValueError('需要 -returntype scalar 或 signal')
        proc=flags.get('-proc',name)
        if not engine.tk.call('info','commands',proc):raise ValueError(f'找不到 Tcl 过程 {proc}')
        params=[]
        for param in engine.tk.splitlist(flags.get('-arguments','')):
            fields=engine.tk.splitlist(param)
            if not 2<=len(fields)<=4:raise ValueError('参数声明至少包含名称和类型')
            attrs=set(fields[1].split('|'))
            if attrs-{'signal','analog','logic','scalar','complex','real','int','optional','string'}:
                raise ValueError(f'尚不支持参数类型 {fields[1]}')
            params.append(attrs)
        def invoke(values,unit):
            from waveview import Signal,Dataset
            if len(values)>len(params) or any('optional' not in a for a in params[len(values):]):
                raise ValueError(f'{name} 实参数量不匹配')
            handles=[]
            objects=[]
            try:
                for i,(value,attributes) in enumerate(zip(values,params)):
                    if isinstance(value,Wave):
                        if 'signal' not in attributes:raise ValueError('此参数需要标量')
                        logic=value.logic
                        kind='complex' if any(isinstance(v,complex) for v in value.values) else 'analog'
                        if 'logic' in attributes and not logic or 'analog' in attributes and logic:
                            raise ValueError('信号类型与形参不匹配')
                        if 'complex' in attributes and kind!='complex' or 'real' in attributes and kind=='complex':
                            raise ValueError('实数/复数类型与形参不匹配')
                        sig=logic or Signal(f'{name}_{i}',value.time,value.values,kind)
                        same=next((w for w in engine.waves if engine.signal(w).time is sig.time
                                   and engine.signal(w).values is sig.values),None)
                        if same:objects.append(same)
                        else:
                            if not sig.time:raise ValueError('临时波形为空')
                            d=Dataset([sig],sig.time[0],sig.time[-1],value.axis_unit or unit)
                            f=engine.add(Path('MACRO'),name,d)
                            handles.append(f)
                            objects.append(engine.files[f].waves[0])
                    else:
                        if 'signal' in attributes and 'scalar' not in attributes:raise ValueError('此参数需要波形')
                        if 'string' in attributes and not isinstance(value,str):raise ValueError('此参数需要字符串')
                        if 'int' in attributes:
                            if int(value)!=value:raise ValueError('此参数需要整数')
                            value=int(value)
                        objects.append(value)
                result=engine.tk.call(proc,*objects)
                if flags['-returntype']=='signal':
                    w=str(result)
                    if w not in engine.waves:raise ValueError('用户过程没有返回波形句柄')
                    d=engine.file_of(w).data
                    return convert(engine.signal(w),d.end,d.unit)
                return float(result)
            except tk.TclError as exc:raise ValueError(str(exc)) from exc
            finally:
                for handle in handles:
                    if handle in engine.files:engine.close(handle)
        self.definitions.pop(name,None)
        self.constants.discard(name)
        self.callbacks[name]=invoke

    def dialog(self,parent):
        win=tk.Toplevel(parent)
        win.title('定义方程宏')
        var=tk.StringVar(win)
        ttk.Label(win,text='每行输入一个定义，如 Gain(x, k) = k*x 或 Bias = 0.25。').pack(anchor='w',padx=8,pady=4)
        editor=tk.Text(win,width=66,height=12,undo=True)
        editor.pack(fill='both',expand=True,padx=8)
        editor.insert('1.0',self.text())
        def apply():
            try:
                replacement=Library()
                replacement.load_text(editor.get('1.0','end-1c'))
                self.definitions=replacement.definitions
                self.constants=replacement.constants
                for name in self.definitions:self.callbacks.pop(name,None)
                var.set(f'已应用 {len(self.definitions)} 个宏')
            except ValueError as exc:var.set(str(exc))
        def file(write):
            p=(filedialog.asksaveasfilename if write else filedialog.askopenfilename)(parent=win)
            if not p:return
            try:
                if write:
                    with write_text_atomically(p) as fp:fp.write(editor.get('1.0','end-1c')+'\n')
                else:
                    text=Path(p).read_text(encoding='utf-8-sig')
                    Library().load_text(text)
                    editor.delete('1.0','end')
                    editor.insert('1.0',text)
                    apply()
            except (ValueError,OSError) as exc:var.set(str(exc))
        bar=ttk.Frame(win)
        bar.pack(fill='x',padx=8,pady=4)
        for label,cmd in [('应用',apply),('打开…',lambda:file(False)),('保存…',lambda:file(True))]:
            ttk.Button(bar,text=label,command=cmd).pack(side='left')
        ttk.Label(win,textvariable=var).pack(anchor='w',padx=8)
        return win


def shared_library(viewer):
    if viewer is None:return Library()
    if not hasattr(viewer,'equation_library'):viewer.equation_library=Library()
    return viewer.equation_library


def register(engine):
    lib=engine.equation_library=shared_library(engine.viewer)
    engine.register('sx_create_function',lambda name,*opts:lib.register(engine,name,*opts))
    engine.register('sx_load_macro',lambda path:lib.load_text(Path(path).read_text(encoding='utf-8-sig')))
