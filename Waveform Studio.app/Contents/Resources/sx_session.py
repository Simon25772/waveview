"""Source-linked linear and logic panels in WaveView text sessions."""
from dataclasses import dataclass, field
import math
import json
import os
from pathlib import Path
import shlex

from analysis_tools import TIME_SCALE
from file_input import load_plots
from panel_layouts import new_panel, unique_name
from workspace_io import write_text_atomically
import sx_notes
from complex_charts import MODES, PLANES, RF_METRICS, complex_pairs, projected


@dataclass
class Panel:
    kind: str
    attrs: dict
    lines: list = field(default_factory=list)
    drawings: list = field(default_factory=list)
    native_notes: bool = True
    measures: list = field(default_factory=list)
    link_enabled: bool = True


@dataclass
class View:
    name: str
    attrs: dict
    panels: list = field(default_factory=list)
    labels: list = field(default_factory=list)
    navigation: dict = field(default_factory=dict)
    mode: str = "rowcolumn"


def fields(words):
    return dict(word.split("=",1) for word in words if "=" in word)


def parse(path):
    sources, views, aliases, warnings = {}, [], {}, set()
    view = panel = None
    with open(path,encoding="utf-8-sig") as stream:
        for n,line in enumerate(stream,1):
            try:
                stripped = line.strip()
                if stripped.startswith("# wvs-plane-radius ") and panel is not None:
                    panel.attrs["wvs_radius"]=stripped.removeprefix("# wvs-plane-radius ")
                    continue
                if stripped=="# wvs-unlinked-panel" and panel is not None:
                    panel.link_enabled=False
                    continue
                if stripped.startswith("# wvs-navigation ") and view is not None:
                    from navigation_links import valid_settings
                    settings=json.loads(stripped.removeprefix("# wvs-navigation "))
                    if not valid_settings(settings):
                        raise ValueError("联动设置无效")
                    view.navigation=settings
                    continue
                if stripped.startswith("# wvs-graph-measures ") and panel is not None:
                    panel.measures=json.loads(stripped.removeprefix("# wvs-graph-measures "))
                    continue
                if stripped.startswith(sx_notes.PREFIX) and panel is not None:
                    panel.drawings = sx_notes.read_extension(stripped[len(sx_notes.PREFIX):])
                    panel.native_notes = False
                    continue
                if not stripped or stripped.startswith(("#",";")):
                    continue
                cmd,*args = shlex.split(line)
                attrs = fields(args)
                if cmd == "wdf":
                    key,filename=args[:2]
                    if key in sources:
                        raise ValueError("重复的文件编号")
                    filename=Path(filename)
                    sources[key]=(filename if filename.is_absolute() else Path(path).resolve().parent/filename).resolve()
                elif cmd == "wavealias":
                    aliases[(args[0],args[1])]=args[2]
                elif cmd == "waveview_begin":
                    if view is not None:
                        raise ValueError("嵌套的视图")
                    view=View(attrs.get("name",f"Waveview {args[0]}"),attrs)
                    view.mode="stack" if "stack" in args[1:2] else "row" if attrs.get("style")=="0" else "rowcolumn"
                    if attrs.get("synced")=="1":
                        view.navigation=dict(group="A",range=True,cursors=True)
                    views.append(view)
                elif cmd == "panel_begin":
                    if view is None or panel is not None:
                        raise ValueError("面板缺少所属视图")
                    panel=Panel(args[0],attrs)
                    view.panels.append(panel)
                    panel.drawings = sx_notes.native_hcursors(args)
                elif cmd == "label" and view is not None:
                    view.labels.append(sx_notes.native_label(args,attrs))
                elif cmd == "line":
                    if panel is None:
                        raise ValueError("轨道缺少所属面板")
                    panel.lines.append(attrs)
                elif cmd == "panel_end":
                    panel=None
                elif cmd == "waveview_end":
                    for idx,note in view.labels:
                        if 0<=idx<len(view.panels) and view.panels[idx].native_notes:
                            view.panels[idx].drawings.append(note)
                    view=panel=None
                elif cmd not in ("scalar","browserOpened","browserClosed"):
                    warnings.add(cmd)
            except (IndexError,ValueError) as exc:
                raise ValueError(f"SX 第 {n} 行无效：{exc}") from exc
    if view is not None or panel is not None:
        raise ValueError("SX 视图或面板未结束")
    return sources,views,aliases,warnings


