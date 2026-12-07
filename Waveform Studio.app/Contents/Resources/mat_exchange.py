"""IEEE MATLAB Level 4 dense matrices, using the MathWorks MAT-File Format chapter 2."""

import array
import json
import math
import os
from pathlib import Path
import re
import struct
import sys
from tempfile import NamedTemporaryFile

from workspace_io import write_text_atomically

TYPES = ("d", "f", "i", "h", "H", "B")
META = "waveform_info"


def _read_matrices(path):
    matrices = {}
    with open(path, "rb") as stream:
        size = os.fstat(stream.fileno()).st_size
        while stream.tell() < size:
            header = stream.read(20)
            if len(header) != 20:
                raise ValueError("MAT v4 矩阵头不完整。")
            if header.startswith((b"MATLAB", b"\x89HDF")):
                raise ValueError("请选择 MATLAB Level 4 文件；在 MATLAB 中可用 save(...,'-v4') 生成。")
            endian = "<" if 0 <= struct.unpack("<i", header[:4])[0] <= 52 else ">"
            kind, rows, cols, imag, length = struct.unpack(endian+"5i", header)
            machine, fmt = divmod(kind, 1000)
            precision, matrix_type = divmod(fmt, 10)
            if (machine != (0 if endian == "<" else 1) or precision not in range(6) or
                    matrix_type not in (0, 1) or not 0 <= rows or cols <= 0 or
                    imag not in (0, 1) or not 2 <= length <= 1024):
                raise ValueError("MAT v4 仅支持 IEEE 稠密数值矩阵。")
            label = stream.read(length)
            if len(label)!=length or not label.endswith(b"\0"):
                raise ValueError("MAT v4 变量名损坏。")
            name = label[:-1].decode("ascii")
            code=TYPES[precision]
            count=rows*cols
            bytes_needed=count*array.array(code).itemsize*(1+imag)
            if bytes_needed > size-stream.tell():
                raise ValueError("MAT v4 矩阵数据不完整。")
            if matrix_type==1:
                stream.seek(bytes_needed, 1)
                continue
            planes=[]
            for _ in range(1+imag):
                data=array.array(code)
                data.fromfile(stream,count)
                if (sys.byteorder=="little") != (endian=="<"):
                    data.byteswap()
                planes.append(data)
            if name in matrices:
                raise ValueError(f"MAT 变量名重复：{name}")
            matrices[name]=(rows,cols,planes)
    return matrices


def _native(matrices, spec):
    from waveview import Dataset, Signal
    if spec.get("format")!="waveform-studio" or spec.get("version")!=1:
        raise ValueError("MAT 波形元数据版本不受支持。")
    start,end,unit=spec["start"],spec["end"],spec["unit"]
    if not math.isfinite(start) or not math.isfinite(end) or end<start or not isinstance(unit,str):
        raise ValueError("MAT 波形坐标无效。")
    signals=[]
    for key,name,kind in spec["signals"]:
        rows,cols,planes=matrices[key]
        if (not isinstance(name,str) or len(planes)!=1 or cols<2 or
            kind not in ("analog","digital","bus") or (kind!="bus" and cols!=2)):
            raise ValueError("MAT 波形矩阵维度或类型无效。")
        raw=planes[0]
        times=list(raw[:rows])
        if (not all(map(math.isfinite,times)) or any(x>y for x,y in zip(times,times[1:])) or
                (times and not start<=times[0]<=times[-1]<=end)):
            raise ValueError("MAT 波形横轴无效。")
        if kind=="analog":
            values=list(raw[rows:])
        else:
            if any(v not in (0,1,2,3) for v in raw[rows:]):
                raise ValueError("MAT 数字矩阵须使用 0、1、2（x）、3（z）。")
            values=["".join("01xz"[int(raw[j*rows+i])] for j in range(1,cols)) for i in range(rows)]
        signals.append(Signal(name,times,values,kind))
    if not signals:
        raise ValueError("MAT 文件没有信号。")
    return [("MAT",Dataset(signals,start,end,unit))]


