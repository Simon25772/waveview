"""Two-dimensional voltage/time probability grids exported by HSPICE StatEye."""
from array import array
from dataclasses import dataclass
import math
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory

from simulation_formats import _converter, _execute, _convert_via_ssh


EXPORT='''if {[catch {
    set f [sx_open_sim_file_read [lindex [glob source.stet*] 0]]
    sx_export_precision 17
    set out [open stateye.dat w]
    puts $out WVS_STATEYE_1
    set found 0
    for {set w [sx_first_wave $f]} {$w ne "NULL"} {set w [sx_next_wave $w]} {
        set name [sx_get_name $w]
        if {![regexp -nocase {^(stateye|ber)-[0-9]+$} $name]} {continue}
        sx_export_data matrix.dat $name
        puts $out [list MATRIX $name]
        set src [open matrix.dat r]; fcopy $src $out; close $src
        puts $out ""; incr found
    }
    close $out
    if {!$found} {error "no stateye voltage/time matrix"}
} why]} {puts stderr $why; exit 1}
exit
'''


def read_stet(path,host=None):
    path=Path(path)
    executable=_converter("wv")
    if not executable and not host:
        raise ValueError("原始 .stet 需要本机 WaveView 或通过文件菜单选择许可转换主机。也可打开导出的 2dsweep Y 数据表。")
    with TemporaryDirectory(prefix="waveform-stateye-") as tmp:
        root=Path(tmp)
        source=root/("source"+path.suffix.lower())
        source.symlink_to(path.resolve())
        program=root/"stateye.tcl"
        program.write_text(EXPORT,encoding="ascii")
        output=root/"stateye.dat"
        if executable:
            _execute([executable,"-ace_no_gui",program.name],cwd=root,stdout=subprocess.DEVNULL)
        else:
            _convert_via_ssh(host,[source,program],["wv","-ace_no_gui",program.name],output)
        with output.open() as stream:
            return read_matrices(stream)


def read_matrices(stream):
    from waveview import Dataset,Signal
    matrix=None
    curves={}
    coordinates=()
    current=None
    data=None
    for raw in stream:
        s=raw.strip()
        if not s or s=="WVS_STATEYE_1" or s.startswith("#["):
            continue
        if s.startswith("MATRIX "):
            matrix=s.split()[1]
            if not re.fullmatch(r"(?:stateye|ber)-\d+",matrix,re.I) or matrix in curves:
                raise ValueError("统计眼矩阵名重复或格式不受支持")
            curves[matrix]={}
            current=None
        elif s.lower().startswith("#format 2dsweep y"):
            continue
        elif s.startswith("#sweep "):
            current=float(s.split()[1])
            if matrix is None or current in curves[matrix] or not math.isfinite(current):
                raise ValueError("统计眼电压扫描坐标无效")
            data=curves[matrix][current]=(array("d"),array("d"))
        elif s.lower().startswith("time "):
            names=s.split()
            if len(names)!=2 or names[1]!=matrix:
                raise ValueError("统计眼扫描名称不匹配")
        else:
            if current is None:raise ValueError("需要原生导出的电压扫描表")
            t,z=map(float,s.split())
            if not (math.isfinite(t) and math.isfinite(z) and 0<=z<=1):
                raise ValueError("统计眼网格包含无效时间或概率")
            data[0].append(t);data[1].append(z)
    if not curves:raise ValueError("没有找到统计眼网格")
    voltage=set(next(iter(curves.values())))
    if not voltage or any(set(c)!=voltage for c in curves.values()):
        raise ValueError("不同矩阵的电压刻度不匹配")
    runs=[]
    for y in sorted(voltage):
        signals=[]
        for name,rows in curves.items():
            t,z=rows[y]
            if not coordinates:
                if len(t)<2 or any(a>=b for a,b in zip(t,t[1:])):
                    raise ValueError("统计眼时间坐标应严格递增")
                coordinates=t
            if coordinates!=t:raise ValueError("不同矩阵的时间刻度不匹配")
            signals.append(Signal(name,coordinates,z))
        runs.append((f"StatEye · Y={y:g}",Dataset(signals,coordinates[0],coordinates[-1],"s",{"Y":y})))
    return runs


