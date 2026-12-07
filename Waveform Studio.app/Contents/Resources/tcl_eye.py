"""Periodic and clock-triggered sampled eyes, threshold openings and cursor margins."""
from bisect import bisect_right
import math
import statistics

from analysis_tools import TIME_SCALE
from eye_mask import _path
from timing_tools import edge_runs
from tcl_views import number


def options(words,allowed):
    result={}
    for spec in words:
        key,sep,value=spec.partition('=')
        if not sep or key not in allowed:raise ValueError('不支持的眼图选项 '+spec)
        result[key]=value
    return result


def cross_phase(path,level):
    crossings=[]
    for (t,a),(u,b) in zip(path,path[1:]):
        if (a<level<=b) or (b<=level<a):
            crossings.append((t+(u-t)*(level-a)/(b-a),1 if b>a else -1))
    return crossings


def sample_path(path,x):
    i=bisect_right(path,x,key=lambda p:p[0])-1
    if i<0 or i+1>=len(path):return path[max(0,i)][1]
    a,y=path[i]
    b,z=path[i+1]
    return z if a==b else y+(z-y)*(x-a)/(b-a)


def boundaries(samples):
    if len(samples)<2:raise ValueError('眼图没有足够的阈值交点')
    i=max(range(1,len(samples)),key=lambda j:samples[j]-samples[j-1])
    return samples[0],samples[i-1],samples[i],samples[-1]


