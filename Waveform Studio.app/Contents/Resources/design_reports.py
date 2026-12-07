"""Reports over elaborated SPICE declarations and connected passive components."""
import csv
from pathlib import Path

from design_rc import extract
from flat_spice import environments
from hspice_measure import scalar
from workspace_io import write_text_atomically


def net_parasitics(graph, net):
    """Report resolved R/C branches terminating on this physical net."""
    branches, _, _ = extract(graph)
    return tuple((part.name, part.kind, "/".join(part.b if part.a == net else part.a), part.value, part.source)
                 for part in branches if net in (part.a, part.b))


def parameter_rows(graph, scope, *, mos_only=False, net=None):
    values = environments(graph)
    for path, content in graph.scopes.items():
        if net is None and path[:len(scope)] != scope:
            continue
        if not mos_only and net is None:
            origin = graph.instances[path].source if path else ""
            for name, expression in content.cell.parameters.items():
                yield "/".join(path) or graph.top, name, expression, values[path].get(name, ""), origin
        for device in content.cell.devices:
            kind = device.master
            if not device.pins or (mos_only and kind != "M"):
                continue
            if net is not None and not any(content.nets[node.casefold()][1] == net for node in device.nodes):
                continue
            expressions = dict(device.parameters)
            if device.expression:
                expressions[kind.casefold()] = device.expression
            if mos_only:
                expressions = {key: expressions.get(key, "1" if key == "m" else "") for key in ("w", "l", "m", "nf")
                               if key != "nf" or key in expressions}
            for name, expression in expressions.items():
                try:
                    resolved = scalar(expression, values[path])
                except (ValueError, ArithmeticError):
                    resolved = ""
                yield "/".join((*path, device.name)), name, expression, resolved, device.source


def open_report(explorer, mode="parameters"):
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk

    graph = explorer.graph
    scope = explorer.path or ()
    local = explorer.current_local
    net = graph.scopes[scope].nets[local][1] if local is not None else None
    if mode == "rc" and net is None:
        explorer.message.set("先选择一个网，再查看连接的电阻与电容。")
        return
    if mode == "rc":
        rows = net_parasitics(graph, net)
        columns = (("元件", 180), ("类型", 85), ("对端网", 140), ("数值 (Ω/F)", 130), ("来源", 145))
        title = "所选网的 R/C 支路"
    else:
        rows = tuple(parameter_rows(graph, scope, mos_only=mode == "wl", net=net if mode == "wl" else None))
        columns = (("作用域或元件", 180), ("参数", 85), ("网表表达式", 140), ("求值结果", 130), ("来源", 145))
        title = "MOS W/L 报告" if mode == "wl" else "设计参数报告"
    window = tk.Toplevel(explorer.win)
    window.title(title)
    window.geometry("800x540")
    bar = ttk.Frame(window, padding=8)
    bar.pack(fill="x")
    query = tk.StringVar(window)
    ttk.Entry(bar, textvariable=query, width=25).pack(side="left")
    table = explorer.tree(window, tuple((str(i), label, width) for i, (label, width) in enumerate(columns)), False)
    count = tk.StringVar(window)
    ttk.Label(bar, textvariable=count).pack(side="left", padx=5)

    def refresh(*_):
        matches = [index for index, row in enumerate(rows)
                   if query.get().casefold() in " ".join(map(str, row)).casefold()]
        table.delete(*table.get_children())
        for index in matches:
            table.insert("", "end", iid=str(index), values=rows[index])
        count.set(f"{len(matches)} / {len(rows)}")

    def save():
        filename = filedialog.asksaveasfilename(parent=window, defaultextension=".csv", filetypes=[("CSV", "*.csv")])
        if filename:
            try:
                with write_text_atomically(filename) as output:
                    writer = csv.writer(output)
                    writer.writerow([label for label, _ in columns])
                    writer.writerows(rows[int(i)] for i in table.get_children())
            except OSError as error:
                messagebox.showerror(title, str(error), parent=window)

    def show_source(_):
        if table.selection():
            source = rows[int(table.selection()[0])][-1]
            filename, _, number = source.rpartition(":")
            candidates = graph.source_files.get(Path(filename).name, [])
            if len(candidates) == 1 and number.isdigit():
                from current_debug import source_view

                source_view(explorer, location=(candidates[0], int(number)))

    ttk.Button(bar, text="导出显示项…", command=save).pack(side="right")
    table.bind("<Double-Button-1>", show_source)
    query.trace_add("write", refresh)
    refresh()
    return window
