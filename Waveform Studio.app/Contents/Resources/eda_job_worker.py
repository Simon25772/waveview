"""Worker protocol for one licensed solver invocation in a private temporary directory."""
import json
import os
from pathlib import Path
import select
import shutil
import signal
import subprocess
import sys
import tempfile
import time


def main():
    request=json.loads(sys.stdin.buffer.readline(50_000_001))
    mode=request["mode"]
    tool={"SPICE":"hspice","SPUTIL":"sputil"}[mode]
    executable=shutil.which(tool)
    if not executable:raise ValueError("PATH 中找不到 "+tool)
    with tempfile.TemporaryDirectory(prefix="wvs-channel-") as tmp:
        folder=Path(tmp)
        if mode=="SPICE":
            (folder/"circuit.sp").write_text(request["source"],encoding="utf-8")
            cmd=[executable,"-i","circuit.sp","-o","analysis"]
        else:
            (folder/"network.spu").write_text(request["source"],encoding="utf-8")
            (folder/"input.s2p").write_text(request["network"],encoding="utf-8")
            cmd=[executable,"network.spu"]
        with (folder/"solver.log").open("wb") as log:
            proc=subprocess.Popen(cmd,cwd=tmp,stdin=subprocess.DEVNULL,stdout=log,stderr=subprocess.STDOUT,
                                  start_new_session=True)
            try:
                print("WVS_JOB_STARTED "+tool,flush=True)
                deadline=time.monotonic()+900
                while proc.poll() is None:
                    if time.monotonic()>=deadline:raise ValueError("外部求解超时。")
                    if select.select([sys.stdin.buffer],[],[],.12)[0]:
                        raise InterruptedError("作业已停止。")
            finally:
                if proc.poll() is None:
                    try:os.killpg(proc.pid,signal.SIGTERM)
                    except ProcessLookupError:pass
                    try:proc.wait(2)
                    except subprocess.TimeoutExpired:
                        try:os.killpg(proc.pid,signal.SIGKILL)
                        except ProcessLookupError:pass
                        proc.wait()
        output=folder/"channel_output.s2p"
        if proc.returncode or not output.is_file():
            logs=(folder/"analysis.lis",folder/"solver.log")
            tail="\n".join(p.read_text(errors="replace")[-2000:] for p in logs if p.is_file())
            raise ValueError(f"{tool} 没有生成网络结果。{tail}")
        if output.stat().st_size>32_000_000:raise ValueError("外部结果超过 32 MB。")
        print(json.dumps({"s2p":output.read_text(encoding="utf-8",errors="replace")},ensure_ascii=True))


if __name__=="__main__":
    def stop(*_):raise InterruptedError("作业已停止。")
    signal.signal(signal.SIGTERM,stop)
    signal.signal(signal.SIGHUP,stop)
    try:main()
    except (ValueError,OSError,KeyError,TypeError) as exc:
        print(json.dumps({"error":str(exc)},ensure_ascii=True))
        sys.exit(1)
