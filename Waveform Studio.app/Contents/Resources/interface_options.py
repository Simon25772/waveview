"""Live desktop settings and a subset of S-2021.09 preference and shortcut files."""
from bisect import bisect_left,bisect_right
from pathlib import Path
import re
import tkinter as tk
from tkinter import filedialog,font,ttk
from workspace_io import write_text_atomically

CHOICES={"grid_brightness":("normal","low","off"),"signame_align":("left","right","center"),
         "gui_font":("small","medium","large")}
LABELS={"grid_brightness":"网格亮度","signame_align":"轨道名对齐","gui_font":"界面字号"}
ACTIONS={"menuToggleBrowser":"toggle_browser","menuLoadSession":"restore_session","menuSaveSession":"save_session",
         "menuRefreshWaveView":"draw","menuRedoZoom":"redo_zoom","menuUndoZoom":"undo_zoom",
         "menuFitAllPanels":"fit","RBBarShowHide":"toggle_ribbon",
         "menuJumpCursorForward":"jump_forward","menuJumpCursorBackward":"jump_backward"}
DEFAULT_KEYS={
    "CTRL-H":("General","DOWN","menuToggleBrowser"),"CTRL-L":("General","DOWN","menuLoadSession"),
    "CTRL-R":("General","DOWN","menuRefreshWaveView"),"CTRL-V":("General","DOWN","menuSaveSession"),
    "CTRL-F1":("General","DOWN","RBBarShowHide"),"KEY-R":("Waveform","DOWN","menuRedoZoom"),
    "CTRL-U":("Waveform","DOWN","menuUndoZoom"),"CTRL-T":("Waveform","DOWN","menuFitAllPanels"),
    "KEY-F9":("Waveform","DOWN","menuJumpCursorForward"),"KEY-B":("Waveform","DOWN","menuJumpCursorBackward"),
}


def sequence(key,when="DOWN"):
    parts=key.upper().split("-")
    if parts[-1] in ("LEFT","RIGHT","HOME","END"):sym=parts[-1].capitalize()
    elif re.fullmatch(r"F(?:[1-9]|1\d|2[0-4])",parts[-1]):sym=parts[-1]
    elif re.fullmatch("[A-Z0-9]",parts[-1]):sym=parts[-1].lower()
    else:raise ValueError("未知按键 "+key)
    aliases={"KEY":"","CTRL":"Control","ALT":"Alt","SHIFT":"Shift","META":"Command"}
    if not parts[:-1] or any(p not in aliases for p in parts[:-1]):
        raise ValueError("未知组合键 "+key)
    mods=[aliases[p] for p in parts[:-1] if aliases[p]]
    if "Shift" in mods and len(sym)==1:sym=sym.upper()
    return "<"+"-".join(mods+["KeyRelease" if when=="UP" else "KeyPress",sym])+">"


