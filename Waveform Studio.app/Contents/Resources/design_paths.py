"""Hierarchical port mapping and passive paths in the elaborated SPICE netlist."""

from collections import defaultdict, deque


def label(path):
    return "/".join(path)


def ports(graph, scope):
    current = graph.scopes[scope]
    instance = graph.instances.get(scope)
    rows = []
    for index, pin in enumerate(current.cell.ports):
        _, physical = current.nets[pin.casefold()]
        parent = label((*scope[:-1], instance.nodes[index])) if instance is not None else ""
        rows.append((pin, parent, label(physical)))
    return tuple(rows)


def passive_path(graph, start, end):
    """Return the shortest R/L/C-only path as oriented (net, device, net) steps."""
    neighbors = defaultdict(list)
    for scope, content in graph.scopes.items():
        for device in content.cell.devices:
            if not device.name.upper().startswith(("R", "L", "C")) or not device.pins or len(device.nodes) != 2:
                continue
            first, second = (content.nets[node.casefold()][1] for node in device.nodes)
            ident = label((*scope, device.name))
            neighbors[first].append((second, ident))
            neighbors[second].append((first, ident))
    previous = {start: None}
    pending = deque([start])
    while pending and end not in previous:
        first = pending.popleft()
        for second, device in neighbors[first]:
            if second not in previous:
                previous[second] = first, device
                pending.append(second)
    if end not in previous:
        return ()
    steps = []
    cursor = end
    while cursor != start:
        first, device = previous[cursor]
        steps.append((label(first), device, label(cursor)))
        cursor = first
    return tuple(reversed(steps))


def open_paths(explorer):
    import tkinter as tk
    from tkinter import ttk

    graph = explorer.graph
    scope = explorer.path or ()
    win = tk.Toplevel(explorer.win)
    win.title("层级端口和无源连通路径")
    win.geometry("710x530")
    ttk.Label(win, text="层级端口").pack(anchor="w", padx=8, pady=(8, 0))
    table = explorer.tree(win, (("pin", "引脚", 120), ("parent", "父级网", 205), ("net", "展平网", 220)), False, 5)
    for row in ports(graph, scope):
        table.insert("", "end", values=row)
    options = {label(net): net for net in graph.nets}
    names = sorted(options, key=str.casefold)
    controls = ttk.Frame(win, padding=8)
    controls.pack(fill="x")
    first = ttk.Combobox(controls, values=names, state="readonly")
    second = ttk.Combobox(controls, values=names, state="readonly")
    first.pack(side="left", expand=True, fill="x", padx=(0, 4))
    second.pack(side="left", expand=True, fill="x", padx=(0, 4))
    local = explorer.current_local
    if local is not None and local.casefold() in graph.scopes[scope].nets:
        first.set(label(graph.scopes[scope].nets[local.casefold()][1]))
    elif names:
        first.set(names[0])
    if names:
        second.set(names[-1])
    status = tk.StringVar(win)
    ttk.Label(win, textvariable=status).pack(anchor="w", padx=8)
    trace = explorer.tree(win, (("from", "起点网", 165), ("device", "R / L / C 实例", 220),
                                ("to", "终点网", 165)), False, 6)

    def update():
        trace.delete(*trace.get_children())
        if not first.get() or not second.get():
            status.set("请选择两个网。")
            return
        if first.get() == second.get():
            status.set("两个端点属于同一个网。")
            return
        rows = passive_path(graph, options[first.get()], options[second.get()])
        for row in rows:
            trace.insert("", "end", values=row)
        status.set(f"{len(rows)} 个无源元件" if rows else "没有仅经过电阻、电感或电容的路径。")

    ttk.Button(controls, text="查找无源路径", command=update).pack(side="left")
    update()
    return win
