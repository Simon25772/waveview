"""Persist local file history and configurable desktop accelerators."""
import json
import os
from pathlib import Path
import re
import sys
import tkinter as tk
from tkinter import messagebox, ttk
from workspace_io import write_text_atomically

ACTIONS = {
    "打开波形": ("open", "Command-o"), "保存会话": ("save_session", "Command-s"),
    "撤销缩放": ("undo_zoom", "Command-z"), "重做缩放": ("redo_zoom","Command-Shift-Z"), "重新载入数据": ("reload_current", "Command-r"),
    "适合窗口": ("fit","F"), "波形分析": ("analysis","Command-m"),
    "叠加对比": ("compare",""), "清除游标": ("clear",""),
}
KEY = re.compile(r"(?:(?:Command|Control|Shift|Alt)-)*(?:[a-zA-Z0-9]|F(?:[1-9]|1[0-9]|2[0-4]))$")


class Preferences:
    def __init__(self, viewer):
        self.viewer = viewer
        default_dir=(Path.home()/"Library/Application Support/Waveform Studio" if sys.platform=="darwin"
                     else Path(os.environ.get("XDG_CONFIG_HOME",Path.home()/".config"))/"waveform-studio")
        self.path = Path(os.environ.get("WAVEFORM_STUDIO_PREFS", default_dir/"preferences.json"))
        try:
            settings = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(settings,dict):
                settings = {}
        except (OSError, ValueError):
            settings = {}
        self.interface=settings.get("interface",{})
        def string_map(key):
            value = settings.get(key)
            return {k: v for k, v in value.items() if isinstance(v, str)} if isinstance(value, dict) else {}

        self.bookmarks = string_map("bookmarks")
        self.signal_filters = string_map("signal_filters")
        self.file_filters = string_map("file_filters")
        recent = settings.get("recent")
        self.recent = [p for p in recent if isinstance(p,str)][:15] if isinstance(recent,list) else []
        custom = settings.get("bindings")
        self.bindings = {}
        for name, (_, default) in ACTIONS.items():
            if sys.platform!="darwin":default=default.replace("Command-","Control-")
            key = custom.get(name,default) if isinstance(custom,dict) else default
            self.bindings[name] = key if isinstance(key,str) and (not key or KEY.fullmatch(key)) else default
        self.bound = {}
        self.menu = None

    def save(self):
        self.path.parent.mkdir(parents=True,exist_ok=True)
        with write_text_atomically(self.path) as stream:
            json.dump({"recent":self.recent,"bindings":self.bindings,"interface":self.interface,
                       "bookmarks":self.bookmarks,"signal_filters":self.signal_filters,
                       "file_filters":self.file_filters}, stream, ensure_ascii=False)

    def edit_file_filters(self):
        window = tk.Toplevel(self.viewer.root)
        window.title("打开对话框的文件类型")
        frame = ttk.Frame(window, padding=12)
        frame.pack(fill="both", expand=True)
        ttk.Label(frame, text="每行填写一组名称和扩展名，例如  仿真结果 = *.tr0 *.ac0").pack(anchor="w")
        editor = tk.Text(frame, width=58, height=9, wrap="none")
        editor.pack(fill="both", expand=True, pady=8)
        editor.insert("1.0", "\n".join(f"{name} = {value}" for name, value in self.file_filters.items()))
        status = ttk.Label(frame)
        status.pack(anchor="w")
        def apply():
            updated = {}
            for i, line in enumerate(editor.get("1.0", "end-1c").splitlines(), 1):
                if not line.strip():
                    continue
                name, sep, value = line.partition("=")
                name, patterns = name.strip(), value.split()
                if not sep or not name or name in updated or not patterns or any(
                        not re.fullmatch(r'\*\.[\w.+?*-]+', p) for p in patterns):
                    status.configure(text=f"请检查第 {i} 行的组名及扩展名")
                    return
                updated[name] = " ".join(patterns)
            previous, self.file_filters = self.file_filters, updated
            try:
                self.save()
            except OSError as exc:
                self.file_filters = previous
                status.configure(text=str(exc))
                return
            window.destroy()
        ttk.Button(frame, text="保存", command=apply).pack(anchor="e")
        return window

    def record(self, path):
        name = str(Path(path).resolve())
        self.recent = [name,*[p for p in self.recent if p!=name]][:15]
        self.refresh_menu()
        try:
            self.save()
        except OSError:
            pass  # A read-only preferences directory does not invalidate an import.

    def refresh_menu(self):
        if self.menu is None:
            return
        self.menu.delete(0,"end")
        for path in self.recent:
            self.menu.add_command(label=path, command=lambda p=path:self.viewer.open_path(p))
        if not self.recent:
            self.menu.add_command(label="暂无记录",state="disabled")

    def manage_bookmarks(self):
        from tkinter import filedialog, simpledialog

        viewer = self.viewer
        window = tk.Toplevel(viewer.root)
        window.title("波形文件书签")
        window.geometry("660x320")
        bar = ttk.Frame(window, padding=6)
        bar.pack(fill="x")
        items = ttk.Treeview(window, columns=("name", "path"), show="headings", selectmode="browse")
        items.heading("name", text="名称")
        items.column("name", width=150)
        items.heading("path", text="文件")
        items.pack(fill="both", expand=True, padx=6, pady=6)

        def refresh():
            items.delete(*items.get_children())
            for index, (label, path) in enumerate(self.bookmarks.items()):
                items.insert("", "end", iid=str(index), values=(label, path))

        def row():
            return items.item(items.selection()[0], "values") if items.selection() else None

        def store(name, path):
            previous = self.bookmarks.copy()
            if path is None:
                self.bookmarks.pop(name, None)
            else:
                self.bookmarks[name] = path
            try:
                self.save()
            except OSError as exc:
                self.bookmarks = previous
                messagebox.showerror(window.title(), str(exc), parent=window)
            refresh()

        def add(current=False):
            path = ""
            if current and viewer.current is not None:
                path = (viewer.runs[viewer.current][2] or {}).get("source_path", "")
            if not current:
                path = filedialog.askopenfilename(parent=window)
            if not path:
                return
            name = simpledialog.askstring(window.title(), "书签名称", initialvalue=Path(path).name, parent=window)
            if name and name.strip():
                store(name.strip(), str(Path(path).resolve()))

        def open_chosen(_=None):
            if item := row():
                viewer.open_path(item[1])

        def remove():
            if item := row():
                store(item[0], None)

        for label, callback in (("收藏当前文件", lambda:add(True)), ("添加文件…", add), ("打开", open_chosen), ("删除", remove)):
            ttk.Button(bar, text=label, command=callback).pack(side="left", padx=3)
        items.bind("<Double-Button-1>", open_chosen)
        refresh()
        return window

    def bind(self):
        root = self.viewer.root
        for sequence, handle in self.bound.items():
            root.unbind(sequence,handle)
        self.bound.clear()
        for name,key in self.bindings.items():
            if not key:
                continue
            def trigger(event, method=ACTIONS[name][0], key=key):
                if "-" not in key and event.widget.winfo_class() in ("Text","Entry","TEntry","TCombobox"):
                    return
                getattr(self.viewer,method)()
                return "break"
            sequence = "<"+key+">"
            self.bound[sequence] = root.bind(sequence,trigger,add="+")

    def edit(self):
        win = tk.Toplevel(self.viewer.root)
        win.title("快捷键")
        frame=ttk.Frame(win,padding=12)
        frame.pack(fill="both",expand=True)
        ttk.Label(frame,text="例如 Command-o、Shift-F5 或 F6。留空表示解除绑定。").grid(
            row=0,column=0,columnspan=2,sticky="w",pady=5)
        values={}
        for i,(name,key) in enumerate(self.bindings.items(),1):
            ttk.Label(frame,text=name).grid(row=i,column=0,sticky="w",padx=(0,15),pady=2)
            values[name]=tk.StringVar(win,key)
            ttk.Entry(frame,textvariable=values[name]).grid(row=i,column=1,sticky="ew")
        def apply():
            proposed={n:v.get().strip() for n,v in values.items()}
            assigned=[key for key in proposed.values() if key]
            if len(set(assigned)) != len(assigned) or not all(KEY.fullmatch(key) for key in assigned):
                messagebox.showerror("快捷键无效","请使用不同的有效组合键。",parent=win)
                return
            old=self.bindings
            self.bindings=proposed
            try:
                self.bind()
                self.save()
            except (tk.TclError,OSError) as exc:
                self.bindings=old
                self.bind()
                messagebox.showerror("无法保存快捷键",str(exc),parent=win)
                return
            win.destroy()
        ttk.Button(frame,text="应用",command=apply).grid(row=len(values)+1,column=1,sticky="e",pady=6)