class Eye:
    def __init__(self,engine,waves,opts):
        sources={w:(engine.signal(w),engine.file_of(w).data.unit,engine.file_of(w).data.end) for w in waves}
        clock=None
        if opts.get('trigger','').upper()=='EXT':
            clk=engine.scanner.resolve(opts['trigsig'])
            clock=(engine.signal(clk),engine.scale(clk))
        self.fold(sources,opts,clock)

    @classmethod
    def from_signal(cls,signal,unit,end,opts,clock=None):
        obj=cls.__new__(cls)
        obj.fold({'data':(signal,unit,end)},opts,clock)
        return obj

    def fold(self,sources,opts,clock):
        self.waves=list(sources)
        self.opts=opts
        self.results={}
        self.paths={}
        self.raw={}
        self.ui=number(opts['ui'])
        if opts.get('datarate','0').lower() in ('1','true'):self.ui=1/self.ui
        if self.ui<=0:raise ValueError('正 UI 宽度或数据速率必填')
        trigger=opts.get('trigger','UI').upper()
        self.interval={'UI':self.ui,'HALFUI':self.ui/2}.get(trigger)
        if self.interval is None and trigger!='EXT':self.interval=number(opts['trigger'])
        if self.interval is not None and self.interval<=0:raise ValueError('触发周期须为正')
        self.phase=number(opts.get('phase','0'))
        start=number(opts['start_t']) if 'start_t' in opts else -math.inf
        stop=number(opts['stop_t']) if 'stop_t' in opts else math.inf
        if stop<=start:raise ValueError('眼图区间无效')
        first=int(opts.get('start_i',0))
        count=int(opts.get('stop_i',250000))
        skip=int(opts.get('skipfreq',0))
        if first<0 or count<1 or count>250000 or skip<0:raise ValueError('触发序号或数量无效')
        external=[]
        if trigger=='EXT':
            if clock is None:raise ValueError('外部触发需要时钟')
            clock,scale=clock
            mode=opts.get('trig_edge','RISE').upper()
            if mode not in ('RISE','FALL','BOTH'):raise ValueError('未知触发边沿')
            level=opts.get('trig_level','AUTO')
            val=None if level.upper()=='AUTO' else number(level)
            for rising in ([True,False] if mode=='BOTH' else [mode=='RISE']):
                runs,_=edge_runs(clock,(clock.time[0],clock.time[-1]),rising,val)
                external.extend(x*scale+self.phase for run in runs for x in run.edges)
            external.sort()
        vertices=0
        for w,(sig,unit,source_end) in sources.items():
            if sig.kind not in ('analog','digital') or unit not in TIME_SCALE or len(sig.time)<2:
                raise ValueError('眼图需要已采样的模拟或单比特时域信号')
            factor=TIME_SCALE[unit]
            left=max(start,sig.time[0]*factor)
            right=min(stop,(source_end if sig.kind=='digital' else sig.time[-1])*factor)
            eps=max(math.ulp(left),math.ulp(right),math.ulp(self.ui))*8
            if trigger=='EXT':
                origins=[x for x in external if x>=left-eps and x+self.ui<=right+eps]
                origins=origins[first::skip+1][:count]
            else:
                begin=math.ceil((left-self.phase-eps)/self.interval)+first
                end=math.floor((right-self.ui-self.phase+eps)/self.interval)
                indices=range(begin,end+1,skip+1)
                if 'stop_i' not in opts and len(indices)>250000:raise ValueError('请缩小区间，最多 250000 个 UI')
                origins=[i*self.interval+self.phase for i in indices[:count]]
            paths=[]
            for origin in origins:
                path=[(x*self.ui,y) for x,y in _path(sig,origin/factor,(origin+self.ui)/factor)]
                if len(path)>=2 and all(math.isfinite(y) for _,y in path):
                    paths.append((origin,path))
                    vertices+=len(path)
                    if vertices>4000000:raise ValueError('眼图超过 400 万个采样，请缩小选区')
            if not paths:raise ValueError('选区内没有完整的有效眼图周期')
            self.paths[w]=paths
            self.raw[w]=(sig,factor,left,right)

    def preview(self,w,scale):
        paths=self.paths[w]
        stride=max(1,math.ceil(len(paths)/250))
        return self.ui,[[(x/scale,y) for x,y in path] for _,path in paths[::stride]]

    def cursor_bounds(self,x,y=0.):
        if not 0<=x<=self.ui:raise ValueError('游标超出眼图')
        values=[]
        cuts=[0.,self.ui]
        for group in self.paths.values():
            for _,path in group:
                values.append(sample_path(path,x))
                for (a,v),(b,z) in zip(path,path[1:]):
                    if v!=z and min(v,z)<=y<=max(v,z):
                        cuts.append(a+(b-a)*(y-v)/(z-v))
        upper=min((v for v in values if v>y),default=max(values))
        lower=max((v for v in values if v<=y),default=min(values))
        left=max(u for u in cuts if u<=x)
        right=min((u for u in cuts if u>x),default=self.ui)
        return (left,right,lower,upper)

    def all_crossings(self,level):
        return sorted(x for group in self.paths.values() for _,path in group for x,_ in cross_phase(path,level))

    def margins(self,x,level):
        values=[sample_path(p,x) for group in self.paths.values() for _,p in group]
        hi=[v for v in values if v>=level]
        lo=[v for v in values if v<level]
        if not hi or not lo:raise ValueError('当前相位未同时观察到高低电平')
        return dict(mh=min(hi)-level,ml=level-max(lo),oh=max(hi)-level,ol=level-min(lo))

    def measure(self,opts):
        mode=opts.get('type','opening')
        if mode not in ('opening','crossing','aperture'):raise ValueError('支持 opening、crossing、aperture')
        level=number(opts.get('vref','.5'))
        dc=number(opts.get('vdc','0'))
        ac=number(opts.get('vac','0'))
        if min(dc,ac)<0:raise ValueError('偏置须为非负值')
        crossings=self.all_crossings(level)
        x1,x2,x3,x4=boundaries(crossings)
        center=number(opts['xval']) if 'xval' in opts else .5*(x2+x3)
        if not 0<=center<=self.ui:raise ValueError('测量相位超出 UI')
        out=dict(phase=self.phase)
        if mode=='crossing':
            out.update(x1=x1,x2=x2,x3=x3,x4=x4,cross_xall=tuple(crossings))
        elif mode=='opening':
            m=self.margins(center,level)
            def width(y):
                a,b,c,d=boundaries(self.all_crossings(y))
                return c-b
            out.update(wh=width(level+dc),wl=width(level-dc),mh=m['mh']-dc,ml=m['ml']-dc,
                       oh=m['oh']-ac,ol=m['ol']-ac,skew1=x2-x1,skew2=x4-x3,
                       fuss=max(x2-x1,x4-x3),xval_center=center,
                       height_center=m['mh']+m['ml'],oheight_center=m['oh']+m['ol'])
        else:
            out.update(xmin=x1+self.phase,xmax=x2+self.phase,aper=x3-x2,skew=x2-x1,jitter_p2p=x2-x1)
            if self.interval:
                jit=[]
                for sig,factor,l,r in self.raw.values():
                    for rising in (True,False):
                        runs,_=edge_runs(sig,(l/factor,r/factor),rising,level)
                        for run in runs:
                            for t in run.edges:
                                # Unwrap around the first crossing cluster, including crossings at phase zero.
                                delta=t*factor-(self.phase+x1)
                                jit.append(delta-round(delta/self.interval)*self.interval)
                if len(jit)>=2:out['jitter_rms']=statistics.stdev(jit)
        self.results=out
        self.center,self.level=center,level
        return 1


