"""Expand declared HDL bit ranges and group four-state sampled tracks."""
import re

from processing_tools import combine,extract,logic_width


def bit_tracks(signal,label=None,style='[#]'):
    width=logic_width(signal)
    name=signal.name if label is None else label
    match=re.fullmatch(r'(.*)\[(-?\d+):(-?\d+)\]',name)
    first,last=width-1,0
    if match and abs(int(match[2])-int(match[3]))+1==width:
        name=match[1]
        first,last=int(match[2]),int(match[3])
    for offset in range(width):
        bit=width-offset-1
        index=first+offset*(1 if last>first else -1)
        sig=extract(signal,bit,bit)
        sig.name=name+style.replace('#',str(index))
        yield sig


def expand_desktop(viewer,index):
    bus=viewer.data.signals[index]
    existing={s.name:i for i,s in enumerate(viewer.data.signals)}
    new=[]
    for part in bit_tracks(bus):
        if part.name in existing:viewer.selected.add(existing[part.name])
        else:new.append(part)
    viewer.add_signals(new)


def register(engine):
    def create(name,sources):
        ids=[engine.scanner.resolve(q) for q in engine.tk.splitlist(sources)]
        if len(ids)<2:raise ValueError('创建总线至少需要两条轨道')
        d=engine.file_of(ids[0]).data
        if any(engine.file_of(w).data is not d for w in ids):raise ValueError('总线分量须来自相同数据集')
        s=combine([engine.signal(x) for x in ids],(d.start,d.end))
        s.name=name
        return engine.publish_computed(s,d)
    engine.register('sx_create_bus',create)
    if engine.viewer:
        def expand(panel):
            charts=engine.charts
            p=charts.panels[panel]
            buses=[charts.lines[l] for l in p.lines if charts.lines[l].signal.kind=='bus']
            if not buses:raise ValueError('面板没有总线')
            for line in buses:
                f=engine.file_of(line.wave)
                for bit in bit_tracks(line.signal):
                    handle=engine.find(engine.waves[line.wave][0],bit.name)
                    if handle=='NULL':handle=engine.publish_computed(bit,f.data)
                    if not any(charts.lines[l].wave==handle for l in p.lines):charts.line(panel,handle)
        engine.register('sx_expand_bus',expand)
