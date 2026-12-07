"""Stateful Tcl sample/edge iterators and waveform interchange."""
from dataclasses import dataclass
from bisect import bisect_left, bisect_right
from pathlib import Path
import math
from analysis_tools import measure, sample
from timing_tools import edge_runs


@dataclass
class Scan:
    wave: str
    kind: str
    level: float = 0.
    indices: object = None
    position: int = 0
    started: bool = False
    coordinate: float | None = None


class ScanCommands:
    def __init__(self, engine):
        self.e=engine
        self.scans={}
        self.counter=0
        self.created=None
        self.widths={}
        self.units={}
        self.display_units={}
        binding={
            "sx_create_scan":self.create, "sx_scan_data_points":self.create,
            "sx_set_threshold":self.threshold, "sx_free_scan":self.free,
            "sx_fetch_x":lambda c:self.read(c,True), "sx_x_value":lambda c:self.read(c,True),
            "sx_fetch_real":lambda c:self.read(c,False), "sx_y_value":lambda c:self.read(c,False),
            "sx_fetch_imag":self.fetch_imag, "sx_fetch_vector":self.fetch_vector,
            "sx_scan_first":lambda c:self.move(c,"first"),
            "sx_scan_last":lambda c:self.move(c,"last"), "sx_scan_next":lambda c:self.move(c,"next"),
            "sx_goto_x":self.goto,"sx_jump_to_x":self.jump_x,"sx_scan_jump":self.jump, "sx_scan_prev":lambda c:self.move(c,"prev"), "sx_create_signal":self.new_signal, "sx_add_wave":self.new_signal,
            "sx_add_param":self.add_param,"sx_get_parm_cond":self.parm_cond,
            "sx_append_real":self.append_real,"sx_append_vector":self.append_vector,
            "sx_append_complex":self.append_complex,
            "sx_append_data":self.append_data,
            "sx_get_waveform_prop":self.property,"sx_get_waveform_prop_between":self.prop_between,
            "sx_signal_attribute":self.attribute,"sx_set_signal_attribute":self.set_attribute,
            "sx_get_real_at_x":self.e.at,"sx_get_imag_at_x":self.imag,
            "sx_get_x_from_y":self.crossing,"sx_source_tcl_file":self.e.source,
            "sx_close_all_wdf":self.close_all,"sx_open_wdf":self.e.open,"sx_close_wdf":self.e.close,
        }
        # Shared real-at-x implementation is already registered by the engine.
        binding.pop("sx_get_real_at_x")
        for name,func in binding.items():
            engine.register(name,func)

    def resolve(self, w):
        if w in self.e.waves:
            return w
        if self.e.current:
            result=self.e.find(self.e.current,w)
            if result!="NULL":
                return result
        raise ValueError("找不到波形 "+w)

    def create(self, w, kind, level=0.):
        w=self.resolve(w)
        kind=kind.upper()
        if kind not in ("POINT","RISE","FALL","CROSS","CHANGE"):
            raise ValueError("扫描类型须为 POINT、RISE、FALL、CROSS 或 CHANGE")
        self.counter+=1
        key=f"wvs_scan_{self.counter}"
        self.scans[key]=Scan(w,kind,float(level))
        self.refresh(self.scans[key])
        return key

    def refresh(self, scan):
        s=self.e.signal(scan.wave)
        if scan.kind=="POINT":
            scan.indices=range(len(s.time))
        elif scan.kind=="CHANGE":
            scan.indices=[i for i,v in enumerate(s.values) if i==0 or v!=s.values[i-1]]
        else:
            d=self.e.file_of(scan.wave).data
            edges=[]
            for rising in (True,False):
                if (rising and scan.kind=="FALL") or (not rising and scan.kind=="RISE"):
                    continue
                for run in edge_runs(s,(d.start,d.end),rising,scan.level)[0]:
                    edges.extend(run.edges)
            scan.indices=sorted(edges)
        scan.position=0
        scan.started=False
        scan.coordinate=None

    def threshold(self,key,level):
        scan=self.scans[key]
        scan.level=float(level)
        self.refresh(scan)

    def free(self,key):
        self.scans.pop(key,None)

    def goto(self,key,coordinate):
        from tcl_views import number
        scan=self.scans[key]
        if not scan.indices:return 0
        x=number(coordinate)/self.e.scale(scan.wave)
        s=self.e.signal(scan.wave)
        stamps=scan.indices if scan.kind not in ("POINT","CHANGE") else s.time
        if scan.kind=="CHANGE":stamps=[s.time[i] for i in scan.indices]
        scan.position=max(0,min(len(stamps)-1,bisect_right(stamps,x)-1))
        scan.coordinate=x
        scan.started=True
        return int(stamps[0]<=x<=stamps[-1])

    def jump_x(self,key,which,*opts):
        scan=self.scans[key]
        if which=="-edge" and len(opts)==1:return self.jump(key,opts[0])
        if opts:
            if len(opts)!=2 or opts[0]!="-trace":raise ValueError("使用 -trace 指定扫描轨迹")
            group=self.e.sources.group(scan.wave)
            i=int(opts[1])
            if not 0<=i<len(group):return 0
            wave=self.e.find(group[i],self.e.signal(scan.wave).name)
            if wave=="NULL":return 0
            scan.wave=wave
            self.refresh(scan)
        return self.move(key,which) if which in ("first","last","prev","next") else self.goto(key,which)

    def jump(self,key,count):
        scan=self.scans[key]
        steps=int(count)
        if steps<1 or not scan.indices:return 0
        target=(scan.position if scan.started else -1)+steps
        scan.coordinate=None
        scan.started=True
        scan.position=min(target,len(scan.indices)-1)
        return int(target<len(scan.indices))

    def move(self,key,op):
        scan=self.scans[key]
        n=len(scan.indices)
        i={"first":0,"last":n-1,"next":scan.position+1,"prev":scan.position-1}[op]
        if op=="prev" and n and scan.coordinate is not None:
            sig=self.e.signal(scan.wave)
            current=scan.indices[scan.position]
            t=sig.time[current] if scan.kind in ("POINT","CHANGE") else current
            if t<scan.coordinate:i=scan.position
        if 0<=i<n:
            scan.coordinate=None
            scan.position=i
            scan.started=True
            return 1
        return 0

    def read(self,key,x):
        scan=self.scans[key]
        if not scan.indices:
            return 0.
        s=self.e.signal(scan.wave)
        if scan.coordinate is not None:
            if x:return scan.coordinate*self.e.scale(scan.wave)
            at=min(s.time[-1],max(s.time[0],scan.coordinate))
            if s.kind=="complex":
                from formula_math import Wave
                return Wave(s.time,s.values).at(at).real
            if s.kind in ("digital","bus"):return s.values[bisect_right(s.time,at)-1]
            from analysis_tools import sample
            return sample(s,at)
        value=scan.indices[scan.position]
        if scan.kind in ("POINT","CHANGE"):
            if x:
                return s.time[value]*self.e.scale(scan.wave)
            sample = s.values[value]
            return sample.real if s.kind == "complex" else sample
        return value*self.e.scale(scan.wave) if x else scan.level

    def fetch_imag(self, key):
        scan = self.scans[key]
        signal = self.e.signal(scan.wave)
        if signal.kind=="complex" and scan.coordinate is not None:
            from formula_math import Wave
            at=min(signal.time[-1],max(signal.time[0],scan.coordinate))
            return Wave(signal.time,signal.values).at(at).imag
        if signal.kind == "complex" and scan.kind in ("POINT", "CHANGE") and scan.indices:
            return signal.values[scan.indices[scan.position]].imag
        return 0.

    def fetch_vector(self, key):
        scan = self.scans[key]
        if self.e.signal(scan.wave).kind in ("digital", "bus"):
            return self.read(key, False)
        return ""

    def add_param(self,w,name,items):
        from tcl_views import number
        if w not in self.widths or not name:raise ValueError("请选择脚本新建的信号并指定参数名")
        values=[number(v) for v in self.e.tk.splitlist(items)]
        if not values:raise ValueError("扫描参数至少需要一个值")
        sig=self.e.signal(w)
        if not hasattr(sig,"declared_parameters"):sig.declared_parameters={}
        sig.declared_parameters[name]=values

    def parm_cond(self,obj):
        charts=self.e.charts
        if obj in charts.lines:obj=charts.lines[obj].wave
        if obj not in self.e.waves:raise ValueError("需要曲线或信号句柄")
        p=self.e.file_of(obj).data.sweep_parameters
        return self.e.sources._format_condition(p,"withname") if p else ""

    def new_signal(self,name,kind,width="1",*options):
        from waveview import Signal,Dataset
        kind=kind.lower()
        if kind not in ("analog","real","complex","logic","digital"):
            raise ValueError("支持 real、analog、complex 和 logic 信号")
        units=""
        opts=list(options)
        if "-noprefix" in opts: opts.remove("-noprefix")
        if opts:
            if len(opts)!=2 or opts[0]!="-sigtype" or opts[1] not in ("voltage","volt","current","curr"):
                raise ValueError("不支持的信号选项")
            units="V" if opts[1] in ("voltage","volt") else "A"
        n=int(width)
        if not 1<=n<=1048576:
            raise ValueError("逻辑位宽无效")
        if self.created not in self.e.files:
            d=Dataset([],0.,0.,"s")
            self.created=self.e.add(Path("USER"),"USER",d)
        f=self.e.files[self.created]
        index=len(f.data.signals)
        w=f"{self.created}_wave_{index}"
        signal_kind = {"real":"analog", "analog":"analog", "complex":"complex"}.get(kind)
        sig=Signal("USER."+name, [], [], signal_kind or ("digital" if n==1 else "bus"))
        f.data.signals.append(sig)
        f.waves.append(w)
        self.e.waves[w]=(self.created,index)
        self.widths[w]=n
        self.units[w]=units
        return w

    def append(self,w,x,y,logic):
        if w not in self.widths:
            raise ValueError("只能向脚本创建的波形追加数据")
        s=self.e.signal(w)
        if (s.kind in ("digital", "bus")) != logic or (isinstance(y, complex) and s.kind != "complex"):
            return 0
        x=float(x)
        if not math.isfinite(x) or (s.time and x<s.time[-1]):
            raise ValueError("采样坐标必须是非递减的有限数值")
        if logic:
            y=str(y).lower()
            if not y or len(y)>self.widths[w] or any(c not in "01xz" for c in y):
                raise ValueError("逻辑值与位宽不匹配")
        else:
            y = complex(y) if s.kind == "complex" else float(y)
        d=self.e.file_of(w).data
        first=not s.time
        s.time.append(x)
        s.values.append(y)
        if first:
            d.start=min(sig.time[0] for sig in d.signals if sig.time)
        d.end=max(x,d.end) if any(sig is not s and sig.time for sig in d.signals) or not first else x
        return 1

    def append_real(self,w,x,y): return self.append(w,x,float(y),False)
    def append_vector(self,w,x,y): return self.append(w,x,y,True)
    def append_complex(self,w,x,real,imag):
        return self.append(w,x,complex(float(real), float(imag)),False)

    def append_data(self,w,x,y):
        kind = self.e.signal(w).kind
        if kind == "complex":
            real, imag = self.e.tk.splitlist(y)
            return self.append_complex(w,x,real,imag)
        return self.append(w,x,y,kind in ("digital", "bus"))

    def property(self,w,kind):
        ds=self.e.file_of(w).data
        return self.prop_between(w,kind,ds.start*self.e.scale(w),ds.end*self.e.scale(w))

    def attribute(self, identifier, option):
        wave = self.resolve(identifier)
        signal = self.e.signal(wave)
        unit = self.e.measurements.unit(wave)
        if option == "-name":
            return signal.name
        if option == "-unit":
            return unit
        if option == "-xunit":
            return "" if wave in self.widths else self.e.tk.call("sx_get_x_unit", wave)
        if option == "-yunit":
            return self.display_units.get(wave, "" if wave in self.widths else unit)
        if option == "-alias":
            return getattr(signal, "alias", "")
        raise ValueError(f"不支持的波形属性：{option}")

    def set_attribute(self, identifier, option, value):
        wave = self.resolve(identifier)
        if option != "-yunit":
            raise ValueError(f"不可设置的波形属性：{option}")
        self.display_units[wave] = value

    def prop_between(self,w,kind,left,right):
        metrics={"avg":"加权平均值","rms":"有效值 RMS","pp":"峰峰值","max":"最大值","min":"最小值"}
        if kind.lower() not in metrics:
            raise ValueError("支持 avg、rms、pp、max、min")
        signal = self.e.signal(w)
        if signal.kind == "complex":
            from waveview import Signal

            scale = self.e.scale(w)
            limits = (float(left) / scale, float(right) / scale)
            magnitude = Signal(signal.name, signal.time, [abs(value) for value in signal.values])
            return next(value for name, value, _ in measure(magnitude, limits, self.e.file_of(w).data.unit)
                        if name == metrics[kind.lower()])
        return self.e.metric(w,metrics[kind.lower()],("-xrange",left,right))

    def imag(self,w,x):
        sig=self.e.signal(w)
        if sig.kind=="complex":
            from formula_math import Wave
            t=min(sig.time[-1],max(sig.time[0],float(x)/self.e.scale(w)))
            return Wave(sig.time,sig.values).at(t).imag
        if sig.kind!="analog":
            raise ValueError("需要模拟信号")
        # Real-valued traces have identically zero imaginary component.
        return 0.

    def crossing(self,w,level,direction):
        s=self.e.signal(w)
        d=self.e.file_of(w).data
        from monitors import crossings
        side=direction.upper()
        if side not in ("LEFT","RIGHT"):
            raise ValueError("搜索方向为 LEFT 或 RIGHT")
        hits=crossings(s,float(level),d.start,d.end)
        return hits[0 if side=="LEFT" else -1]*self.e.scale(w) if hits else 0.

    def close_all(self):
        for f in list(self.e.files):
            self.e.close(f)
        self.scans.clear()
