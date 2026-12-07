"""Source selection, sampled export range and ACE waveform export commands."""
from bisect import bisect_left,bisect_right
import csv
import heapq
from itertools import groupby
import math
from pathlib import Path
import re
from wave_checks import scalar
from workspace_io import write_text_atomically
from table_view import cell
from analysis_tools import TIME_SCALE


class ExportCommands:
    def __init__(self,engine):
        self.e=engine
        self.bounds=(None,None,None)
        self.offset=0.
        self.precision=5
        self.delimiter=None
        self.bus_style="[#]"
        self.csv=False
        self.high,self.low=3.3,0.
        self.rise=self.fall=1e-11
        for name,fn in (("range",self.set_range),("offset",self.set_offset),("precision",self.set_precision),
                        ("delimiter",self.set_delimiter),("bus_index_style",self.set_style),("csv",self.set_csv),
                        ("pwl_level",self.set_levels),("pwl_slew",self.set_slew)):
            engine.register("sx_export_"+name,fn)
        for fmt in ("data","pwl","mfile","out","vcd"):
            engine.register("sx_export_"+fmt,lambda path,selection,*args,k=fmt:self.export(k,path,selection,args))
        engine.register("sx_hspice_measure",self.measure)

    def set_range(self,start,end,step=None):
        a=None if start.lower()=="begin" else scalar(start)
        b=None if end.lower()=="end" else scalar(end)
        dx=None if step is None else scalar(step)
        if (a is not None and b is not None and b<a) or (dx is not None and dx<=0):
            raise ValueError("导出范围或步长无效")
        self.bounds=a,b,dx

    def set_levels(self,high,low):
        self.high,self.low=scalar(high),scalar(low)

    def set_slew(self,rise,fall):
        a,b=scalar(rise),scalar(fall)
        if min(a,b)<0: raise ValueError("转换边沿时间不能为负")
        self.rise,self.fall=a,b

    def set_offset(self,x): self.offset=scalar(x)

    def set_precision(self,n):
        n=int(n)
        if not 1<=n<=17: raise ValueError("精度范围为 1 至 17")
        self.precision=n

    def set_delimiter(self,s):
        if s not in (".","/",":","_"): raise ValueError("层级分隔符无效")
        self.delimiter=s

    def set_style(self,s):
        if s not in ("_#","_#_","[#]","<#>"): raise ValueError("总线索引格式无效")
        self.bus_style=s

    def set_csv(self,value):
        if value not in ("on","off"): raise ValueError("使用 on 或 off")
        self.csv=value=="on"

    def select(self,selection):
        result=[]
        for token in self.e.tk.splitlist(selection):
            if token in self.e.waves:
                result.append(token)
            else:
                matches=self.e.match(token)
                if not matches: raise ValueError("没有匹配的波形 "+token)
                result.extend(matches)
        if not result: raise ValueError("请选择波形")
        files={self.e.waves[h][0] for h in result}
        if len(files)!=1: raise ValueError("请选择同一数据集的波形")
        return self.e.files[files.pop()], [self.e.signal(h) for h in dict.fromkeys(result)]

    def grid(self,signals,ds,uniform=True,offset=0.):
        factor=TIME_SCALE.get(ds.unit,1.)
        a,b,step=self.bounds
        lo=max(ds.start*factor,ds.start*factor if a is None else a,offset if offset else -math.inf)
        hi=min(ds.end*factor,ds.end*factor if b is None else b)
        if hi<lo: raise ValueError("导出区间和源波形无交集")
        if step and uniform:
            n=math.floor((hi-lo)/step+1e-12)+1
            if n>10_000_000: raise ValueError("输出超过一千万个等距坐标")
            return (lo+i*step for i in range(n))
        def knots(s):
            for i in range(bisect_left(s.time,lo/factor),bisect_right(s.time,hi/factor)):
                yield s.time[i]*factor
        return (x for x,_ in groupby(heapq.merge((lo,hi),*(knots(s) for s in signals))))

    def label(self,s,netname):
        name=getattr(s,"native_name",s.name)
        if netname:
            m=re.fullmatch(r"[vViI]\((.*)\)",name)
            if m:name=m[1]
        return re.sub(r"(?<=[\w)])[./](?=[\w\\])",lambda _:self.delimiter,name) if self.delimiter else name

    def export(self,fmt,path,selection,options):
        file,sigs=self.select(selection)
        ds=file.data
        factor=TIME_SCALE.get(ds.unit,1.)
        opts=list(options)
        radix="binary"
        if "-radix" in opts:
            k=opts.index("-radix")
            if k+1>=len(opts) or opts[k+1] not in ("binary","decimal","hex","octal"):
                raise ValueError("逻辑进制选项无效")
            radix=opts[k+1]
            del opts[k:k+2]
        if set(opts)-{"-nox","-netname"}: raise ValueError("暂不支持该导出选项")
        labels=[self.label(s,"-netname" in opts) for s in sigs]
        def fmtval(y):
            if isinstance(y,(float,int)): return format(y,f".{self.precision-1}E")
            if not y or radix=="binary" or any(c not in "01" for c in y): return y
            return format(int(y,2),{"decimal":"d","hex":"x","octal":"o"}[radix])
        def row(x):
            native = x / factor
            output = []
            for signal in sigs:
                # Preserve an exact sample when scaling the export coordinate and back adds rounding.
                cursor = native
                point = bisect_left(signal.time, native)
                for index in (point, point - 1):
                    if 0 <= index < len(signal.time) and signal.time[index] * factor == x:
                        cursor = signal.time[index]
                        break
                output.append(fmtval(cell(signal, cursor, ds.end)))
            return output
        time_key="TIME" if ds.unit in TIME_SCALE else "FREQ" if ds.unit=="Hz" else ds.unit
        if fmt in ("pwl","out","vcd") and ds.unit not in TIME_SCALE:
            raise ValueError("该格式需要时域波形")
        with write_text_atomically(path) as out:
            if fmt=="data":
                modifiers = (" #dataonly" if "-nox" in opts else "") + (" #csv" if self.csv else "")
                out.write(f"#format table{modifiers} ## Waveform Studio\n")
                widths = [0 if s.kind == "analog" else max(map(len, s.values), default=1) for s in sigs]
                if any(widths):
                    out.write("#logic " + " ".join(map(str, widths)) + "\n")
                    if radix != "binary":
                        out.write(f"#radix {radix}\n")
                writer=csv.writer(out,delimiter="," if self.csv else " ",lineterminator="\n")
                writer.writerow(([] if "-nox" in opts else [time_key])+labels)
                for x in self.grid(sigs,ds):
                    values = [value or ("x" * width if width else "NaN") for width, value in zip(widths, row(x))]
                    writer.writerow(([] if "-nox" in opts else [fmtval(x)]) + values)
            elif fmt=="mfile":
                out.write("% Waveform Studio\n")
                names=[re.sub(r"[^a-zA-Z0-9_]", "__",s) for s in labels]
                names=[n if n and n[0].isalpha() else "w_"+n for n in names]
                if len(set(names+[time_key]))!=len(names)+1: raise ValueError("波形名转换后发生冲突")
                if any(s.kind!="analog" for s in sigs): raise ValueError("M 脚本暂仅导出模拟信号")
                for i,label in enumerate([time_key]+names):
                    out.write(label+" = [")
                    for x in self.grid(sigs,ds):
                        val=x if i==0 else cell(sigs[i-1],x/factor,ds.end)
                        out.write(" "+(fmtval(val) or "NaN"))
                    out.write(" ];\n")
            elif fmt=="pwl":
                self.pwl(out,sigs,labels,ds)
            else:
                self.changes(out,fmt,sigs,labels,ds)

    def pwl(self,out,sigs,labels,ds):
        factor=TIME_SCALE[ds.unit]
        nodes=set()
        out.write("* Waveform Studio SPICE PWL\n")
        from bus_tracks import bit_tracks
        # Expand buses in their declared bit order, preserving selected-source order.
        sources=(item for s,label in zip(sigs,labels) for item in (
            ((part,part.name) for part in bit_tracks(s,label,self.bus_style)) if s.kind=="bus" else [(s,label)]))
        for s,label in sources:
            m=re.fullmatch(r"([vi])\((.*)\)",label,re.I)
            prefix,node=(m[1].upper(),m[2]) if m else ("V",label)
            if not re.fullmatch(r"[\w./:$!\[\]<>+\-]+",node) or (prefix,node.casefold()) in nodes:
                raise ValueError("源节点名无效或重复 "+node)
            nodes.add((prefix,node.casefold()))
            out.write(f"{prefix}{node} {node} 0 PWL(\n")
            previous=None
            times=list(self.grid([s],ds,False,self.offset))
            for i,x in enumerate(times):
                y=cell(s,x/factor,ds.end)
                if s.kind=="digital":
                    if y not in ("0","1"):continue
                    y=self.high if y=="1" else self.low
                if y=="": continue
                t=x-self.offset
                if t<0: raise ValueError("PWL 时间不能为负")
                def emit(at,val): out.write(f"+ {at:.{self.precision-1}E}  {val:.{self.precision-1}E}\n")
                if previous is not None and s.kind=="digital" and previous!=y:
                    emit(t,previous)
                    duration=self.rise if y>previous else self.fall
                    t+=min(duration,times[i+1]-x if i+1<len(times) else duration)
                if s.kind!="digital" or previous!=y or i+1==len(times):emit(t,y)
                previous=y
            if previous is None:raise ValueError("激励没有已知电平 "+node)
            out.write("+)\n")

    def changes(self,out,fmt,sigs,labels,ds):
        if any(re.search(r"\s",n) or not n for n in labels):
            raise ValueError("导出信号名不能含空白")
        if fmt=="vcd":
            out.write("$timescale 1 fs $end\n$scope module top $end\n")
            for i,(s,n) in enumerate(zip(sigs,labels)):
                width=64 if s.kind=="analog" else max(map(len,s.values),default=1)
                out.write(f"$var {'real' if s.kind=='analog' else 'wire'} {width} id{i} {n} $end\n")
            out.write("$upscope $end\n$enddefinitions $end\n")
        else:
            if any(s.kind=="bus" for s in sigs): raise ValueError("OUT 导出需要单比特或模拟信号")
            out.write(";! output_format 5.3\n.time_resolution 1e-06\n.voltage_resolution 1.0\n.current_resolution 1.0\n.case S\n")
            for i,(s,n) in enumerate(zip(sigs,labels)):
                kind="l" if s.kind=="digital" else "i" if s.name.lower().startswith("i(") else "v"
                out.write(f".index {n} {i} {kind}\n")
        previous=[None]*len(sigs)
        for x in self.grid(sigs,ds):
            tick=round(x*1.e15)
            if tick<0: raise ValueError("输出时间轴不能为负")
            out.write(("#" if fmt=="vcd" else "")+str(tick)+"\n")
            for i,s in enumerate(sigs):
                y=cell(s,x/TIME_SCALE[ds.unit],ds.end)
                if y=="" or previous[i]==y: continue
                previous[i]=y
                if fmt=="out":
                    val=format(y,f".{self.precision-1}E") if s.kind=="analog" else {"x":"10","z":"5"}.get(y,y)
                    out.write(f"{i} {val}\n")
                elif s.kind=="analog": out.write(f"r{y:.{self.precision}g} id{i}\n")
                elif s.kind=="bus": out.write(f"b{y} id{i}\n")
                else: out.write(f"{y}id{i}\n")

    def measure(self,f,netlist,path,digits=5,style="lis"):
        from hspice_measure import parse_cards,evaluate_cards
        data=self.e.files[f]
        digits=int(digits)
        if not 1<=digits<=17 or style not in ("csv","tab","lis","mt0"):
            raise ValueError("测量结果格式或精度无效")
        cards=parse_cards(Path(netlist).read_text(encoding="utf-8-sig"))
        rows=evaluate_cards(cards,[(data.title,data.data)])
        with write_text_atomically(path) as stream:
            labels=[r[2] for r in rows]
            values=[format(r[3],f".{digits}g") if r[3] is not None else "failed" for r in rows]
            if style=="lis":
                for label,value in zip(labels,values): stream.write(f"{label} = {value}\n")
            elif style=="mt0":
                stream.write("$DATA1\n.TITLE Waveform Studio\n"+" ".join(labels+["alter#"])+"\n"+" ".join(values+["1"])+"\n")
            else:
                writer=csv.writer(stream,delimiter="," if style=="csv" else "\t",lineterminator="\n")
                writer.writerow(labels)
                writer.writerow(values)