@dataclass
class Matrix:
    time: object
    voltage: tuple
    density: tuple
    name: str
    ber: tuple | None = None

    @classmethod
    def from_runs(cls,runs,name):
        if not re.fullmatch(r"stateye-\d+",name,re.I):
            raise ValueError("选择 stateye-端口号 对应的概率密度矩阵")
        port=name.partition("-")[2]
        records=[]
        for data in runs:
            if "Y" not in data.sweep_parameters:continue
            signals={s.name.lower():s for s in data.signals}
            if name.lower() in signals:
                row=signals[name.lower()]
                records.append((data.sweep_parameters["Y"],row,signals.get("ber-"+port)))
        records.sort(key=lambda r:r[0])
        if len(records)<2 or any(a[0]>=b[0] for a,b in zip(records,records[1:])):
            raise ValueError("需要两个以上不同电压的概率扫描")
        t=records[0][1].time
        if len(t)<2 or any(a>=b for a,b in zip(t,t[1:])):raise ValueError("统计眼的时间轴无效")
        for y,s,b in records:
            if (not math.isfinite(y) or any(sig.time!=t or len(sig.values)!=len(t) or
                any(not math.isfinite(z) or not 0<=z<=1 for z in sig.values) for sig in (s,b) if sig is not None)):
                raise ValueError("概率网格的坐标或数值无效")
        return cls(t,tuple(r[0] for r in records),tuple(r[1].values for r in records),
                   name,tuple(r[2].values for r in records) if all(r[2] is not None for r in records) else None)

    def middle_gap(self,zero=0.):
        if not 0<=zero<1:raise ValueError("概率阈值须在 [0,1) 内")
        present=[i for i,row in enumerate(self.density) if max(row)>zero]
        if len(present)<2:raise ValueError("零概率阈值下缺少两个电平")
        center=(self.voltage[present[0]]+self.voltage[present[-1]])/2
        best=None
        for j,instant in enumerate(self.time):
            low=max((self.voltage[i] for i in present if self.voltage[i]<=center and self.density[i][j]>zero),default=None)
            high=min((self.voltage[i] for i in present if self.voltage[i]>center and self.density[i][j]>zero),default=None)
            if low is not None and high is not None and (best is None or high-low>best[0]):
                best=high-low,instant,low,high
        if best is None:raise ValueError("没有同时包含两个电平的时间切片")
        return best


def register(engine):
    def measure(signal,*words):
        cfg={}
        for arg in words:
            k,eq,v=arg.partition("=")
            if not eq or k not in {"type","subtype","vref","vac","zero"}:
                raise ValueError("统计眼支持 type=ddr4 subtype=VIHL_AC 的电压开口")
            cfg[k]=v
        if cfg.get("type","").lower()!="ddr4" or cfg.get("subtype","").upper()!="VIHL_AC":
            raise ValueError("支持独立验证的 DDR4 VIHL_AC 子类型")
        from tcl_views import number
        if "zero" in cfg and number(cfg["zero"])!=0:
            raise ValueError("ACE 的非零概率门限尚未实现。StatEye 窗口可独立按密度门限测量物理开口。")
        for k in ("vref","vac"):
            if k in cfg:number(cfg[k])
        w=engine.scanner.resolve(signal)
        inputs=[engine.files[f].data for f in engine.sources.group(w)]
        matrix=Matrix.from_runs(inputs,engine.signal(w).name)
        gap=matrix.middle_gap()[0]
        # The vendor's VIHL_AC-only response carries unset sweep fields as zeros.
        return f"Aperture=0@Vcent=0 VIHL_AC={gap:.6g}"
    engine.register("sx_measure_stateye",measure)
