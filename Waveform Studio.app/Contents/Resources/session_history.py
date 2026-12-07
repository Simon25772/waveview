"""Tcl-replayable history for console commands and source-backed desktop navigation."""
from contextlib import contextmanager
import json
import math
import os
from pathlib import Path
import platform
import subprocess
import sys
import time
import tkinter as tk
from tkinter import ttk,filedialog

from workspace_io import write_text_atomically

HEADER='# Waveform Studio · Tcl 操作记录\n'
VIEW_KEYS=('left','right','cursors','selected','log','radix','snap','scope','query','highlighted','direct_plot')


class History:
    def __init__(self,viewer=None):
        self.viewer=viewer
        self.lines=[]
        self.path=None
        self.paused=0
        self.last_state=None
        self.timer=None
        self.line_limit=10000
        self.dropped=False
        if viewer:
            def cancel_capture(event):
                if event.widget is viewer.root and self.timer is not None:
                    viewer.root.after_cancel(self.timer)
                    self.timer=None
            viewer.root.bind("<Destroy>",cancel_capture,add="+")

    def write(self,source):
        if self.paused:return
        entry=source.rstrip('\n')
        if not entry.strip():return
        if len(self.lines)>=self.line_limit:
            self.lines.pop(0)
            self.dropped=True
        self.lines.append(entry)
        if self.path:
            try:
                with self.path.open('a',encoding='utf-8') as fp:fp.write(entry+'\n')
            except OSError as exc:
                self.path=None
                if self.viewer:self.viewer.status.configure(text=f'记录写入失败：{exc}')
                else:raise
        if self.viewer:self.viewer.root.event_generate('<<HistoryChanged>>',when='tail')

    def command(self,*words):
        interp=self.viewer.root.tk if self.viewer else self.interp
        interp.setvar('::wvs_history_command',interp.call('list',*words))
        self.write(interp.eval('set ::wvs_history_command'))

    @contextmanager
    def mute(self):
        self.paused+=1
        try:yield
        finally:self.paused-=1

    def configure(self,path):
        self.save(path)
        self.path=Path(path)

    def save(self,path):
        with write_text_atomically(path) as fp:
            fp.write(HEADER)
            if self.dropped:fp.write('# 内存记录已截取最近 10000 条操作\n')
            for line in self.lines:fp.write(line+'\n')

    def schedule(self):
        if self.paused or self.timer or not self.viewer:return
        self.timer=self.viewer.root.after_idle(self.capture)

    def capture(self):
        self.timer=None
        v=self.viewer
        if self.paused or v.current is None:return
        v.capture()
        _,_,view=v.runs[v.current]
        if not view.get('source_path'):return
        state={k:view[k] for k in VIEW_KEYS if k in view}
        payload=json.dumps([view['source_path'],view.get('source_plot'),view.get('text_options'),state],
                           ensure_ascii=False,separators=(',',':'))
        if self.last_state!=payload:
            self.last_state=payload
            self.command('wvs_restore_view',payload)

    def restore(self,encoded):
        v=self.viewer
        source,plot,text_opts,state=json.loads(encoded)
        def matches():
            return next((i for i,(_,_,view) in enumerate(v.runs) if view and
                         view.get('source_path')==source and view.get('source_plot')==plot),None)
        i=matches()
        if i is None:
            if not Path(source).is_file():raise ValueError(f'找不到重放所需文件 {source}')
            if not v.open_path(source,text_options=text_opts):raise ValueError('无法载入重放源文件')
            i=matches()
        if i is None:raise ValueError('找不到原始分析')
        lo,hi=state['left'],state['right']
        selected=state['selected']
        cursors=state['cursors']
        if not all(type(x) in (int,float) and math.isfinite(x) for x in (lo,hi)) or lo>=hi:
            raise ValueError('重放范围无效')
        if len(cursors)!=2 or not all(x is None or isinstance(x,(int,float)) and math.isfinite(x) for x in cursors):
            raise ValueError('游标无效')
        size=len(v.runs[i][1].signals)
        if not all(type(x) is int and 0<=x<size for x in [*selected,*state.get('highlighted',())]):
            raise ValueError('重放信号与源数据不一致')
        v.capture()
        v.runs[i][2].update({k:state[k] for k in VIEW_KEYS if k in state})
        v.current=None
        v.switch(i)

    def dialog(self):
        v=self.viewer
        win=tk.Toplevel(v.root)
        win.title('操作记录与重放')
        txt=tk.Text(win,width=85,height=22,wrap='none')
        txt.pack(fill='both',expand=True)
        def update(*_):
            txt.configure(state='normal')
            txt.delete('1.0','end')
            txt.insert('1.0','\n'.join(self.lines[-500:]))
            txt.see('end')
            txt.configure(state='disabled')
        sub=v.root.bind('<<HistoryChanged>>',update,add='+')
        win.bind('<Destroy>',lambda event:v.root.unbind('<<HistoryChanged>>',sub) if event.widget is win else None)
        bar=ttk.Frame(win,padding=5)
        bar.pack(fill='x')
        note=tk.StringVar(win)
        def action(write):
            p=(filedialog.asksaveasfilename if write else filedialog.askopenfilename)(parent=win,
                        defaultextension='.tcl',filetypes=[('Tcl / 日志',('*.tcl','*.log')),('全部文件','*')])
            if not p:return
            try:
                if write:
                    self.capture()
                    self.save(p)
                else:
                    from batch_tcl import Interpreter
                    with self.mute():Interpreter(v).source(p)
                note.set(f'已{"保存" if write else "重放"} {Path(p).name}')
            except (OSError,ValueError,tk.TclError) as exc:note.set(str(exc))
        for label,write in [('保存记录…',True),('重放文件…',False)]:
            ttk.Button(bar,text=label,command=lambda w=write:action(w)).pack(side='left')
        ttk.Label(bar,textvariable=note).pack(side='left')
        update()
        return win