def read_sx(path):
    from waveview import Dataset,Signal,Viewer
    sources,views,aliases,warnings=parse(path)
    datasets={}
    primary=[]
    for key,filename in sources.items():
        for title,data in load_plots(filename):
            left,right=Viewer.default_range(data)
            settings=dict(left=left,right=right,cursors=[None,None],selected=[],source_path=str(filename),
                          source_plot=title)
            datasets.setdefault(key,[]).append((title,data))
            primary.append([filename.name + (" · "+title if title else ""),data,settings])
    if not primary:
        raise ValueError("此 SX 会话未记录可读取的数据文件")
    runs=[]
    for view in views:
        members=[]
        panels=[]
        attrs_by_panel=[]
        xvars=[]
        backing=[]
        axis_unit=None
        for panel in view.panels:
            if panel.kind not in ("linear","logic","eyediag","histogram","log","semilogx","semilogy","loglog",*PLANES):
                warnings.add("panel "+panel.kind)
                continue
            name=unique_name(panel.attrs.get("ptitle") or f"Panel {len(panels)+1}",panels)
            pane=new_panel(name)
            if not panel.link_enabled or (view.attrs.get("synced")=="1" and
                    any(p.attrs.get("synced")=="1" for p in view.panels) and panel.attrs.get("synced")!="1"):
                pane["link_enabled"]=False
            pane["sx_kind"]=panel.kind if panel.kind in ("logic","eyediag","histogram",*PLANES) else "linear"
            params={}
            if panel.kind=="histogram" and "hist_bin" in panel.attrs:
                params["bin_count"]=int(panel.attrs["hist_bin"])
                if not 1<=params["bin_count"]<=65536:
                    raise ValueError("SX 直方图分箱数量无效")
            if panel.kind=="eyediag":
                from text_wave_import import engineering_number
                for key in ("eye_width","eye_shift","eye_period","start_time","stop_time"):
                    if key in panel.attrs:
                        params[key]=engineering_number(panel.attrs[key])
                if params.get("eye_width",1)<=0:
                    raise ValueError("眼图需要正值的单位间隔")
            if panel.kind=="smith":
                params["smith_data"]=panel.attrs.get("data","z").lower()
                params["normz"]=float(panel.attrs.get("normz",50.))
            if panel.kind in PLANES and "wvs_radius" in panel.attrs:
                params["radius"]=float(panel.attrs["wvs_radius"])
            if params:
                pane["parameters"]=params
            if panel.drawings:
                pane["drawings"]=panel.drawings
            pane["sx_panel"]={k:v for k,v in panel.attrs.items() if k in
                              ("ridx","cidx","xmin","xmax","ymin","ymax","uxmin","uxmax","uymin","uymax","xcur","mcur","xlabel","ylabel","y2label","axis2","xaxis","yaxis","xgrid","ygrid","complex")}
            if view.mode=="row":
                pane["sx_panel"].setdefault("ridx","0")
                pane["sx_panel"].setdefault("cidx",str(len(panels)))
            for line in panel.lines:
                if line.get("disp")=="hide":
                    continue
                if line.get("src")!="wdf":
                    warnings.add("src="+line.get("src","?"))
                    continue
                key,label=line.get("fidx"),line.get("name")
                options=[(title,data,s,None) for title,data in datasets.get(key,[])
                         for s in data.signals if s.name==label]
                if not options:
                    for title,data in datasets.get(key,[]):
                        pair=complex_pairs(data).get(label)
                        if pair:
                            mode=panel.attrs.get("complex","mag")
                            if mode not in MODES:
                                raise ValueError("不支持的复数显示方式 "+mode)
                            options.append((title,data,projected(label,pair,mode),pair))
                if len(options)!=1:
                    raise ValueError(f"轨道 {label} 在文件 {key} 中有 {len(options)} 个匹配；无法确定扫描段")
                title,data,sig,pair=options[0]
                if axis_unit is None:
                    axis_unit=data.unit
                if data.unit!=axis_unit and not (data.unit in TIME_SCALE and axis_unit in TIME_SCALE):
                    raise ValueError(f"视图 {view.name} 的面板横轴单位无法合并")
                ratio=TIME_SCALE.get(data.unit,1.)/TIME_SCALE.get(axis_unit,1.)
                trace=Signal(sig.name,sig.time if ratio==1 else [x*ratio for x in sig.time],sig.values,sig.kind)
                i=len(members)
                pane["traces"].append(i)
                origin=pair[0].name if pair else sig.name
                members.append((trace,str(sources[key]),title,origin,data.start*ratio,data.end*ratio))
                if pair:
                    spec=pane.setdefault("complex_lines",{})[str(i)]=dict(name=label,mode=panel.attrs.get("complex","mag"))
                    backing.append((spec,pair,str(sources[key]),title,data,ratio))
                attrs={k:v for k,v in line.items() if k in ("attr","user_color","alias","sigtype")}
                if (key,label) in aliases:
                    attrs.setdefault("alias",aliases[key,label])
                pane.setdefault("sx_attrs",{})[str(i)]=attrs
            if panel.measures:
                from graph_measure import EXTRA
                from tcl_views import MEASURES
                for metric in panel.measures:
                    line=metric.get("line")
                    options=metric.get("options",[])
                    if (type(line) is not int or not 0<=line<len(pane["traces"]) or
                        metric["op"] not in EXTRA|MEASURES.keys()|RF_METRICS or not isinstance(options,list)):
                        raise ValueError("无效的 SX 图形测量")
                    spec=dict(trace=pane["traces"][line],op=metric["op"],options=options)
                    if "ref_line" in metric:
                        idx=metric["ref_line"]
                        if type(idx) is not int or not 0<=idx<len(pane["traces"]):
                            raise ValueError("无效的 SX 图形测量参考轨道")
                        spec["ref_trace"]=pane["traces"][idx]
                    pane.setdefault("graph_measures",[]).append(spec)
            if pane["traces"]:
                panels.append(pane)
                attrs_by_panel.append(panel.attrs)
                if "xvar" in panel.attrs:
                    xvars.append((pane,panel.attrs["xvar"]))
        if not members:
            continue
        displayed=list(range(len(members)))
        for pane,reference in xvars:
            key,sep,label=reference.partition("|")
            matches=[(title,d,sig) for title,d in datasets.get(key,[]) for sig in d.signals if sig.name==label]
            if not sep or len(matches)!=1:
                raise ValueError("无法匹配参数横轴信号 "+reference)
            title,d,sig=matches[0]
            if d.unit!=axis_unit and not (d.unit in TIME_SCALE and axis_unit in TIME_SCALE):
                raise ValueError("参数横轴信号的采样域不兼容")
            path_key=str(sources[key])
            idx=next((i for i,m in enumerate(members) if m[1:4]==(path_key,title,label)),None)
            if idx is None:
                factor=TIME_SCALE.get(d.unit,1.)/TIME_SCALE.get(axis_unit,1.)
                trace=Signal(sig.name,sig.time if factor==1 else [t*factor for t in sig.time],sig.values,sig.kind)
                idx=len(members)
                members.append((trace,path_key,title,label,d.start*factor,d.end*factor))
            pane["x_signal"]=idx
        stored={}
        for spec,pair,path_key,title,data,ratio in backing:
            for part,sig in zip(("real","imag"),pair):
                ref=(path_key,title,sig.name)
                if ref not in stored:
                    stored[ref]=len(members)
                    trace=Signal(sig.name,sig.time if ratio==1 else [t*ratio for t in sig.time],sig.values,sig.kind)
                    members.append((trace,path_key,title,sig.name,data.start*ratio,data.end*ratio))
                spec[part]=stored[ref]
        data=Dataset([m[0] for m in members],min(m[4] for m in members),max(m[5] for m in members),axis_unit)
        left,right=Viewer.default_range(data)
        scale=TIME_SCALE.get(axis_unit,1.)
        cursors=[None,None]
        for pane,attrs in zip(panels,attrs_by_panel):
            from chart_axes import DB_MODES
            if pane.get("sx_kind") not in ("linear","logic") or "x_signal" in pane or attrs.get("xaxis") in DB_MODES:
                continue
            if "xmin" in attrs and "xmax" in attrs:
                left,right=float(attrs["xmin"])/scale,float(attrs["xmax"])/scale
                break
        for i,attribute in enumerate(("xcur","mcur")):
            cursors[i]=next((float(a[attribute])/scale for a in attrs_by_panel if attribute in a),
                            float(view.attrs[attribute])/scale if attribute in view.attrs else None)
        if not math.isfinite(left) or not math.isfinite(right) or right<=left or any(
                c is not None and not math.isfinite(c) for c in cursors):
            raise ValueError("SX 面板坐标无效")
        book=dict(active=0,range=[left,right],cursors=cursors.copy(),tabs=[dict(name=view.name,panels=panels,sx_title=view.attrs.get("wvtitle",""),sx_mode=view.mode,sx_metadata={k:view.attrs[k] for k in ("userinfo","testbench") if k in view.attrs})])
        from panel_layouts import validate_layouts
        validate_layouts(book,len(members))
        view_settings=dict(left=left,right=right,cursors=cursors,selected=displayed,
                           layouts=book,sx_refs=[list(m[1:4]) for m in members],
                           sx_title=view.attrs.get("wvtitle",""))
        if view.navigation.get("group"):
            view_settings["navigation_link"]=view.navigation
        runs.append([view.name,data,view_settings])
        if "dm" in view.attrs or any("vc" in a for a in attrs_by_panel):
            warnings.add("测量标注及监测器")
    active=len(primary) if runs else 0
    return primary+runs,active,[],sorted(warnings)


