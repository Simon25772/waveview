"""Extract independent sources and measurements from instantiated SPICE hierarchy."""
from bisect import bisect_right
from pathlib import Path
import math
import re

from flat_spice import _source_tail,environments
from text_wave_import import engineering_number
from workspace_io import write_text_atomically


def safe_output(graph,name):
    dest=Path(name).expanduser()
    if any(dest.resolve()==Path(src) for files in graph.source_files.values() for src in files):
        raise ValueError('输出路径指向当前网表或包含文件')
    return dest


def sources(graph):
    envs=environments(graph)
    for path,scope in graph.scopes.items():
        for d in scope.cell.devices:
            if d.master not in ('V','I'):continue
            name='.'.join((*path,d.name))
            nodes=['.'.join(scope.nets[n.casefold()][1]) for n in d.nodes[:2]]
            raw=d.statement.split(None,3)
            if len(raw)!=4:raise ValueError(f'源 {name} 未指定数值')
            tail=_source_tail(raw[-1],envs[path])
            yield name,d.master,nodes,tail


def stimuli(graph,out,span=2e-7,only_pwl=False):
    span=engineering_number(str(span))
    if span<=0 or not math.isfinite(span):raise ValueError('仿真时长应为正')
    with write_text_atomically(safe_output(graph,out)) as stream:
        if not only_pwl:stream.write(f'#format stimulus {span:.16g}\n')
        for name,kind,nodes,tail in sources(graph):
            shape=re.search(r'\b(PWL|PULSE|SIN|EXP|SFFM)\(([^()]*)\)',tail,re.I)
            dc=re.search(r'(?:^|\s)DC\s+([^\s]+)',tail,re.I)
            if not dc and not shape:
                dc=re.match(r'([-+.\d]\S*)',tail)
            if only_pwl:
                if not shape or shape[1].upper()!='PWL':continue
                stream.write(f'{name} {" ".join(nodes)} PWL({shape[2]})\n')
            else:
                form=shape[1].upper() if shape else 'PWL'
                body=shape[2] if shape else '0 '+(dc[1] if dc else '0')
                stream.write(f'{name} {kind} {form} DC={dc[1] if dc else "NA"} {body}\n')


def extract_measures(graph,out):
    scopes=environments(graph)
    references={}
    with write_text_atomically(safe_output(graph,out)) as stream:
        for cell,source,card in graph.measure_cards:
            for path,scope in graph.scopes.items():
                if scope.cell.name!=cell:continue
                def operand(m):
                    kind=m[1].upper()
                    names=[n.strip() for n in m[2].split(',')]
                    def resolve(n):
                        if kind=='V' and n.casefold() in scope.nets:
                            return '.'.join(scope.nets[n.casefold()][1])
                        return '.'.join((*path,n))
                    value=f'{kind}('+','.join(resolve(n) for n in names)+')'
                    references[value]=None
                    return value
                fields=card.split(None,3)
                mode=len(fields)>1 and fields[1].lower() in ('ac','dc','tran','noise')
                pos=2 if mode else 1
                tokens=card.split(None,pos+1)
                if len(tokens)<=pos+1:raise ValueError(f'{source} 的测量语句不完整')
                if path:tokens[pos]='.'.join((*path,tokens[pos]))
                expression=re.sub(r'\b([vi])\(\s*([^()]+?)\s*\)',operand,tokens[-1],flags=re.I)
                env=scopes[path]
                def quoted(m):
                    return m[1]+re.sub(r'(?<![\w.])([A-Za-z_]\w*)(?![\w.(])',
                               lambda word:format(env[word[1].lower()],'.16g') if word[1].lower() in env else word[1],m[2])+m[1]
                tokens[-1]=re.sub(r"""(['"])(.*?)\1""",quoted,expression)
                stream.write(' '.join(tokens)+'\n')
        for value in references:stream.write('*.PROBE '+value+'\n')


def pulse(vals,end):
    if len(vals)!=7:raise ValueError('PULSE 需要七个已指定的数值')
    low,high,delay,rise,fall,hold,period=vals
    if min(delay,rise,fall,hold)<0 or period<=0 or rise+fall+hold>period*(1+1e-12):
        raise ValueError('脉冲的时长或周期无效')
    n=max(0,math.ceil((end-delay)/period))
    if n>400000:raise ValueError('脉冲超过 40 万周期，请减小时间范围')
    points=[(0.,low)]
    for i in range(n):
        t=delay+i*period
        for dt,y in ((0,low),(rise,high),(rise+hold,high),(rise+hold+fall,low)):
            points.append((t+dt,y))
    return points