class InterfaceOptions:
    def __init__(self,viewer=None):
        self.v=viewer
        self.values={key:values[0] for key,values in CHOICES.items()}
        self.keys=DEFAULT_KEYS.copy()
        self.bound={}
        self.scripts={}
        if viewer:
            previous=viewer.preferences.interface
            if isinstance(previous,dict):
                for k,v in previous.get("preferences",{}).items():
                    if k in CHOICES and v in CHOICES[k]:self.values[k]=v
                for k,val in previous.get("keys",{}).items():
                    if isinstance(val,list) and len(val)==3 and val[2] in ACTIONS:
                        try:sequence(k,val[1])
                        except ValueError:continue
                        self.keys[k]=tuple(val)
            self.default_font=font.nametofont("TkDefaultFont",root=viewer.root)
            self.font_size=self.default_font.actual("size")

    def start(self):
        if self.v:
            for key in self.keys:self.bind(key)
            self.apply()

    def apply(self):
        if self.v:
            self.default_font.configure(size=self.font_size+{"small":0,"medium":1,"large":3}[self.values["gui_font"]])
            if hasattr(self.v,"data"):self.v.draw()

    def persist(self):
        if self.v:
            self.v.preferences.interface={"preferences":dict(self.values),"keys":dict(self.keys)}
            self.v.preferences.save()

    def bind(self,key):
        if not self.v:return
        for seq,id_ in self.bound.pop(key,[]):
            self.v.root.unbind(seq,id_)
        assigned=self.keys.get(key)
        script=self.scripts.get(key)
        if script is not None:
            when,fn=script
        elif assigned is not None:
            _,when,act=assigned
            fn=getattr(self.v,ACTIONS[act])
        else:return
        def run(event):
            if event.widget.winfo_class() in ("Text","Entry","TEntry","TCombobox","Spinbox"):
                return
            fn()
            return "break"
        seq=sequence(key,when)
        self.bound[key]=[(seq,self.v.root.bind(seq,run,add="+"))]

    def get(self,key):return key+" "+self.values[key]+"\n" if key in self.values else ""

    def set(self,option):
        key,sep,val=option.partition("=")
        if not sep or key not in CHOICES or val not in CHOICES[key]:
            raise ValueError("不支持的设置 "+option)
        self.values[key]=val
        self.apply()

    def save(self,path):
        with write_text_atomically(path) as fp:
            fp.write("# Waveform Studio\n")
            for key in self.values:fp.write(self.get(key))

    def load(self,path):
        changed={}
        unknown=0
        for n,line in enumerate(Path(path).read_text(encoding="utf-8-sig").splitlines(),1):
            if not line.strip() or line.lstrip().startswith("#"):continue
            parts=line.strip().split(None,1)
            if parts[0] not in CHOICES:
                unknown+=1
                continue
            if len(parts)!=2 or parts[1] not in CHOICES[parts[0]]:
                raise ValueError(f"第 {n} 行设置值无效")
            changed[parts[0]]=parts[1]
        self.values.update(changed)
        self.apply()
        return unknown

    def set_key(self,key,*actions):
        sequence(key)
        if len(actions)!=1:raise ValueError("需要一个 DOWN: 或 UP: 操作")
        when,sep,action=actions[0].partition(":")
        if not sep or when not in ("UP","DOWN") or action not in ACTIONS:
            raise ValueError("不支持的快捷键操作")
        self.keys[key]=("Waveform" if action not in ("menuLoadSession","menuSaveSession","menuToggleBrowser","menuRefreshWaveView","RBBarShowHide") else "General",when,action)
        self.bind(key)

    def key_text(self,key):
        if key not in self.keys:return ""
        scope,phase,action=self.keys[key]
        # The native text file uses aligned columns; whitespace-insensitive readers can share it.
        return f"SCOPE:{scope:<12} {key:<10} {phase}:{action:<32}\n"

    def save_keys(self,path):
        with write_text_atomically(path) as fp:
            for key in self.keys:fp.write(self.key_text(key))

    def load_keys(self,path):
        changed={}
        unknown=0
        for n,line in enumerate(Path(path).read_text(encoding="utf-8-sig").splitlines(),1):
            parts=line.split()
            if not parts or parts[0].startswith("#"):continue
            if len(parts)<3 or not parts[0].startswith("SCOPE:"):
                raise ValueError(f"第 {n} 行快捷键格式无效")
            mode,sep,action=parts[2].partition(":")
            if action not in ACTIONS or mode not in ("DOWN","UP"):
                unknown+=1
                continue
            sequence(parts[1],mode)
            changed[parts[1]]=(parts[0][6:],mode,action)
        self.keys.update(changed)
        for key in changed:self.bind(key)
        return unknown

    def dialog(self):
        win=tk.Toplevel(self.v.root)
        win.title("显示与操作设置")
        box=ttk.Frame(win,padding=10);box.pack(fill="both",expand=True)
        var={}
        for n,(key,valid) in enumerate(CHOICES.items()):
            ttk.Label(box,text=LABELS[key]).grid(row=n,column=0,sticky="w",padx=3)
            var[key]=tk.StringVar(win,self.values[key])
            ttk.Combobox(box,textvariable=var[key],values=valid,state="readonly",width=14).grid(row=n,column=1,sticky="w")
        status=tk.StringVar(win)
        def apply():
            try:
                for k,v in var.items():self.set(k+"="+v.get())
                self.persist()
                status.set("已保存显示设置")
            except (ValueError,OSError) as e:status.set(str(e))
        def transfer(keys,write):
            p=(filedialog.asksaveasfilename if write else filedialog.askopenfilename)(parent=win)
            if not p:return
            try:
                if write:
                    (self.save_keys if keys else self.save)(p)
                    status.set("已导出")
                else:
                    ignored=(self.load_keys if keys else self.load)(p)
                    for k,v in var.items():v.set(self.values[k])
                    self.persist()
                    status.set(f"已载入，未应用 {ignored} 条其他设置")
            except (OSError,ValueError) as e:status.set(str(e))
        bar=ttk.Frame(box)
        bar.grid(row=3,column=0,columnspan=2,pady=7)
        for name,cmd in (("应用",apply),("载入 spxrc…",lambda:transfer(False,False)),
                ("保存 spxrc…",lambda:transfer(False,True)),("载入键位…",lambda:transfer(True,False)),
                ("保存键位…",lambda:transfer(True,True))):
            ttk.Button(bar,text=name,command=cmd).pack(side="left")
        ttk.Label(box,textvariable=status).grid(row=4,column=0,columnspan=2,sticky="w")
        return win


def register(engine):
    opts=engine.viewer.options if engine.viewer else InterfaceOptions()
    for key,fn in (("get_preference",opts.get),("set_preference",opts.set),("save_preference",opts.save),
                   ("load_preference",lambda path:(opts.load(path),"")[1]),("set_keybinding",opts.set_key),
                   ("get_keybinding",opts.key_text),("save_keybinding",opts.save_keys),
                   ("load_keybinding",lambda path:(opts.load_keys(path),"")[1])):
        engine.register("sx_"+key,fn)
    if engine.viewer:
        def bind_script(key,command=None,*flags):
            if command is None:opts.scripts.pop(key,None)
            else:
                if set(flags)-{"-down","-up","-waveform","-common"}:
                    raise ValueError("不支持此按键选择范围")
                opts.scripts[key]=("UP" if "-up" in flags else "DOWN",lambda:engine.tk.eval(command))
            opts.bind(key)
        engine.register("sx_bindkey",bind_script)


def jump(viewer,forward):
    indices=viewer.highlighted or viewer.selected_indices()
    stamp=viewer.cursors[viewer.active_cursor.get()]
    start=stamp if stamp is not None else viewer.left if forward else viewer.right
    candidates=[]
    for i in indices:
        t=viewer.data.signals[i].time
        index=bisect_right(t,start) if forward else bisect_left(t,start)-1
        if 0<=index<len(t):candidates.append(t[index])
    if candidates:
        x=(min if forward else max)(candidates)
        viewer.cursors[viewer.active_cursor.get()]=x
        if not viewer.left<=x<=viewer.right:
            viewer.remember_range()
            if viewer.log_x.get() and x>0:
                span=viewer.right/viewer.left
                viewer.left,viewer.right=x/span**.5,x*span**.5
            else:
                viewer.log_x.set(False)
                span=(viewer.right-viewer.left)/2
                viewer.left,viewer.right=x-span,x+span
        viewer.draw()