def quote(value):
    value=str(value)
    if any(c in value for c in "\n\r\0"):
        raise ValueError("SX 文本中出现非法换行或空字符")
    return '"'+value.replace("\\","\\\\").replace('"','\\"')+'"'


def _source_view(run):
    name,data,state=run
    book=state.get("layouts") or dict(range=[state["left"],state["right"]],cursors=state["cursors"],
        tabs=[dict(name=name,panels=[new_panel(f"Panel {n+1}",[i]) for n,i in enumerate(state["selected"])])])
    if "layouts" not in state and state.get("drawings"):
        scale=TIME_SCALE.get(data.unit,1.)
        for pane in book["tabs"][0]["panels"]:
            notes=state["drawings"].get(str(pane["traces"][0]),[])
            if notes:
                pane["drawings"]=[dict(note) for note in notes]
                for note in pane["drawings"]:
                    if note.get("space")!="screen":
                        note["x"]*=scale
                        if "x2" in note:
                            note["x2"]*=scale
    refs=state.get("sx_refs")
    used=list(dict.fromkeys(i for tab in book["tabs"] for pane in tab["panels"] for i in pane["traces"]))
    used.extend(dict.fromkeys(pane["x_signal"] for tab in book["tabs"] for pane in tab["panels"]
                              if "x_signal" in pane and pane["x_signal"] not in used))
    if not used:
        raise ValueError("请先在要保存的视图中添加波形")
    if refs is None:
        source=state.get("source_path")
        if not source:
            raise ValueError("SX 保存源文件引用。当前视图含内置或计算数据，可保存为 WVS 工作区")
        refs=[[source,state.get("source_plot",""),s.name] for s in data.signals]
    if max(used)>=len(refs):
        raise ValueError("派生轨道没有源文件引用，可保存为 WVS 工作区")
    files=list(dict.fromkeys(refs[i][0] for i in used))
    return data,state,book,refs,used,files