class EyeCommands:
    CREATE_KEYS={'ui','trigger','phase','start_t','stop_t','start_i','stop_i','trigsig','trig_edge','trig_level','datarate','skipfreq'}
    def __init__(self,engine):
        self.e=engine
        self.objects={}
        self.panels={}
        self.cursors={}
        self.serial=0
        commands={'sx_create_eye':self.create,'sx_measure_eye':self.measure,'sx_query_eye':self.query}
        if engine.viewer:
            commands.update(sx_display_eye=self.display,sx_get_eye=self.get,sx_add_eye_hcursor=self.hcursor,
                            sx_get_eye_hcursor_vm=self.vm,sx_set_eye_hcursor_level=self.move,
                            sx_get_eye_cursor_height=lambda m:self.dimension(m,True),
                            sx_get_eye_cursor_width=lambda m:self.dimension(m,False),
                            sx_config_eye=self.configure)
        for key,action in commands.items():engine.register(key,action)

    def store(self,obj):
        if obj.waves==['data']:
            sig,factor,_,_=obj.raw['data']
            key=next((w for w in self.e.waves if self.e.signal(w).time is sig.time
                      and self.e.signal(w).values is sig.values and self.e.scale(w)==factor),None)
            if key is None:
                data=self.e.files[self.e.current].data
                key=self.e.publish_computed(sig,data)
            obj.waves=[key]
            obj.raw[key]=obj.raw.pop('data')
            obj.paths[key]=obj.paths.pop('data')
        self.serial+=1
        key=f'wvs_eye_{self.serial}'
        self.objects[key]=obj
        return key

    def create(self,signals,*args):
        items=self.e.tk.splitlist(signals)
        waves=[self.e.scanner.resolve(w) for w in items]
        if not waves:raise ValueError('请选择眼图输入信号')
        return self.store(Eye(self.e,waves,options(args,self.CREATE_KEYS)))

    def measure(self,key,*words):
        return self.objects[key].measure(options(words,{'type','vref','vdc','vac','xval'}))

    def query(self,key,name):
        eye=self.objects[key]
        if name=='phase':return eye.phase
        if name not in eye.results:raise ValueError(f'无可用测量结果 {name}')
        return eye.results[name]

    def display(self,key,p='NULL',*opts):
        eye=self.objects[key]
        charts=self.e.charts
        if p.upper()=='RESULT_ON':
            opts=(p,*opts)
            p='NULL'
        if set(opts)-{'RESULT_ON','-hide_meas_value'}:raise ValueError('不支持此眼图显示选项')
        if p=='NULL':
            if charts.active=='NULL':charts.new()
            p=charts.panel(charts.active,'eyediag')
        panel=charts.panels[p]
        for line in list(panel.lines):charts.delete_line(line)
        panel.kind='eyediag'
        panel.options={'eye_width':eye.ui,'eye_shift':eye.phase}
        if eye.interval is not None:panel.options['eye_period']=eye.interval
        for source,dest in (('start_t','start_time'),('stop_t','stop_time')):
            if source in eye.opts:panel.options[dest]=number(eye.opts[source])
        for w in eye.waves:
            line=charts.line(p,w)
            charts.lines[line].eye_model=eye
        if 'RESULT_ON' in opts and '-hide_meas_value' not in opts and eye.results:
            panel.title='   '.join(f'{k}={v:.5g}' for k,v in eye.results.items()
                                   if k in ('height_center','aper','wh','wl','x1','x3'))
        self.panels[p]=eye
        charts.show()
        charts.schedule()
        return p

    def get(self,p):
        charts=self.e.charts
        panel=charts.panels[p]
        if p in self.panels and panel.kind=='eyediag':return self.store(self.panels[p])
        if not panel.lines or panel.kind!='eyediag':return 'NULL'
        from chart_axes import special_series
        l=panel.lines[0]
        data=special_series('eyediag',charts.lines[l],panel.options,charts.cache,l)
        eye=Eye(self.e,[charts.lines[l].wave for l in panel.lines],dict(ui=str(data[0]),phase=str(panel.options.get('eye_shift',0.)),trigger=str(panel.options.get('eye_period',data[0]))))
        self.panels[p]=eye
        return self.store(eye)

    def hcursor(self,p,*words):
        if len(words)%2:raise ValueError('选项缺少值')
        opts=dict(zip(words[::2],words[1::2]))
        if opts.keys()-{'-type','-y'} or opts.get('-type','vm') not in ('vm','fuss'):raise ValueError('未知水平游标设置')
        eye=self.panels.get(p)
        if eye is None:eye=self.objects[self.get(p)]
        charts=self.e.charts
        level=number(opts.get('-y',getattr(eye,'level',.5)))
        charts.hcursor(p,eye.waves[0],level,'label')
        note=charts.panels[p].drawings[-1]
        self.serial+=1
        key=f'wvs_eye_marker_{self.serial}'
        self.cursors[key]=(p,eye,note)
        return key

    def dimension(self,key,height):
        mark=self.e.charts.cursors[key]
        eye=self.panels.get(mark.parent)
        if eye is None:eye=self.objects[self.get(mark.parent)]
        a,b,low,high=eye.cursor_bounds(mark.x)
        return high-low if height else b-a

    def configure(self,key,p,stat,*words):
        if stat not in ('NULL',''):raise ValueError('当前配置针对瞬态眼图')
        eye=self.objects[key]
        if self.panels.get(p) is not eye:raise ValueError('眼图与面板不对应')
        settings=dict(getattr(eye,'mask_settings',{}))
        flags={'-centermask':'center','-showmask':'shown','-maskontop':'on_top','-absmask':'absolute',
               '-maskabs':'absolute','-hidemask':'hidden'}
        keys={'-maskw':'width','-maskh':'height','-maskx':'x1','-maskcolor':'color'}
        i=0
        while i<len(words):
            key=words[i]
            if key in flags:
                enabled=True
                if i+1<len(words) and words[i+1].lower() in ('0','1','false','true','on','off'):
                    i+=1
                    enabled=words[i].lower() in ('1','true','on')
                settings[flags[key]]=enabled
            elif key in keys and i+1<len(words):
                i+=1
                settings[keys[key]]=words[i] if key=='-maskcolor' else number(words[i])
            else:raise ValueError('未知的瞬态眼罩选项 '+key)
            i+=1
        from formula_eye import polygon,touches
        points=polygon(eye,settings.get('width',.3),settings.get('height',.2),settings.get('x1',.1),
                       settings.get('absolute',False),center=settings.get('center',False))
        colors={'default':'#ffe96e','yellow':'#ffe96e','red':'#ff6666','green':'#59d394',
                'cyan':'#60dfe7','white':'#ffffff'}
        color=colors.get(settings.get('color','default').lower())
        if color is None:raise ValueError('未知眼罩颜色')
        eye.mask_settings=settings
        eye.mask_points=points if settings.get('shown',True) and not settings.get('hidden',False) else []
        eye.mask_color=color
        eye.results['mask_pass']=int(not touches(eye,points))
        self.e.charts.schedule()

    def marker(self,c):
        p,eye,note=self.cursors[c]
        if note not in self.e.charts.panels[p].drawings:raise ValueError('眼图游标已删除')
        return eye,note

    def move(self,c,y):
        _,note=self.marker(c)
        note['y']=number(y)
        self.e.charts.schedule()

    def vm(self,c,margin):
        eye,note=self.marker(c)
        if not hasattr(eye,'center'):eye.measure({'type':'opening','vref':str(note['y'])})
        return eye.margins(eye.center,note['y'])[margin]


