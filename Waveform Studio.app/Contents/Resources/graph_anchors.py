"""Editable trace-attached graph measurement anchors in chart coordinates."""
import math
from graph_measure import anchor_value, limits_option
from power_measure import POWER, options_dict

ANCHORED = POWER | {"delay","diff","length","ydiff","fvst","jitter"}


def markers(canvas,key,metric,line,ref,xa,ya,number):
    op=metric.op
    if op not in ANCHORED:
        return
    opts=options_dict(metric.options)
    s=line.signal
    low,high=s.time[0]*line.scale,s.time[-1]*line.scale
    center=low/2+high/2
    def x(key,default):
        return number(opts[key]) if key in opts else default
    def value(obj,t):
        return anchor_value(obj.signal,t/obj.scale)
    def level(obj,k):
        return limits_option(opts,obj.signal,(obj.signal.time[0],obj.signal.time[-1]),k,50,number)
    ref=ref or line
    if op in ("length","diff","delay","fvst"):
        a,b=x("-x1",center),x("-x2",center)
        points=[("-x1",a,level(line,"-y") if op=="fvst" else level(line,"-y1") if op=="delay" else value(line,a)),
                ("-x2",b,level(line,"-y") if op=="fvst" else level(ref,"-y2") if op=="delay" else value(ref,b))]
    else:
        a=x("-x",center)
        y=level(line,"-y") if op=="jitter" else value(line,a)
        points=[("-x",a,y)]
        if op=="ydiff":
            points.append(("-x",a,value(ref,a)))
        if op=="jitter":
            width=x("-width",(high-low)/10)
            if opts.get("-crosstype","rising")=="vcrossing":
                points=[("-x",a,y-width/2),("-x",a,y+width/2)]
            else:
                points=[("-x",a-width/2,y),("-x",a+width/2,y)]
    pixels=[]
    for opt,t,val in points:
        if not all(map(math.isfinite,(t,val))) or not (xa.low<=t<=xa.high and ya.low<=val<=ya.high):
            continue
        px,py=xa.pixel(t),ya.pixel(val)
        tags=("measure_anchor","metric:"+str(key),"coordinate:"+opt)
        canvas.create_oval(px-4,py-4,px+4,py+4,fill="#273448",outline="#efb3de",width=2,tags=tags)
        pixels.extend((px,py))
    if len(pixels)==4:
        item=canvas.create_line(*pixels,fill="#efb3de",dash=(3,3),tags=("measure_segment",))
        canvas.tag_lower(item,"measure_anchor")


def move(metric,opt,x,y,line,number,offset=0.):
    opts=options_dict(metric.options)
    if metric.op=="jitter" and opts.get("-crosstype","rising")!="vcrossing":
        # A jitter handle translates a fixed-width interval.
        x+=offset
    if metric.op not in ("jitter","fvst"):
        x=min(max(x,line.signal.time[0]*line.scale),line.signal.time[-1]*line.scale)
    opts[opt]=format(x,".16g")
    if metric.op in ("jitter","fvst") and "-ylock" not in opts:
        opts["-y"]=format(y,".16g")
        opts["-ytype"]="level"
    return tuple(part for k,v in opts.items() for part in ((k,) if v is True else (k,v)))

def hit(canvas,event,measures,lines,axes,number):
    for item in reversed(canvas.find_overlapping(event.x-3,event.y-3,event.x+3,event.y+3)):
        tags=canvas.gettags(item)
        if "measure_anchor" not in tags:
            continue
        key=next(t[7:] for t in tags if t.startswith("metric:"))
        if key not in measures and key.isdecimal():
            key=int(key)
        opt=next(t[11:] for t in tags if t.startswith("coordinate:"))
        metric=measures[key]
        offset=0.
        if metric.op=="jitter":
            line=lines[metric.line]
            opts=options_dict(metric.options)
            center=number(opts["-x"]) if "-x" in opts else (line.signal.time[0]/2+line.signal.time[-1]/2)*line.scale
            offset=center-axes[line.panel][0].value(event.x)
        return key,opt,offset
    return None