def write_sx(path, run, relative=True):
    write_sx_runs(path,[run],relative)


def write_sx_runs(path,runs,relative=True):
    path=Path(path).resolve()
    prepared=[_source_view(run) for run in runs]
    if not prepared:
        raise ValueError("没有可保存的波形视图")
    files=list(dict.fromkeys(f for *_,group in prepared for f in group))
    # Validate references before replacing any existing session. The text format
    # uses a file index and a signal name; that pair must identify one waveform.
    for filename in files:
        available={}
        for _,dataset in load_plots(filename):
            for sig in dataset.signals:
                available[sig.name]=available.get(sig.name,0)+1
        if any(available.get(refs[i][2],0)!=1 for _,_,_,refs,used,_ in prepared
               for i in used if refs[i][0]==filename):
            raise ValueError("所绘轨道没有唯一的源数据引用；请使用 WVS 工作区")
    with write_text_atomically(path) as stream:
        def put(line): stream.write(line+"\n")
        put("### Custom WaveView session file ###")
        for i,filename in enumerate(files):
            shown=os.path.relpath(filename,path.parent) if relative else os.path.abspath(filename)
            put(f"wdf {i} {quote(shown)} load=used")
        put("scalar list")
        t=0
        native_group=next((link["group"] for _,state,_,_,_,_ in prepared if (link:=state.get("navigation_link",{})).get("group") and link.get("range",True) and link.get("cursors",True)),None)
        for data,state,book,refs,_,_ in prepared:
            scale=TIME_SCALE.get(data.unit,1.)
            for tab in book["tabs"]:
                t+=1
                mode=tab.get("sx_mode","rowcolumn")
                arrangement="stack" if mode=="stack" else "horiz style=0" if mode=="row" else "horiz style=1"
                header=f"waveview_begin {t} {arrangement} {quote('name='+tab['name'])}"
                link=state.get("navigation_link",{})
                synced=bool(native_group and link.get("group")==native_group and link.get("range",True) and link.get("cursors",True))
                if synced:
                    header+=" synced=1"
                    for key,x in zip(("xcur","mcur"),book["cursors"]):
                        if x is not None:
                            header+=" "+key+"="+format(x*scale,".16g")
                title=tab.get("sx_title") or state.get("sx_title")
                if title:
                    header+=" showtitle=true "+quote("wvtitle="+title)
                for key,value in tab.get("sx_metadata",{}).items():
                    if key in ("userinfo","testbench"):header+=" "+quote(key+"="+value)
                put(header)
                if state.get("navigation_link",{}).get("group"):
                    put("# wvs-navigation "+json.dumps(state["navigation_link"],ensure_ascii=False))
                for row in sx_notes.label_rows(tab["panels"],quote):
                    put(row)
                for p,pane in enumerate(tab["panels"]):
                    native=dict(pane.get("sx_panel",{}))
                    attrs=[f"pidx={p}","ridx="+str(native.pop("ridx",p)),"cidx="+str(native.pop("cidx",0)),
                           "ptitle="+quote(pane["name"])]
                    if synced and pane.get("link_enabled",True) and pane.get("sx_kind","linear") in ("linear","logic") and "x_signal" not in pane:
                        attrs.append("synced=1")
                    for key in ("xmin","xmax","ymin","ymax","uxmin","uxmax","uymin","uymax","xcur","mcur","xlabel","ylabel","y2label"):
                        if key in native:
                            if key in ("xlabel","ylabel","y2label"):
                                attrs.extend((key+"="+quote(native[key]),"user"+key+"=1"))
                            else:
                                coordinate=float(native[key])
                                if not math.isfinite(coordinate):
                                    raise ValueError("SX 面板坐标无效")
                                attrs.append(key+"="+format(coordinate,".16g"))
                    if "complex" not in native and pane.get("complex_lines") and pane.get("sx_kind","linear")=="linear":
                        native["complex"]=next(iter(pane["complex_lines"].values()))["mode"]
                    for key in ("xaxis","yaxis","xgrid","ygrid","complex","axis2"):
                        if key in native:
                            attrs.append(key+"="+str(native[key]))
                    params=pane.get("parameters",{})
                    if pane.get("sx_kind")=="smith":
                        attrs.extend(("normz="+format(params.get("normz",50.),".16g"),"data="+params.get("smith_data","z"),"plot=z"))
                    if "bin_count" in params:
                        attrs.extend(("hist_bin="+str(params["bin_count"]),"hist_useDefault=false"))
                    if "eye_width" in params:
                        attrs.extend(("eye_plot=fold","eye_auto=false"))
                        if "eye_period" in params:attrs.append("eye_trig=user")
                    attrs.extend(k+"="+format(params[k],".16g") for k in ("eye_width","eye_shift","eye_period","start_time","stop_time") if k in params)
                    if "x_signal" in pane:
                        file,_,label=refs[pane["x_signal"]]
                        attrs.append(quote(f"xvar={files.index(file)}|{label}"))
                    if p==0 and pane.get("sx_kind") not in ("histogram","eyediag",*PLANES) and "x_signal" not in pane and native.get("xaxis") not in ("db","db20","db10","dbm10"):
                        attrs.extend(key+"="+format(x*scale,".16g") for key,x in zip(
                            ("xmin","xmax","xcur","mcur"),list(book["range"])+list(book["cursors"])) if x is not None and key not in native)
                    notes=pane.get("drawings",[])
                    wave_file={refs[i][2]:files.index(refs[i][0]) for i in pane["traces"]}
                    attrs.extend(sx_notes.horizontal_fields(notes,wave_file,quote))
                    is_logic=pane["traces"] and all(data.signals[i].kind!="analog" for i in pane["traces"])
                    put("  panel_begin "+pane.get("sx_kind","logic" if is_logic else "linear")+" "+" ".join(attrs))
                    if pane.get("sx_kind") in PLANES and "radius" in params:
                        put("    # wvs-plane-radius "+format(params["radius"],".16g"))
                    if not pane.get("link_enabled",True):
                        put("    # wvs-unlinked-panel")
                    if notes:
                        put("    "+sx_notes.write_extension(notes))
                    measures=[dict(line=pane["traces"].index(m["trace"]),op=m["op"],options=m.get("options",[]),
                                   **({"ref_line":pane["traces"].index(m["ref_trace"])} if "ref_trace" in m else {}))
                              for m in pane.get("graph_measures",[]) if m["trace"] in pane["traces"]]
                    if measures:
                        put("    # wvs-graph-measures "+json.dumps(measures,ensure_ascii=False,allow_nan=False,separators=(",",":")))
                    for l,i in enumerate(pane["traces"]):
                        file,_,label=refs[i]
                        if str(i) in pane.get("complex_lines",{}):
                            label=pane["complex_lines"][str(i)]["name"]
                        attrs=pane.get("sx_attrs",{}).get(str(i),{})
                        row=f"    line src=wdf lidx={l} fidx={files.index(file)} "+quote("name="+label)
                        for key in ("attr","user_color","alias","sigtype"):
                            if key in attrs:
                                row+=" "+quote(key+"="+attrs[key])
                        put(row+" disp=show")
                    put("  panel_end")
                put("waveview_end")
        put("browserOpened")