def read_mat(path):
    from waveview import Dataset, Signal
    matrices=_read_matrices(path)
    if META in matrices:
        rows,cols,planes=matrices[META]
        try:
            if len(planes)!=1 or min(rows,cols)!=1:
                raise ValueError("元数据形状无效")
            metadata=json.loads(bytes(int(v) for v in planes[0]).decode("utf-8"))
            return _native(matrices,metadata)
        except (TypeError,KeyError,AttributeError,ValueError,IndexError,OverflowError) as exc:
            raise ValueError(f"MAT 波形元数据无效：{exc}") from exc

    def check_axis(x):
        if not x or not all(map(math.isfinite,x)) or any(a>b for a,b in zip(x,x[1:])):
            raise ValueError("MAT 横轴必须是非递减的有限数值。")

    def traces(name,x,columns):
        return [Signal(base + suffix,x,values) for base,parts in columns
                for suffix,values in zip((" · Re"," · Im") if len(parts)==2 else ("",),parts)]

    axis_key=next((k for k,(rows,cols,planes) in matrices.items()
                   if k.casefold() in ("time","t","frequency","freq","f","x") and
                   min(rows,cols)==1 and len(planes)==1),None)
    if axis_key is not None:
        x=list(matrices.pop(axis_key)[2][0])
        check_axis(x)
        unit=("s" if axis_key.casefold() in ("t","time") else
              "Hz" if axis_key.casefold() in ("f","freq","frequency") else "x")
        signals=[]
        for name,(rows,cols,planes) in matrices.items():
            if rows==len(x):
                columns=[(name if cols==1 else f"{name}[{j+1}]",
                          [list(p[j*rows:(j+1)*rows]) for p in planes]) for j in range(cols)]
            elif cols==len(x):
                columns=[(name if rows==1 else f"{name}[{j+1}]",
                          [list(p[j::rows]) for p in planes]) for j in range(rows)]
            else:
                continue
            signals.extend(traces(name,x,columns))
        if not signals:
            raise ValueError("MAT 坐标向量没有相同长度的信号。")
        return [(axis_key,Dataset(signals,x[0],x[-1],unit))]
    runs=[]
    for name,(rows,cols,planes) in matrices.items():
        if not rows:
            continue
        if min(rows,cols)==1:
            x=list(range(rows*cols))
            signals=traces(name,x,[(name,[list(p) for p in planes])])
            unit="index"
        else:
            x=list(planes[0][:rows])
            if len(planes)==2 and any(planes[1][:rows]):
                raise ValueError("MAT 表格的第一列横轴必须为实数。")
            check_axis(x)
            columns=[(name if cols==2 else f"{name}[{j+1}]",
                      [list(p[j*rows:(j+1)*rows]) for p in planes]) for j in range(1,cols)]
            signals=traces(name,x,columns)
            unit="x"
        runs.append((name,Dataset(signals,x[0],x[-1],unit)))
    if not runs:
        raise ValueError("MAT 文件没有可读的数值矩阵。")
    return runs


def _matrices(data, signals):
    entries=[]
    for i,sig in enumerate(signals,1):
        suffix=re.sub("[^a-zA-Z0-9_]", "_",sig.name)
        key=f"s{i}_{suffix}"[:63]
        entries.append([key,sig.name,sig.kind])
        if sig.kind=="analog":
            yield key,[sig.time,sig.values],False
        else:
            width=max((len(v) for v in sig.values),default=1)
            padded=[v.rjust(width,v[0] if v[0] in "xz" else "0") for v in sig.values]
            yield key,[sig.time,*([float("01xz".index(s[j])) for s in padded] for j in range(width))],False
    if not entries:
        raise ValueError("请至少选择一条信号。")
    metadata=dict(format="waveform-studio",version=1,unit=data.unit,start=data.start,end=data.end,signals=entries)
    yield META,[json.dumps(metadata,ensure_ascii=False,allow_nan=False).encode("utf-8")],True


def write_mat(path,data,signals):
    path=Path(path)
    with NamedTemporaryFile(dir=path.parent,delete=False) as stream:
        tmp=Path(stream.name)
        try:
            for key,columns,is_bytes in _matrices(data,signals):
                label=key.encode("ascii")+b"\0"
                stream.write(struct.pack("<5i",50 if is_bytes else 0,len(columns[0]),len(columns),0,len(label)))
                stream.write(label)
                for col in columns:
                    raw=array.array("B" if is_bytes else "d",col)
                    if sys.byteorder=="big":
                        raw.byteswap()
                    raw.tofile(stream)
            stream.close()
            os.replace(tmp,path)
        finally:
            tmp.unlink(missing_ok=True)


def write_m(path,data,signals):
    with write_text_atomically(path) as stream:
        stream.write("% Waveform Studio: first column = axis, other columns = amplitude or logic bits MSB first.\n")
        stream.write("% Logic encoding: 0, 1, 2 (X), 3 (Z). waveform_info is a UTF-8 JSON byte vector.\n")
        for key,columns,is_bytes in _matrices(data,signals):
            if is_bytes:
                stream.write(f"{key} = uint8([" + " ".join(map(str,columns[0])) + "]).';\n")
                continue
            if not columns[0]:
                stream.write(f"{key} = zeros(0,{len(columns)});\n")
                continue
            stream.write(f"{key} = [\n")
            for row in zip(*columns):
                stream.write(" ".join("NaN" if math.isnan(v) else
                                      ("Inf" if v>0 else "-Inf") if math.isinf(v) else
                                      format(v,".17g") for v in row)+";\n")
            stream.write("];\n")