def register(engine):
    hist=engine.viewer.journal if engine.viewer else History()
    engine.journal=hist
    hist.interp=engine.tk
    start=time.monotonic()
    def cpu():
        return f'Time point [Time Span : {time.monotonic()-start:.4g}s CPU Time : {time.process_time():.4g}s]'
    def mem():
        if sys.platform=='win32':
            import ctypes
            from ctypes import wintypes
            class MemoryCounters(ctypes.Structure):
                _fields_=[('cb',wintypes.DWORD),('PageFaultCount',wintypes.DWORD)]+[
                    (name,ctypes.c_size_t) for name in ('PeakWorkingSetSize','WorkingSetSize','QuotaPeakPagedPoolUsage',
                    'QuotaPagedPoolUsage','QuotaPeakNonPagedPoolUsage','QuotaNonPagedPoolUsage','PagefileUsage','PeakPagefileUsage')]
            counters=MemoryCounters()
            counters.cb=ctypes.sizeof(counters)
            kernel=ctypes.WinDLL('kernel32',use_last_error=True)
            kernel.GetCurrentProcess.restype=wintypes.HANDLE
            query=ctypes.WinDLL('psapi',use_last_error=True).GetProcessMemoryInfo
            query.argtypes=(wintypes.HANDLE,ctypes.POINTER(MemoryCounters),wintypes.DWORD)
            if not query(kernel.GetCurrentProcess(),ctypes.byref(counters),counters.cb):
                raise ctypes.WinError(ctypes.get_last_error())
            return f'Memory usage: {counters.WorkingSetSize/1048576:.2f}MB, Peak Memory uasge: {counters.PeakWorkingSetSize/1048576:.2f}MB'
        import resource
        peak=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss/(1048576 if sys.platform=='darwin' else 1024)
        proc=subprocess.run(['/bin/ps','-o','rss=','-p',str(os.getpid())],capture_output=True,text=True,check=True)
        return f'Memory usage: {int(proc.stdout.strip())/1024:.2f}MB, Peak Memory uasge: {peak:.2f}MB'
    def message(s):
        if engine.viewer:engine.viewer.status.configure(text=s)
        else:print(s)
    def replay_script(path,arg):
        previous=engine.argument
        engine.argument=arg
        try:
            with hist.mute():
                try:return engine.source(path)
                except tk.TclError:
                    if engine.exit_code()!=0:raise
        finally:engine.argument=previous
    engine.register('wvs_replay_script',replay_script)
    engine.register('sx_log',hist.write)
    engine.register('sx_display_message',message)
    engine.register('sx_cputime',cpu)
    engine.register('sx_mem',mem)
    engine.register('sx_version',lambda:('Waveform Studio 0.5','S-2021.09 workflow',platform.system()))
    if engine.viewer:
        engine.register('wvs_restore_view',hist.restore)
        engine.tk.createcommand('wvs_exit_desktop',lambda:engine.viewer.root.after_idle(engine.viewer.root.destroy))
        engine.tk.eval('proc sx_exit {} {wvs_exit_desktop; exit}')
    else:
        engine.tk.eval('proc sx_exit {} {exit}')
