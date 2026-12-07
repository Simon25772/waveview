"""WaveView-style numeric bus value / mnemonic files."""
from pathlib import Path
import re
import tkinter as tk
from tkinter import filedialog,ttk
from workspace_io import write_text_atomically


def parse(text):
    result={}
    for n,line in enumerate(text.splitlines(),1):
        line=line.strip()
        if not line or line.startswith("#"):
            continue
        parts=line.split(None,1)
        if len(parts)!=2:
            raise ValueError(f"第 {n} 行需填写数值和名称")
        code,label=parts
        code=code.lower().replace("_","")
        match=re.fullmatch(r"(?:\d*)'([bdho])([a-f\d]+)",code)
        try:
            if match:
                val=int(match[2],{"b":2,"d":10,"h":16,"o":8}[match[1]])
            else:
                val=int(code,0) if code.startswith(("0x","0b","0o")) else int(code,10)
        except ValueError as e:
            raise ValueError(f"第 {n} 行总线数值无效") from e
        if val<0 or str(val) in result:
            raise ValueError(f"第 {n} 行出现重复或负数映射")
        result[str(val)]=label.strip()
    return result


def render(value,mode,mapping=None):
    if not value or any(c not in "01" for c in value):
        return value
    number=int(value,2)
    if mode=="助记符":
        return (mapping or {}).get(str(number),value)
    if mode=="八进制": return oct(number)
    if mode=="十六进制": return hex(number)
    if mode=="无符号十进制": return str(number)
    if mode=="有符号十进制":
        return str(number-(1<<len(value)) if value[0]=="1" else number)
    return value


def edit(viewer):
    run=viewer.runs[viewer.current]
    buses=[s.name for s in run[1].signals if s.kind=="bus"]
    win=tk.Toplevel(viewer.root)
    win.title("总线助记符")
    box=ttk.Frame(win,padding=10)
    box.pack(fill="both",expand=True)
    if not buses:
        ttk.Label(box,text="当前数据集没有多位总线。").pack()
        return win
    which=ttk.Combobox(box,values=buses,state="readonly")
    which.current(0)
    which.pack(fill="x")
    ttk.Label(box,text="每行填写一个码值和显示名称，支持十进制、0x、'h 和 'b。").pack(anchor="w",pady=4)
    editor=tk.Text(box,height=12,width=51,undo=True)
    editor.pack(fill="both",expand=True)
    status=tk.StringVar(win)
    viewer.capture()
    mapping=run[2].setdefault("bus_mapping",{})
    def refresh(event=None):
        editor.delete("1.0","end")
        for value,label in mapping.get(which.get(),{}).items():
            editor.insert("end",f"{value} {label}\n")
    def text(): return editor.get("1.0","end-1c")
    def apply():
        try:
            mapping[which.get()]=parse(text())
            run[2]["radix"]="助记符"
            if viewer.runs[viewer.current] is run:
                viewer.radix.set("助记符")
                viewer.draw()
            status.set("已应用")
        except ValueError as e: status.set(str(e))
    def load():
        p=filedialog.askopenfilename(parent=win,filetypes=[("映射表",("*.map","*.txt")),("所有文件","*")])
        if p:
            try:
                content=Path(p).read_text(encoding="utf-8-sig")
                parse(content)
                editor.delete("1.0","end")
                editor.insert("end",content)
            except (OSError,ValueError) as e: status.set(str(e))
    def save():
        p=filedialog.asksaveasfilename(parent=win,defaultextension=".map",filetypes=[("映射表","*.map")])
        if p:
            try:
                parse(text())
                with write_text_atomically(p) as stream:
                    stream.write(text()+"\n")
            except (OSError,ValueError) as e: status.set(str(e))
    buttons=ttk.Frame(box)
    buttons.pack(fill="x",pady=5)
    for label,fn in (("应用",apply),("读取映射文件",load),("保存映射文件",save)):
        ttk.Button(buttons,text=label,command=fn).pack(side="left",padx=2)
    ttk.Label(box,textvariable=status).pack(anchor="w")
    which.bind("<<ComboboxSelected>>",refresh)
    refresh()
    return win
