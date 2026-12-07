"""Run Perl ACE programs in their own interpreter, using a dedicated local command stream."""
from contextlib import contextmanager
from pathlib import Path
import json
import os
import shutil
import socket
import subprocess
import sys
import tkinter as tk

from batch_tcl import Interpreter


def normalized(value):
    if isinstance(value,(tuple,list)):return [normalized(i) for i in value]
    if isinstance(value,(str,float,int)) or value is None:return value
    return str(value)


def run_perl(path,arg='',viewer=None,prefs=None,log=None):
    program=Path(path).resolve()
    perl=shutil.which('perl')
    if not program.is_file() or not perl:
        print('未找到 Perl 运行时或指定的脚本文件。',file=sys.stderr)
        return 1
    e=Interpreter(viewer,arg)
    if prefs:e.tk.call('sx_load_preference',str(prefs))
    if log:e.journal.configure(log)
    names=e.tk.splitlist(e.tk.call('info','commands','sx_*'))
    def send(out,value):
        out.write(json.dumps(value,ensure_ascii=False).encode('utf-8')+b'\n')
        out.flush()
    with _pair() as (parent,child):
        command=[perl,'-I'+str(Path(__file__).parent),'-MWVSBridge',str(program)]
        env={**os.environ,'WVS_PERL_ACE_FD':str(child.fileno())}
        with subprocess.Popen(command,env=env,pass_fds=(child.fileno(),)) as process:
            child.close()
            with parent.makefile('rwb') as link:
                send(link,names)
                for raw in link:
                    try:
                        cmd,*args=json.loads(raw)
                        if cmd not in names:raise ValueError('未知的 ACE 命令')
                        def tcl_arg(v):
                            if isinstance(v,list):return tuple(tcl_arg(t) for t in v)
                            if v is None:return ''
                            return v
                        answer=e.tk.call(cmd,*(tcl_arg(a) for a in args))
                        send(link,{'value':normalized(answer)})
                        if viewer:viewer.root.update_idletasks()
                    except (ValueError,TypeError,tk.TclError) as exc:
                        send(link,{'error':str(exc)})
            return process.wait()


@contextmanager
def _pair():
    parent,child=socket.socketpair()
    try:yield parent,child
    finally:
        parent.close()
        child.close()
