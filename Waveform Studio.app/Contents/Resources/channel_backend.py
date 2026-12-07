"""Run generated, standalone HSPICE or SPUTIL inputs through the user's installed solver."""
import json
import os
from pathlib import Path
import re
import shlex
import signal
import subprocess
import sys
from tempfile import TemporaryDirectory,TemporaryFile
from threading import Thread

from formula_rf import Network
from sparam_solver import Result
from touchstone_import import read_network


def circuit_deck(circuit,fs):
    def node(k):return "0" if k<0 else f"n{k+1}"
    lines=["* Waveform Studio two-port corner",".option post=2 numdgt=10"]
    for k,((a,b),r) in enumerate(zip(circuit.ports,circuit.refs),1):
        lines.append(f"P{k} {node(a)} {node(b)} PORT={k} Z0={r:.17g}")
    for i,(kind,n,value) in enumerate(circuit.components,1):
        if kind in ("R","L","C","V"):pins=n[:2]
        else:pins=n[:4]
        tail=f"Z0={value[0]:.17g} TD={value[1]:.17g}" if kind=="T" else f"{value:.17g}"
        lines.append(f"{kind}{i} "+" ".join(node(p) for p in pins)+" "+tail)
    lines.append(f".ac poi {len(fs)}")
    for p in range(0,len(fs),5):lines.append("+ "+" ".join(f"{f:.17g}" for f in fs[p:p+5]))
    lines.extend([".lin sparcalc=1 format=touchstone dataformat=ri filename=channel_output",".end",""])
    return "\n".join(lines)


def worker(request,backend,host,cancel,started):
    script=Path(__file__).with_name("eda_job_worker.py")
    if backend=="vendor":
        command=[sys.executable,"-B",str(script)]
    elif backend=="ssh":
        if not re.fullmatch(r"(?:[A-Za-z0-9_][A-Za-z0-9_.-]*@)?[A-Za-z0-9][A-Za-z0-9_.-]*",host):
            raise ValueError("SSH 主机应为已授权的 host 或 user@host。")
        # The executable command is fixed; only data crosses stdin. The worker also
        # watches stdin for EOF, so losing the SSH client tears down its own job group.
        command=["ssh","-T","-o","BatchMode=yes","-o","ConnectTimeout=10","-o","ServerAliveInterval=10",
                 "-o","ServerAliveCountMax=2",host,"python3 -c "+shlex.quote(script.read_text())]
    else:raise ValueError("未知求解后端。")
    packet=json.dumps(request,ensure_ascii=True).encode()+b"\n"
    if len(packet)>50_000_000:raise ValueError("外部输入超过 50 MB。")
    with TemporaryFile() as out,TemporaryFile() as err:
        proc=subprocess.Popen(command,stdin=subprocess.PIPE,stdout=out,stderr=err,start_new_session=True)
        def send():
            try:
                proc.stdin.write(packet);proc.stdin.flush()
            except (ValueError,OSError):pass
        sender=Thread(target=send,daemon=True);sender.start()
        try:
            while proc.poll() is None:
                if started and b"WVS_JOB_STARTED " in os.pread(out.fileno(),12000,0):
                    started()
                    started=None
                if cancel.wait(.08):raise InterruptedError()
        finally:
            if proc.poll() is None:
                try:os.killpg(proc.pid,signal.SIGTERM)
                except ProcessLookupError:pass
                try:proc.wait(3)
                except subprocess.TimeoutExpired:
                    try:os.killpg(proc.pid,signal.SIGKILL)
                    except ProcessLookupError:pass
                    proc.wait()
            sender.join(2)
            proc.stdin.close()
        out.seek(0);err.seek(0)
        data=out.read(45_000_001)
        # Login shells on HPC hosts occasionally print a banner before the worker JSON.
        for line in reversed(data.splitlines()):
            try:
                reply=json.loads(line)
                if isinstance(reply,dict) and "error" in reply:raise ValueError(reply["error"])
                if isinstance(reply,dict) and "s2p" in reply and not proc.returncode:return reply["s2p"]
            except (json.JSONDecodeError,UnicodeDecodeError):continue
        raise ValueError("无法取得原厂求解结果。"+err.read(2400).decode(errors="replace").strip())


def run_vendor(item,engine,params,fs,cancel,started):
    if item.mode=="SPICE":
        circuit=engine.compile(params)
        request={"mode":"SPICE","source":circuit_deck(circuit,fs)}
        refs=circuit.refs;name="channel.s2p"
    else:
        if set(params)-{"zref_out"}:raise ValueError("SPUTIL 角点仅支持 zref_out=阻抗。")
        tgt=params.get("zref_out",engine.z)
        if tgt is not None and tgt<=0:raise ValueError("输出参考阻抗须为正。")
        net=engine.network
        refs=net.refs if tgt is None else (tgt,tgt)
        x=list(net.x);coeff=[r[0]+r[1] for r in net.matrices("S")]
        with TemporaryDirectory() as tmp:
            p=Path(tmp)/"input.s2p";Result(x,coeff,net.refs).write(p);source=p.read_text()
        text="NPORT 2\nTSTONEFILE input.s2p\n"+(f"ZREF_OUT {tgt:.17g}\n" if tgt is not None else "")+"TSTONE_OUT channel_output.s2p\n"
        request={"mode":"SPUTIL","source":text,"network":source}
        name=engine.output
    result=worker(request,item.backend,item.host,cancel,started)
    with TemporaryDirectory() as tmp:
        p=Path(tmp)/"channel_output.s2p";p.write_text(result,encoding="utf-8")
        n=Network(read_network(p)[0][1])
        return Result(list(n.x),[m[0]+m[1] for m in n.matrices("S")],refs,name)
