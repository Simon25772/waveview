"""Eye objects shared by the equation editor, waveform panels and Tcl measurements."""
import ast
import math
import statistics

from analysis_tools import TIME_SCALE
from eye_mask import Mask,first_hit
from formula_math import Wave
from tcl_eye import Eye,boundaries
from timing_tools import edge_runs

EYE_FUNCTIONS={'create_eye','measure_eyesize','measure_aperture','measure_eyeopen','eye_mask'}


def signal_of(w,label):
    from waveview import Signal
    if not isinstance(w,Wave) or w.axis_unit not in TIME_SCALE:raise ValueError('眼图输入必须是时域波形')
    if w.logic is not None:return w.logic
    sig=Signal(label,w.time,w.values,w.kind)
    sig.axis_unit=w.axis_unit
    return sig


def create(signal,trigger_signal=0,eye_width='auto',user_width=None,trigger_period='HALFUI',
           start_i=0,stop_i=None,start_t=None,stop_t=None,phase=0, data_rate=None):
    sig=signal_of(signal,'眼图输入')
    factor=TIME_SCALE[signal.axis_unit]
    clock=None
    if isinstance(trigger_signal,Wave):
        clock=(signal_of(trigger_signal,'触发时钟'),TIME_SCALE[trigger_signal.axis_unit])
    mode=str(eye_width).lower().replace(' ','_')
    if mode in ('auto','0','0.0'):
        times=[]
        for edge in (True,False):
            runs,_=edge_runs(sig,(sig.time[0],sig.time[-1]),edge)
            times.extend(t*factor for run in runs for t in run.edges)
        times.sort()
        steps=sorted(b-a for a,b in zip(times,times[1:]) if b>a)
        if not steps:raise ValueError('无法估计 UI，请输入宽度')
        # Shortest regularly observed symbol interval, rejecting isolated runt intervals.
        base=next((h for i,h in enumerate(steps[:-1]) if steps[i+1]<=h*1.12),steps[0])
        ui=2*statistics.median(h for h in steps if .88*base<=h<=1.12*base)
    elif mode in ('user','1','1.0'):ui=float(user_width)
    elif mode in ('data_rate','datarate','2','2.0'):ui=2/float(data_rate or user_width)
    else:raise ValueError('眼图宽度选择 auto、user 或 data_rate')
    trigger='EXT' if clock else str(trigger_period).upper().replace(' ','')
    trigger={'HALFUI':'HALFUI','HALF_UI':'HALFUI','UI/2':'HALFUI','1.0':'HALFUI','0.0':'UI'}.get(trigger,trigger)
    opts={'ui':str(ui),'trigger':trigger,'phase':str(phase),'start_i':str(int(start_i))}
    if stop_i is not None:
        if int(stop_i)<int(start_i):raise ValueError('停止序号小于开始序号')
        opts['stop_i']=str(int(stop_i)-int(start_i)+1)
    if start_t is not None:opts['start_t']=str(start_t)
    if stop_t is not None:opts['stop_t']=str(stop_t)
    return Eye.from_signal(sig,signal.axis_unit,sig.time[-1],opts,clock)


def polygon(eye,width,height,x1,absolute=0,lower_bound=None,upper_bound=None,center=0):
    levels=[y for paths in eye.paths.values() for _,p in paths for _,y in p]
    low=min(levels) if lower_bound is None else float(lower_bound)
    high=max(levels) if upper_bound is None else float(upper_bound)
    if not absolute:width,height,x1=width*eye.ui,height*(high-low),x1*eye.ui
    if width<=0 or height<=0 or x1<0 or x1>width/2 or high<=low:raise ValueError('眼罩尺寸无效')
    y=(low+high)/2
    x=eye.ui/2
    if center:
        _,a,b,_=boundaries(eye.all_crossings(y))
        x=(a+b)/2
    l,r=x-width/2,x+width/2
    a,b=y-height/2,y+height/2
    return [(l,y),(l+x1,a),(r-x1,a),(r,y),(r-x1,b),(l+x1,b),(l,y)]


def touches(eye,points):
    mask=Mask('mask',points,True)
    return any(first_hit(path,mask) is not None for group in eye.paths.values() for _,path in group)


def shape(eye,opening_type='Diamond',accuracy=1,vref=None,return_type='Width'):
    if vref is None:
        vals=[y for group in eye.paths.values() for _,p in group for _,y in p]
        vref=(max(vals)+min(vals))/2
    _,a,b,_=boundaries(eye.all_crossings(vref))
    x=(a+b)/2
    m=eye.margins(x,vref)
    width=b-a
    low,high=vref-m['ml'],vref+m['mh']
    kind=str(opening_type).lower()
    shoulders={'diamond':.5,'rectangle':0.,'hexagon':.25}
    if kind not in shoulders or not 0<float(accuracy)<=100:raise ValueError('形状或精度无效')
    left,right=0.,1.
    while right-left>max(1e-7,float(accuracy)/100):
        ratio=(left+right)/2
        pts=polygon(eye,width*ratio,(high-low)*ratio,width*ratio*shoulders[kind],1,low,high,1)
        if touches(eye,pts):right=ratio
        else:left=ratio
    if str(return_type).lower() not in ('height','width'):raise ValueError('请选择 height 或 width')
    return left*(high-low if str(return_type).lower()=='height' else width)


def measurement(op,eye,vref=.5,dc=0,ac=0,return_type=None):
    mode='aperture' if op=='measure_aperture' else 'opening'
    eye.measure({'type':mode,'vref':str(vref),'vdc':str(dc),'vac':str(ac)})
    key=str(return_type or ('aper' if mode=='aperture' else 'wh')).lower()
    key={'aperture_time':'aper','min_delay':'xmin','max_delay':'xmax','centerx':'xval_center',
         'iheight_atcenterx':'height_center','oheight_atcenterx':'oheight_center'}.get(key,key)
    if key not in eye.results:raise ValueError('该眼图未提供此结果：'+key)
    return eye.results[key]


def eye_call(op,node,ev,signals):
    def arg(a):
        if isinstance(a,ast.Name) and a.id not in signals:
            try:return ev(a)
            except ValueError:return a.id
        if isinstance(a,ast.Constant) and isinstance(a.value,str):return a.value
        return ev(a)
    args=[arg(a) for a in node.args]
    kwargs={k.arg:arg(k.value) for k in node.keywords}
    try:
        if op=='create_eye':return create(*args,**kwargs)
        if not args or not isinstance(args[0],Eye):raise ValueError('请先构建眼图')
        if op=='eye_mask':return int(not touches(args[0],polygon(*args,**kwargs)))
        if op=='measure_eyeopen':return shape(*args,**kwargs)
        return measurement(op,*args,**kwargs)
    except TypeError as exc:raise ValueError('眼图参数无效：'+str(exc)) from exc