def import_table(viewer):
    from tkinter import filedialog
    path=filedialog.askopenfilename(parent=viewer.root,filetypes=[("文本数据表",("*.txt","*.dat","*.prn","*.tbl","*.csv")),("所有文件","*")])
    if not path:
        return
    win=tk.Toplevel(viewer.root)
    win.title("导入文本数据 · "+Path(path).name)
    frame=ttk.Frame(win,padding=12)
    frame.pack(fill="both",expand=True)
    mode=tk.StringVar(win,"自动")
    ttk.Label(frame,text="横轴来源").grid(row=0,column=0,sticky="w")
    ttk.Combobox(frame,textvariable=mode,values=("自动","指定列","按行生成"),state="readonly").grid(row=0,column=1)
    fields={}
    for n,(key,label,default) in enumerate((("column","横轴列号（从 1 起）","1"),("start","生成横轴起点","0"),
                                            ("step","生成横轴步长","1"),("unit","横轴单位","")),1):
        ttk.Label(frame,text=label).grid(row=n,column=0,sticky="w")
        fields[key]=tk.StringVar(win,default)
        ttk.Entry(frame,textvariable=fields[key]).grid(row=n,column=1,sticky="ew")
    status=tk.StringVar(win)
    def apply():
        try:
            params={"unit":fields["unit"].get() or None}
            if mode.get()=="按行生成":
                params.update(x_column=False,start=float(fields["start"].get()),step=float(fields["step"].get()))
            elif mode.get()=="指定列":
                params["x_column"]=int(fields["column"].get())-1
            if viewer.open_path(path,text_options=params):
                win.destroy()
        except ValueError as exc:
            status.set(str(exc))
    ttk.Button(frame,text="导入",command=apply).grid(row=5,column=1,sticky="e",pady=6)
    ttk.Label(frame,textvariable=status).grid(row=6,column=0,columnspan=2)
    return win