def open_eye_workbench(viewer):
    import tkinter as tk
    from tkinter import ttk
    from batch_tcl import Interpreter
    engine=Interpreter(viewer)
    tool=engine.eyes
    file=engine.current
    wave_ids=engine.files[file].waves
    ids=[w for w in wave_ids if engine.signal(w).kind in ('analog','digital') and engine.file_of(w).data.unit in TIME_SCALE]
    if not ids:
        from tkinter import messagebox
        messagebox.showinfo('眼图测量','请先选择含模拟或单比特轨道的时域数据集。',parent=viewer.root)
        return
    win=tk.Toplevel(viewer.root)
    win.title('眼图测量')
    frame=ttk.Frame(win,padding=8)
    frame.pack(fill='both',expand=True)
    names=[engine.signal(w).name for w in ids]
    vars={}
    def field(row,col,label,key,value,choices=None):
        ttk.Label(frame,text=label).grid(row=row,column=col,sticky='w',padx=3)
        v=vars[key]=tk.StringVar(win,value)
        if choices:
            widget=ttk.Combobox(frame,textvariable=v,values=choices,state='readonly',width=14)
        else:widget=ttk.Entry(frame,textvariable=v,width=14)
        widget.grid(row=row,column=col+1,sticky='ew',padx=4,pady=3)
        return widget
    sig=field(0,0,'数据信号','sig',names[0],names)
    field(0,2,'触发方式','mode','HALFUI',('UI','HALFUI','EXT','自定周期'))
    clk=field(1,0,'外部时钟','clk',names[0],names)
    field(1,2,'时钟边沿','edge','RISE',('RISE','FALL','BOTH'))
    field(2,0,'眼图全宽 (s)','ui',f'{(viewer.right-viewer.left)*engine.scale(ids[0])/12:.7g}')
    field(2,2,'自定触发周期 (s)','step','1n')
    field(3,0,'触发相位 (s)','phase','0')
    field(3,2,'参考电平 (V)','vref','0.5')
    field(4,0,'DC 偏置 (V)','vdc','0')
    field(4,2,'AC 偏置 (V)','vac','0')
    field(5,0,'测量','type','opening',('opening','aperture','crossing'))
    table=ttk.Treeview(frame,columns=('name','value'),show='headings',height=8)
    table.heading('name',text='测量项')
    table.heading('value',text='值（秒或伏）')
    table.grid(row=7,column=0,columnspan=4,sticky='nsew',pady=4)
    frame.rowconfigure(7,weight=1)
    status=tk.StringVar(win)
    panel=None
    def run():
        nonlocal panel
        try:
            trigger=vars['mode'].get()
            settings=[f'ui={vars["ui"].get()}',f'phase={vars["phase"].get()}',
                      'trigger='+(vars['step'].get() if trigger=='自定周期' else trigger)]
            if trigger=='EXT':settings.extend(('trigsig='+ids[clk.current()],'trig_edge='+vars['edge'].get()))
            eye_key=tool.create(ids[sig.current()],*settings)
            tool.measure(eye_key,*[k+'='+vars[k].get() for k in ('type','vref','vdc','vac')])
            panel=tool.display(eye_key,panel if panel in engine.charts.panels else 'NULL','RESULT_ON')
            eye=tool.objects[eye_key]
            table.delete(*table.get_children())
            for name,value in eye.results.items():
                formatted=(f'{len(value)} 个交点' if isinstance(value,tuple) else f'{value:.9g}')
                table.insert('','end',values=(name,formatted))
            status.set(f'有效折叠段 {sum(map(len,eye.paths.values()))}')
        except (ValueError,KeyError,ArithmeticError) as exc:status.set(str(exc))
    ttk.Button(frame,text='构建并测量',command=run).grid(row=6,column=0,columnspan=2,sticky='w',padx=3)
    ttk.Label(frame,textvariable=status).grid(row=8,column=0,columnspan=4,sticky='w')
    return win
