"""Coordinate transforms and folded-eye/histogram series for interactive panels."""
from dataclasses import dataclass
import math
from statistics import median

from special_plots import eye_traces, histogram
from timing_tools import edge_runs


DB_MODES = {"db":(20.,0.),"db20":(20.,0.),"db10":(10.,0.),"dbm10":(10.,30.)}
SCALE_NAMES = {"db":"dB20","db20":"dB20","db10":"dB10","dbm10":"dBm10","linear":"linear","log":"log"}


def decibels(value,mode):
    if mode not in DB_MODES:
        return value
    if not value or not math.isfinite(value):
        return math.nan
    factor,offset=DB_MODES[mode]
    return factor*math.log10(abs(value))+offset


def projected_bounds(values,mode):
    low,high=math.inf,-math.inf
    for v in values:
        value=decibels(v,mode)
        if math.isfinite(value):
            low,high=min(low,value),max(high,value)
    return (low,high) if low<=high else (0.,0.)


@dataclass
class Axis:
    low: float
    high: float
    first: float
    last: float
    log: bool = False

    def __post_init__(self):
        self.a,self.b = (math.log(self.low),math.log(self.high)) if self.log else (self.low,self.high)

    def pixel(self,value):
        if self.log:
            if value<=0:
                return None
            value=math.log(value)
        return self.first+(value-self.a)/(self.b-self.a)*(self.last-self.first)

    def value(self,pixel):
        ratio=(pixel-self.first)/(self.last-self.first)
        value=(1-ratio)*self.a+ratio*self.b
        return math.exp(value) if self.log else value


def axes(box,xlim,ylim,attrs):
    left,top,right,bottom=box
    return Axis(*xlim,left,right,attrs.get("xaxis")=="log"),Axis(*ylim,bottom,top,attrs.get("yaxis")=="log")


def display_bounds(low,high,log,positive):
    if log:
        if high<=0:
            return (1.,10.)
        if low<=0:
            low=positive()
        if low<=0 or not math.isfinite(low) or low>=high:
            low=high/10
        return low,high
    if low==high:
        diff=max(1e-12,abs(low)*.02) if low else 1.
        return low-diff,high+diff
    return low,high


def special_series(kind,line,options,cache,key):
    sig=line.signal
    if kind=="eyediag" and hasattr(line,"eye_model"):
        token=(key,id(line.eye_model))
        if token not in cache:cache[token]=line.eye_model.preview(line.wave,line.scale)
        return cache[token]
    if not sig.time or sig.kind=="bus":
        return []
    left=options.get("start_time",sig.time[0]*line.scale)/line.scale
    right=options.get("stop_time",sig.time[-1]*line.scale)/line.scale
    signature=(key,kind,len(sig.time),tuple(sorted(options.items())))
    if signature in cache:
        return cache[signature]
    if kind=="histogram":
        result=histogram(sig,left,right,int(options.get("bin_count",20)))
    else:
        width=options.get("eye_width")
        if width is None:
            runs,_=edge_runs(sig,(left,right),True)
            periods=[b-a for run in runs for a,b in zip(run.edges,run.edges[1:]) if b>a]
            width=(median(periods) if periods else max((right-left)/8,1e-12))*line.scale
        phase=options.get("eye_shift",0.)/line.scale
        if options.get("eye_period") and options["eye_period"]!=width:
            from tcl_eye import Eye
            eye=Eye.from_signal(sig,line.file.data.unit,line.file.data.end,
                                dict(ui=str(width),trigger=str(options["eye_period"]),phase=str(phase*line.scale),
                                     start_t=str(left*line.scale),stop_t=str(right*line.scale)))
            _,paths=eye.preview("data",line.scale)
        else:
            paths,_=eye_traces(sig,left,right,width/line.scale,phase)
        result=(width,paths)
    cache[signature]=result
    return result


def valid_parameters(kind, options):
    if kind not in ("linear","logic","histogram","eyediag","polar","smith") or not isinstance(options,dict):
        return False
    if kind in ("polar","smith"):
        return (set(options)<={"radius","normz","smith_data"} and all(type(value) in (int,float) and value>0 and math.isfinite(value) for key,value in options.items() if key!="smith_data") and options.get("smith_data","z") in ("z","y","s"))
    if kind=="histogram":
        bins=options.get("bin_count",20)
        return set(options)<= {"bin_count"} and type(bins) is int and 1<=bins<=65536
    if kind=="eyediag":
        return (set(options)<={"eye_width","eye_shift","eye_period","start_time","stop_time"} and
                all(type(v) in (float,int) and math.isfinite(v) for v in options.values()) and
                options.get("eye_width",1.)>0 and options.get("eye_period",1.)>0 and options.get("start_time",-math.inf)<options.get("stop_time",math.inf))
    return not options


def parametric_series(line, horizontal, cache, key):
    from array import array
    from special_plots import xy_points
    from waveview import Signal
    x=horizontal.signal
    y=line.signal
    signature=(key,"parametric",id(x),len(x.time),len(y.time))
    if signature not in cache:
        if horizontal.scale!=line.scale:
            x=Signal(x.name,array("d",(t*(horizontal.scale/line.scale) for t in x.time)),x.values,x.kind)
        cache[signature]=xy_points(x,y,-math.inf,math.inf)
    return cache[signature]


def clipped_paths(points,xlim,ylim):
    """Clip complete segments of a parametric trace on both axes as X can reverse."""
    previous=None
    path=[]
    for point in points:
        if not all(map(math.isfinite,point)):
            if path:
                yield path
            previous=None
            path=[]
            continue
        if previous is None:
            previous=point
            continue
        a,b=previous,point
        previous=point
        u,v=0.,1.
        for start,stop,limits in ((a[0],b[0],xlim),(a[1],b[1],ylim)):
            delta=stop-start
            if not delta:
                if not limits[0]<=start<=limits[1]:
                    u,v=1.,0.
                    break
            else:
                lo,hi=sorted(( (limits[0]-start)/delta,(limits[1]-start)/delta ))
                u,v=max(u,lo),min(v,hi)
        if u>v:
            if path:
                yield path
            path=[]
            continue
        part=[tuple(a[k]*(1-t)+b[k]*t for k in (0,1)) for t in (u,v)]
        if path and path[-1]!=part[0]:
            yield path
            path=[]
        if not path:
            path.append(part[0])
        path.append(part[1])
    if path:
        yield path