def read_stimulus(lines):
    from waveview import Dataset,Signal
    words=lines[0][1].split()
    if len(words)!=3:raise ValueError('stimulus 头需要仿真时长')
    end=engineering_number(words[-1])
    if not math.isfinite(end) or end<=0:raise ValueError('stimulus 时长须为正')
    cards=[]
    for n,line in lines[1:]:
        if line.startswith(('*','#')):continue
        if line.startswith('+') and cards:cards[-1]+=' '+line[1:]
        else:cards.append(line)
    traces=[]
    for line in cards:
        match=re.fullmatch(r'(\S+)\s+([vi])\s+(\w+)\s+DC\s*=\s*(\S+)\s*(.*)',line,re.I)
        if not match:raise ValueError('stimulus 源声明无效')
        name,kind,shape,dc,body=match.groups()
        entries=[engineering_number(t) for t in re.split(r'[\s,]+',body.strip()) if t]
        if not all(map(math.isfinite,entries)):raise ValueError('源包含非有限数值')
        shape=shape.upper()
        if shape=='PWL':
            if len(entries)<2 or len(entries)%2:raise ValueError('PWL 数据应成对')
            knots=list(zip(entries[::2],entries[1::2]))
            if any(a[0]>b[0] for a,b in zip(knots,knots[1:])):raise ValueError('PWL 时间倒序')
        elif shape=='PULSE':knots=pulse(entries,end)
        elif shape=='SIN' and 3<=len(entries)<=6:
            v,a,f,td,damp,phi=(entries+[0]*6)[:6]
            if f<=0 or td<0 or damp<0:raise ValueError('SIN 的频率、延迟或阻尼无效')
            n=max(256,math.ceil(end*f*64))
            if n>1_000_000:raise ValueError('正弦源超过 100 万点，请减小时长')
            def sine(t):
                u=max(t-td,0.)
                return v+a*math.exp(-u*damp)*math.sin(2*math.pi*f*u+math.radians(phi))
            knots=[(end*i/n,sine(end*i/n)) for i in range(n+1)]
        else:raise ValueError('暂未提供该激励形状的采样：'+shape)
        if knots[0][0]>0:knots.insert(0,(0.,knots[0][1] if dc.upper()=='NA' else engineering_number(dc)))
        n=bisect_right(knots,end,key=lambda pair:pair[0])
        if not n:raise ValueError('源在指定时段无有效采样')
        kept=knots[:n]
        if kept[-1][0]<end:
            x,y=kept[-1]
            if n<len(knots):
                u,z=knots[n]
                y+=(z-y)*(end-x)/(u-x)
            kept.append((end,y))
        s=Signal(name,[t for t,_ in kept],[y for _,y in kept])
        s.y_unit='V' if kind.upper()=='V' else 'A'
        traces.append(s)
    if not traces:raise ValueError('文件中没有电压或电流源')
    return [('Stimulus',Dataset(traces,0,end,'s'))]


def add_menu(menu,explorer):
    from tkinter import filedialog,messagebox,simpledialog
    def export(mode):
        ext='.sp' if mode=='meas' else '.pwl'
        filename=filedialog.asksaveasfilename(parent=explorer.win,defaultextension=ext)
        if not filename:return
        try:
            if mode=='meas':extract_measures(explorer.graph,filename)
            elif mode=='pwl':stimuli(explorer.graph,filename,only_pwl=True)
            else:
                span=simpledialog.askstring('转换激励','仿真时长',initialvalue='200n',parent=explorer.win)
                if span is None:return
                stimuli(explorer.graph,filename,span)
                explorer.viewer.open_path(filename)
            explorer.message.set('已导出 '+str(filename))
        except (ValueError,OSError) as exc:messagebox.showerror('网表导出',str(exc),parent=explorer.win)
    menu.add_command(label='提取测量语句…',command=lambda:export('meas'))
    menu.add_command(label='提取 PWL 源…',command=lambda:export('pwl'))
    menu.add_command(label='转换并绘制激励…',command=lambda:export('all'))
