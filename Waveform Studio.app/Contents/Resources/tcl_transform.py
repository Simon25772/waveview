"""ACE point-wise Tcl transformations and disposable scan/materialization buffers."""
import tkinter as tk

from waveview import Signal


def register(engine):
    def derivative(w):
        key=engine.scanner.resolve(w)
        return engine.full_expression('derivative('+key+')')

    def transport(w,proc,*opts):
        if opts and (len(opts)!=2 or opts[0]!='-name'):raise ValueError('使用 -name 指定新信号名')
        key=engine.scanner.resolve(w)
        s=engine.signal(key)
        if s.kind!='analog':raise ValueError('自定义逐点变换需要实数模拟信号')
        if not engine.tk.call('info','commands',proc):raise ValueError('找不到 Tcl 过程 '+proc)
        f=engine.file_of(key)
        group=engine.sources.group(engine.waves[key][0])
        idx=group.index(engine.waves[key][0])
        values=[]
        for i,(x,y) in enumerate(zip(s.time,s.values)):
            try:values.append(float(engine.tk.call(proc,x*engine.scale(key),y,i,idx)))
            except (tk.TclError,ValueError) as exc:raise ValueError(f'第 {i} 个样本的变换出错：{exc}') from exc
        sig=Signal('USER.'+(opts[1] if opts else s.name+'_transport'),s.time,values)
        sig.axis_unit=f.data.unit
        return engine.publish_computed(sig,f.data)

    def release(target):
        scans=engine.scanner.scans
        ids=engine.tk.splitlist(target)
        for item in ids:
            if item in scans:
                scans[item].indices=()
                scans[item].position=0
                continue
            selected=[item] if item in engine.waves else engine.match(item)
            for key in selected:
                sig=engine.signal(key)
                saved=getattr(sig,'mapped_values',None)
                if saved is not None:
                    sig.values=saved
                    del sig.mapped_values
                for scan in scans.values():
                    if scan.wave==key:
                        scan.indices=()
                        scan.position=0
            engine.charts.cache.clear()

    engine.register('sx_release',release)
    engine.register('sx_wf_derivative',derivative)
    engine.register('sx_transport_wave',transport)
