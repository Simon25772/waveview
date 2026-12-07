"""Signal hierarchy navigation and drag-to-plot gestures."""

import re
import sys
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk


ALL_SCOPES = "全部层级"


class SignalBrowser:
    def __init__(self, viewer, parent):
        self.viewer = v = viewer
        self.drag = None
        self.runs = None
        self.node_info = {}
        self.scope_nodes = []
        self.indexed_counts = []
        self.pinned_query = None
        self.march_id = None
        self.march_target = None
        split = ttk.Panedwindow(parent, orient="vertical")
        split.pack(fill="both", expand=True)
        hierarchy = ttk.Frame(split)
        split.add(hierarchy, weight=1)
        ttk.Label(hierarchy, text="数据集与设计层级").pack(anchor="w")
        self.tree = ttk.Treeview(hierarchy, show="tree", height=4, selectmode="browse")
        tree_scroll = ttk.Scrollbar(hierarchy, command=self.tree.yview)
        self.tree.configure(yscrollcommand=tree_scroll.set)
        self.tree.column("#0", width=185, minwidth=60)
        tree_scroll.pack(side="right", fill="y")
        self.tree.pack(fill="both", expand=True)
        self.tree.bind("<<TreeviewSelect>>", self.choose_scope)
        self.tree.bind("<<TreeviewOpen>>", self.expand_dataset)

        signals = ttk.Frame(split)
        split.add(signals, weight=3)
        ttk.Label(signals, text="查找信号（支持 * 和 ?）").pack(anchor="w", pady=(4, 0))
        search = ttk.Frame(signals)
        search.pack(fill="x")
        ttk.Entry(search, textvariable=v.query).pack(fill="x", side="left", expand=True)
        saved = ttk.Menubutton(search, text="筛选")
        self.saved_filters = tk.Menu(saved, tearoff=False, postcommand=self.populate_filters)
        saved.configure(menu=self.saved_filters)
        saved.pack(side="left")
        v.query.trace_add("write", lambda *_: v.filter_list())
        ttk.Checkbutton(signals, text="单击即绘图", variable=v.direct_plot,
                        command=self.change_mode).pack(anchor="w")
        self.hint = ttk.Label(signals)
        self.hint.pack(anchor="w")
        self.set_hint()
        container = ttk.Frame(signals)
        container.pack(fill="both", expand=True)
        v.list = tk.Listbox(container, selectmode="extended", width=28, height=4,
                            exportselection=False, activestyle="dotbox")
        scroll = ttk.Scrollbar(container, command=v.list.yview)
        v.list.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        v.list.pack(fill="both", expand=True)
        actions = ttk.Frame(signals)
        actions.pack(fill="x", pady=(3, 0))
        ttk.Button(actions, text="加入绘图", command=lambda: self.apply("add")).pack(side="left")
        ttk.Button(actions, text="移出绘图", command=lambda: self.apply("remove")).pack(side="left")

        self.menu = tk.Menu(v.list, tearoff=False)
        for label, action in (("加入绘图", "add"), ("移出绘图", "remove"), ("仅显示这些信号", "only")):
            self.menu.add_command(label=label, command=lambda op=action: self.apply(op))
        self.menu.add_separator()
        self.menu.add_command(label="将高亮信号加入跨文件对比", command=self.collect_highlighted)
        self.menu.add_command(label="收集文件组同名信号", command=lambda:self.collect_group(self.rows()))
        self.menu.add_command(label="复制完整信号名", command=self.copy_names)
        self.menu.add_command(label="切换高亮信号固定", command=self.pin_signals)
        self.menu.add_separator()
        self.menu.add_command(label="显示全部匹配信号", command=v.select_all)
        self.menu.add_command(label="清空绘图", command=v.select_none)
        v.list.bind("<<ListboxSelect>>", v.update_selection)
        v.list.bind("<ButtonPress-1>", self.press)
        v.list.bind("<B1-Motion>", self.motion)
        v.list.bind("<ButtonRelease-1>", self.release)
        v.list.bind("<Double-Button-1>", self.double_click)
        v.list.bind("<Return>", lambda e: self.apply("add"))
        v.list.bind("<BackSpace>", lambda e: self.apply("remove"))
        v.list.bind("<Delete>", lambda e: self.apply("remove"))
        v.list.bind("<Button-3>", self.popup)
        if sys.platform == "darwin":
            v.list.bind("<Button-2>", self.popup)
            v.list.bind("<Control-Button-1>", self.popup)

    def populate_filters(self):
        menu, viewer = self.saved_filters, self.viewer
        menu.delete(0, "end")
        menu.add_command(label="保存当前筛选…", command=self.save_filter)
        menu.add_command(label="取消跨文件固定" if self.pinned_query is not None else "跨文件固定筛选",
                         command=self.toggle_fixed_filter)
        for name, pattern in viewer.preferences.signal_filters.items():
            menu.add_command(label=name, command=lambda p=pattern: viewer.query.set(p))
        if viewer.preferences.signal_filters:
            menu.add_command(label="删除已保存筛选…", command=self.delete_filter)

    def save_filter(self):
        viewer = self.viewer
        query = viewer.query.get().strip()
        if not query:
            return
        name = simpledialog.askstring("保存信号筛选", "筛选名称", initialvalue=query, parent=viewer.root)
        if name and name.strip():
            self.store_filter(name.strip(), query)

    def delete_filter(self):
        viewer = self.viewer
        name = simpledialog.askstring("删除信号筛选", "已保存的筛选名称", parent=viewer.root)
        if name in viewer.preferences.signal_filters:
            self.store_filter(name, None)

    def store_filter(self, name, pattern):
        filters = self.viewer.preferences.signal_filters
        previous = filters.copy()
        if pattern is None:
            filters.pop(name, None)
        else:
            filters[name] = pattern
        try:
            self.viewer.preferences.save()
        except OSError as error:
            filters.clear()
            filters.update(previous)
            messagebox.showerror("信号筛选", str(error), parent=self.viewer.root)

    def save_siglist(self, path=None):
        from workspace_io import write_text_atomically

        v = self.viewer
        names = [v.data.signals[i].name for i in v.selected_indices()]
        if not names:
            return False
        path = path or filedialog.asksaveasfilename(parent=v.root, defaultextension=".sig",
                                                    filetypes=[("WaveView SigList", "*.sig*")])
        if not path:
            return False
        try:
            if any("\n" in name or "\r" in name for name in names):
                raise ValueError("信号列表不支持换行的信号名。")
            with write_text_atomically(path) as output:
                output.writelines(f"signal = {name}\n" for name in names)
        except (OSError, ValueError) as error:
            messagebox.showerror("保存信号列表", str(error), parent=v.root)
            return False
        return True

    def open_siglist(self, path=None):
        v = self.viewer
        path = path or filedialog.askopenfilename(parent=v.root, filetypes=[
            ("WaveView SigList", "*.sig*"), ("所有文件", "*")])
        if not path:
            return False
        try:
            lines = Path(path).read_text(encoding="utf-8-sig").splitlines()
            names = [match[1].strip() for line in lines
                     if (match := re.fullmatch(r"\s*signal\s*=\s*(.+?)\s*", line, re.I))]
        except (OSError, ValueError) as error:
            messagebox.showerror("打开信号列表", str(error), parent=v.root)
            return False
        lookup = {}
        for index, signal in enumerate(v.data.signals):
            for alias in {signal.name, getattr(signal, "native_name", signal.name)}:
                lookup.setdefault(alias, set()).add(index)
        selected = []
        for name in names:
            candidates = lookup.get(name, ())
            if len(candidates) == 1:
                selected.append(next(iter(candidates)))
        if not selected:
            v.status.configure(text="信号列表没有可在当前数据集中唯一定位的信号。")
            return False
        v.plot_order = list(dict.fromkeys(selected))
        v.selected = set(v.plot_order)
        v.highlighted = set(v.selected)
        self.mirror_group(v.plot_order, "only")
        v.filter_list()
        v.draw()
        v.status.configure(text=f"加载 {len(v.plot_order)} 项 · 缺失或重名 {len(names) - len(selected)} 项")
        return True

    def toggle_fixed_filter(self):
        self.pinned_query = self.viewer.query.get() if self.pinned_query is None else None
        self.set_hint()

    def pins(self):
        view = self.viewer.runs[self.viewer.current][2] or {}
        names = view.get("pinned_signals")
        return {name for name in names if isinstance(name, str)} if isinstance(names, list) else set()

    def pin_signals(self):
        viewer = self.viewer
        chosen = {viewer.data.signals[index].name for index in self.rows()}
        if chosen:
            viewer.capture()
            view = viewer.runs[viewer.current][2]
            prior = self.pins()
            view["pinned_signals"] = sorted(prior - chosen if chosen <= prior else prior | chosen)
            viewer.filter_list()

    def set_file_group(self, indices, label):
        v = self.viewer
        v.capture()
        for run in indices:
            if v.runs[run][2] is None:
                dataset = v.runs[run][1]
                left, right = v.default_range(dataset)
                v.runs[run][2] = dict(left=left, right=right, cursors=[None, None],
                                      selected=list(range(min(4, len(dataset.signals)))))
            state = v.runs[run][2]
            if label:
                state["file_group"] = label
            else:
                state.pop("file_group", None)

    def group_dialog(self):
        v = self.viewer
        win = tk.Toplevel(v.root)
        win.title("波形文件分组")
        win.geometry("650x360")
        items = tk.Listbox(win, selectmode="extended", exportselection=False)
        items.pack(fill="both", expand=True, padx=8, pady=8)
        label = tk.StringVar(win)
        bar = ttk.Frame(win, padding=6)
        bar.pack(fill="x")
        ttk.Entry(bar, textvariable=label).pack(side="left", fill="x", expand=True)

        def refresh(selected=()):
            items.delete(0, "end")
            for name, _, state in v.runs:
                group = (state or {}).get("file_group")
                items.insert("end", f"[{group}] {name}" if group else name)
            for index in selected:
                items.selection_set(index)

        def change(ungroup=False):
            selected = items.curselection()
            if selected and (ungroup or label.get().strip()):
                self.set_file_group(selected, "" if ungroup else label.get().strip())
                refresh(selected)

        ttk.Button(bar, text="编入组", command=change).pack(side="left", padx=3)
        ttk.Button(bar, text="移出组", command=lambda:change(True)).pack(side="left")
        refresh((v.current,) if v.current is not None else ())
        return win

    def collect_group(self, indices=None):
        v = self.viewer
        state = v.runs[v.current][2] or {}
        group = state.get("file_group")
        if not group:
            return 0
        wanted = {v.data.signals[i].name for i in (v.selected_indices() if indices is None else indices)}
        existing = set(v.basket)
        added = 0
        for run, (_, dataset, view) in enumerate(v.runs):
            if (view or {}).get("file_group") != group:
                continue
            for index, signal in enumerate(dataset.signals):
                pair = (run, index)
                if signal.name in wanted and pair not in existing:
                    v.basket.append(pair)
                    added += 1
        v.compare_button.configure(text=f"查看对比集合 ({len(v.basket)})")
        return added

    def mirror_group(self, indices, action="add"):
        v = self.viewer
        if v.current is None:
            return
        group = (v.runs[v.current][2] or {}).get("file_group")
        if not group:
            return
        wanted = {v.data.signals[index].name for index in indices}
        for run, (_, dataset, state) in enumerate(v.runs):
            if run == v.current or (state or {}).get("file_group") != group:
                continue
            found = [index for index, signal in enumerate(dataset.signals) if signal.name in wanted]
            shown = state["selected"]
            if action == "only":
                state["selected"] = found
            elif action == "remove":
                remove = set(found)
                state["selected"] = [index for index in shown if index not in remove]
            else:
                state["selected"] = list(dict.fromkeys((*shown, *found)))

    def marching_dialog(self):
        v = self.viewer
        win = tk.Toplevel(v.root)
        win.title("跟踪更新波形")
        row = ttk.Frame(win, padding=10)
        row.pack(fill="x")
        every = tk.StringVar(win, "2")
        trials = tk.StringVar(win, "10")
        for label, value in (("检查间隔 (秒)", every), ("停止前的无更新次数", trials)):
            ttk.Label(row, text=label).pack(side="left")
            ttk.Entry(row, textvariable=value, width=8).pack(side="left", padx=4)

        def start():
            try:
                self.start_marching(float(every.get()), int(trials.get()))
            except (ValueError, OSError) as exc:
                messagebox.showerror(win.title(), str(exc), parent=win)
            else:
                win.destroy()

        ttk.Button(row, text="开始", command=start).pack(side="left", padx=4)
        ttk.Button(row, text="停止", command=lambda: (self.stop_marching(), win.destroy())).pack(side="left")
        return win

    def start_marching(self, seconds, retry_limit):
        v = self.viewer
        if v.current is None or not 0.1 <= seconds <= 3600 or not 1 <= retry_limit <= 10000:
            raise ValueError("检查间隔须在 0.1–3600 秒之间，次数须在 1–10000 之间。")
        run = v.current
        state = v.runs[run][2] or {}
        source = state.get("source_path")
        if not source or state.get("vendor_source"):
            raise ValueError("请先打开可在本地读取的波形文件。")
        source = Path(source)

        def signature():
            stat = source.stat()
            return stat.st_ino, stat.st_size, stat.st_mtime_ns

        previous = signature()
        self.stop_marching(announce=False)
        self.march_target = (v.runs, run, source)
        wait = int(seconds * 1000)
        failures = 0

        def tick():
            nonlocal previous, failures
            self.march_id = None
            if self.march_target is None or self.march_target[0] is not v.runs:
                self.stop_marching()
                return
            try:
                current = signature()
                updated = previous != current and v.reload_current(run, quiet=True)
            except OSError:
                updated = False
            if updated:
                previous = current
                failures = 0
                v.status.configure(text=f"已跟踪更新 · {source.name}")
            elif (failures := failures + 1) >= retry_limit:
                self.stop_marching()
                return
            self.march_id = v.root.after(wait, tick)

        v.status.configure(text=f"正在跟踪 · {source.name}")
        self.march_id = v.root.after(wait, tick)

    def stop_marching(self, *, announce=True):
        v = self.viewer
        if self.march_id is not None:
            v.root.after_cancel(self.march_id)
        if announce and self.march_target is not None:
            v.status.configure(text=f"已停止跟踪 · {self.march_target[2].name}")
        self.march_id = self.march_target = None

    def set_hint(self):
        text = "● 已绘图" if self.viewer.direct_plot.get() else "双击或拖到波形区加入 · ● 已绘图"
        self.hint.configure(text=text + (" · 筛选已固定" if self.pinned_query is not None else ""))

    def change_mode(self):
        v = self.viewer
        self.set_hint()
        if v.direct_plot.get():
            v.highlighted = set(v.selected)
        v.filter_list()

    def sync_datasets(self):
        v = self.viewer
        if self.runs is not v.runs:
            # Opening a saved session replaces the entire run list.
            self.tree.delete(*self.tree.get_children(""))
            self.runs = v.runs
            self.node_info.clear()
            self.scope_nodes.clear()
            self.indexed_counts.clear()
        for i in range(len(self.scope_nodes), len(v.runs)):
            name = v.runs[i][0]
            root = self.tree.insert("", "end", text=f"{i+1} · {name}")
            self.node_info[root] = (i, ALL_SCOPES)
            self.scope_nodes.append({"": root})
            self.indexed_counts.append(0)
            self.tree.insert(root, "end", text="")  # Expose the disclosure arrow before indexing.

    def index_scopes(self, run):
        signals = self.runs[run][1].signals
        count = self.indexed_counts[run]
        if count == len(signals):
            return
        nodes = self.scope_nodes[run]
        if count == 0:
            self.tree.delete(*self.tree.get_children(nodes[""]))
        paths = {}
        for i in range(count, len(signals)):
            name = signals[i].name
            parent = ""
            for match in re.finditer(r"[^./]+(?=[./])", name):
                path = name[:match.end()]
                if path not in nodes:
                    paths[path] = (parent, match.group())
                parent = path
        for path in sorted(paths):
            parent, label = paths[path]
            node = self.tree.insert(nodes[parent], "end", text=label)
            self.node_info[node] = (run, path)
            nodes[path] = node
        self.indexed_counts[run] = len(signals)

    def expand_dataset(self, event=None):
        node = self.tree.focus()
        if node in self.node_info:
            run, scope = self.node_info[node]
            if scope == ALL_SCOPES:
                self.index_scopes(run)

    def rebuild_tree(self, selected):
        self.sync_datasets()
        run = self.viewer.current
        first_visit = self.indexed_counts[run] == 0
        self.index_scopes(run)
        nodes = self.scope_nodes[run]
        root = nodes[""]
        node = nodes.get(selected, root)
        if first_visit:
            self.tree.item(root, open=True)
        self.viewer.scope.set(self.node_info[node][1])
        if self.tree.selection() != (node,):
            self.tree.selection_set(node)
        self.tree.focus(node)
        self.tree.see(node)

    def choose_scope(self, event=None):
        selection = self.tree.selection()
        if not selection or selection[0] not in self.node_info:
            return
        run, scope = self.node_info[selection[0]]
        v = self.viewer
        if run != v.current:
            v.switch(run, scope_override=scope)
        elif v.scope.get() != scope:
            v.scope.set(scope)
            v.filter_list()

    def rows(self):
        v = self.viewer
        return [v.row_indices[row] for row in v.list.curselection() if row < len(v.row_indices)]

    def apply(self, action):
        v = self.viewer
        chosen = self.rows()
        if not chosen:
            return "break"
        if action == "only":
            v.selected = set(chosen)
            v.plot_order = chosen.copy()
        elif action == "add":
            v.selected.update(chosen)
        else:
            v.selected.difference_update(chosen)
        self.mirror_group(chosen, action)
        if v.direct_plot.get():
            v.highlighted = set(v.selected)
        v.filter_list()
        v.draw()
        return "break"

    def collect_highlighted(self):
        self.viewer.collect_indices(self.rows())

    def copy_names(self):
        names = [self.viewer.data.signals[i].name for i in self.rows()]
        if names:
            self.viewer.root.clipboard_clear()
            self.viewer.root.clipboard_append("\n".join(names))

    def row_at(self, event):
        widget = self.viewer.list
        row = widget.nearest(event.y)
        box = widget.bbox(row)
        if box and box[1] <= event.y <= box[1] + box[3]:
            return row
        return None

    def select_one(self, row):
        widget = self.viewer.list
        widget.selection_clear(0, "end")
        widget.selection_set(row)
        widget.selection_anchor(row)
        widget.activate(row)
        self.viewer.update_selection()

    def press(self, event):
        v = self.viewer
        row = self.row_at(event)
        if row is None or v.direct_plot.get():
            return
        # A press on an existing multiselection should keep the group available
        # for dragging. A plain click resolves to one item on release.
        existing = row in v.list.curselection() and len(v.list.curselection()) > 1
        preserve = existing and not event.state & 0x1f
        self.drag = [event.x_root, event.y_root, row, preserve, False]
        if preserve:
            v.list.focus_set()
            return "break"

    def motion(self, event):
        if self.drag is None:
            return
        x, y = self.drag[:2]
        if max(abs(x - event.x_root), abs(y - event.y_root)) >= 5:
            self.drag[4] = True
            self.viewer.list.configure(cursor="plus")
        return "break"

    def release(self, event):
        if self.drag is None:
            return
        _, _, row, preserve, moved = self.drag
        self.drag = None
        v = self.viewer
        v.list.configure(cursor="")
        if moved:
            c = v.canvas
            x = event.x_root - c.winfo_rootx()
            y = event.y_root - c.winfo_rooty()
            if 0 <= x < c.winfo_width() and 0 <= y < c.winfo_height():
                v.drop_signals(self.rows(), c.canvasy(y))
        elif preserve:
            self.select_one(row)
        # Tk's listbox class release cancels any outstanding autoscroll.
        return None

    def double_click(self, event):
        row = self.row_at(event)
        if row is not None:
            self.drag = None
            if row not in self.viewer.list.curselection():
                self.select_one(row)
            self.apply("add")
        return "break"

    def popup(self, event):
        row = self.row_at(event)
        if row is None:
            return "break"
        if row not in self.viewer.list.curselection():
            self.select_one(row)
        try:
            self.menu.tk_popup(event.x_root, event.y_root)
        finally:
            self.menu.grab_release()
        return "break"
