"""Desktop window, graph-export and Tcl editor interactions."""
import os
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory
import tkinter as tk


def complete(editor,engine,event=None):
    line=editor.get('insert linestart','insert')
    match=re.search(r'(?:^|[;\s\[])([\w:]+)$',line)
    if not match:return
    prefix=match[1]
    standard=engine.tk.splitlist(engine.tk.call('info','commands',prefix+'*'))
    matches=sorted(set(standard)|{n for n in engine.completions if n.startswith(prefix)})
    if not matches:
        editor.bell()
        return 'break'
    first,last=matches[0],matches[-1]
    length=next((i for i,(a,b) in enumerate(zip(first,last)) if a!=b),min(len(first),len(last)))
    common=first[:length]
    def accept(text):
        editor.insert('insert',text[len(prefix):]+(' ' if len(matches)==1 else ''))
    if len(matches)==1 or len(common)>len(prefix):accept(common)
    else:
        menu=tk.Menu(editor,tearoff=False)
        for name in matches[:60]:menu.add_command(label=name,command=lambda n=name:accept(n))
        bbox=editor.bbox('insert')
        if bbox:menu.tk_popup(editor.winfo_rootx()+bbox[0],editor.winfo_rooty()+bbox[1]+bbox[3])
    return 'break'


def register(engine):
    engine.completions=set()
    def add_names(*names):
        if not names or any(not re.fullmatch(r'[\w:]+',n) for n in names):raise ValueError('需要一个或多个 Tcl 命令名')
        engine.completions.update(names)
    engine.register('sx_register_cmd',add_names)
    v=engine.viewer
    if v is None:return
    charts=engine.charts
    normal=[None]
    def maximize():
        if normal[0] is None:normal[0]=v.root.geometry()
        try:v.root.state('zoomed')
        except tk.TclError:v.root.geometry(f'{v.root.winfo_screenwidth()}x{v.root.winfo_screenheight()}+0+0')
    def restore():
        v.root.state('normal')
        if normal[0]:
            v.root.geometry(normal[0])
            normal[0]=None
    def resize(w,h):
        w,h=int(w),int(h)
        if w<=0 or h<=0:raise ValueError('窗口尺寸须为正')
        v.root.geometry(f'{w}x{h}')
    def raise_app():
        v.root.deiconify()
        v.root.lift()
        v.root.focus_force()
    def expand(identifier):
        w=engine.scanner.resolve(identifier)
        sig=engine.signal(w)
        data=engine.file_of(w).data
        i=next((i for i,r in enumerate(v.runs) if r[1] is data),None)
        if i is None:v.load(data,engine.file_of(w).title)
        elif v.current!=i:v.switch(i)
        idx=engine.waves[w][1]
        parts=re.split('[./]',sig.name)
        prefix=sig.name[:-len(parts[-1])-1] if len(parts)>1 else ''
        from signal_browser import ALL_SCOPES
        v.browser.rebuild_tree(prefix or ALL_SCOPES)
        tree=v.browser.tree
        node=v.browser.scope_nodes[v.current].get(prefix)
        if node:
            parent=node
            while parent:
                tree.item(parent,open=True)
                parent=tree.parent(parent)
        v.query.set('')
        v.highlighted={idx}
        v.filter_list()
        if idx in v.row_indices:
            row=v.row_indices.index(idx)
            v.list.selection_clear(0,'end')
            v.list.selection_set(row)
            v.list.see(row)
    def dump(key,path,*args):
        from plot_export import save_plot
        opts=list(args)
        no_header='-noheader' in opts
        if no_header:opts.remove('-noheader')
        maxheight=None
        if opts:
            if len(opts)!=2 or opts[0]!='-maxheight':raise ValueError('支持 -noheader 和 -maxheight 像素')
            maxheight=int(opts[1])
            if maxheight<=0:raise ValueError('高度须为正')
        view=charts.views[key]
        title=view.title
        target=Path(path)
        try:
            if no_header:view.title=''
            charts.update(key)
            with TemporaryDirectory(dir=target.parent) as tmp:
                image=Path(tmp)/'chart.jpg'
                save_plot(view.canvas,image,max_height=maxheight)
                os.replace(image,target)
        finally:
            view.title=title
            charts.schedule()
    def lines(w):
        key=engine.scanner.resolve(w)
        return tuple(h for h,line in charts.lines.items() if line.wave==key)
    def metadata(key,view,*text):
        if len(text)>1:raise ValueError('接受一个文本值')
        values=charts.views[view].metadata
        if text:values[key]=text[0]
        return values.get(key,'')

    def export_histogram(path,p):
        import math
        import statistics
        from workspace_io import write_text_atomically
        from chart_axes import special_series
        panel=charts.panels[p]
        if panel.kind!='histogram' or not panel.lines:raise ValueError('请选择含波形的直方图面板')
        with write_text_atomically(path) as stream:
            stream.write('# SAVED HISTOGRAM MEASURES\n# Waveform Studio\n')
            for key in panel.lines:
                line=charts.lines[key]
                ys=[y for y in line.signal.values if isinstance(y,(int,float)) and math.isfinite(y)]
                if not ys:continue
                bins=special_series('histogram',line,panel.options,charts.cache,key)
                width=bins[0][1]-bins[0][0] if bins else 0.
                metrics=(('μ',statistics.fmean(ys)),('σ',statistics.stdev(ys) if len(ys)>1 else 0.),
                         ('RANGE',max(ys)-min(ys)),('BIN-Width',width))
                stream.write('\n# '+line.signal.name+'\n')
                for label,value in metrics:stream.write(f'{label}={value:.3g}\n')

    def spec_line(p,name,y):
        from tcl_views import number
        level=number(y)
        w=engine.scanner.new_signal(name,'analog',1)
        lo,hi=charts.limits(p,'x')
        engine.scanner.append_real(w,lo,level)
        engine.scanner.append_real(w,hi if hi>lo else lo+1,level)
        line=charts.line(p,w)
        charts.lines[line].alias=name
        charts.lines[line].custom_color=True
        charts.lines[line].rgb=(255,255,255)
        return line

    def cursor_pair(p,a,b,*opts):
        if opts:raise ValueError('尚不支持此游标对选项')
        charts.cursor(p,a)
        charts.cursor(p,b)
        return "NULL"
    def cursor_value():
        active=charts.views.get(charts.active)
        if active:
            points=[marker.x for marker in charts.cursors.values() if marker.parent==active.focus]
            if points:return points[-1]
        value=v.cursors[v.active_cursor.get()]
        if value is None:raise ValueError('未放置游标')
        from analysis_tools import TIME_SCALE
        return value*TIME_SCALE.get(v.data.unit,1.)
    commands={'sx_set_wv_userinfo':lambda v,*s:metadata('userinfo',v,*s),
              'sx_set_wv_testbench':lambda v,*s:metadata('testbench',v,*s),
              'sx_append_spec_line':spec_line,'sx_export_hist_meas':export_histogram,'sx_show_maximized':maximize,'sx_show_minimized':v.root.iconify,'sx_show_normal':restore,
              'sx_resize_window':resize,'sx_raise_app':raise_app,'sx_expand_hierarchy':expand,'sx_dump_wv':dump,
              'sx_get_plot_lines':lines,'sx_add_cursor_pair':cursor_pair,'sx_cursor_value':cursor_value}
    for name,cmd in commands.items():engine.register(name,cmd)
