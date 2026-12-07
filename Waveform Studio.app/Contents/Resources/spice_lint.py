"""Structured SPICELint and simulator diagnostics, with optional licensed execution."""
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
import csv
import re
import subprocess
from tempfile import TemporaryDirectory

from workspace_io import write_text_atomically


@dataclass(frozen=True)
class Finding:
    severity: str
    code: str
    source: str
    line: int
    object: str
    message: str


_LINT = re.compile(r"^\s*(ERROR|WARNING|INFO)\s*\[([A-Z0-9]+)\]:\s*\[(.+):(\d+)\]\s*(?:\{([^}]+)\}\s*)?(.*)$")
_HSPICE = re.compile(r"^\s*\*\*(warning|error|fatal)\*\*\s*(?:\((.+):(\d+)\)\s*)?(.*)$", re.I)
_SPECTRE = re.compile(r"^\s*(ERROR|WARNING|NOTICE)\s*\(([^)]+)\):\s*(.*)$", re.I)
_SPECTRE_LOCATION = re.compile(r'^"([^"]+)"\s+(\d+):?\s*(.*)$')
_HSPICE_OBJECT = re.compile(r'\b(?:element|instance|node)\s+["\']([^"\']+)["\']', re.I)
_SPECTRE_OBJECT = re.compile(r"\b(?:element|instance|node)\s+`([^`']+)'", re.I)


def read_lint_report(path):
    """Read a generated SPICELint report, HSPICE listing or Spectre diagnostic log."""
    findings = []
    spectre_state = None
    with open(path, encoding="utf-8-sig", errors="replace") as stream:
        for text in stream:
            if match := _LINT.match(text):
                severity, code, source, line, metadata, message = match.groups()
                target = ""
                if metadata:
                    key, _, value = metadata.partition("=")
                    if key in ("scope_device", "scope_signal"):
                        target = value.strip()
                findings.append(Finding(severity, code, source, int(line), target, message.strip()))
            elif match := _HSPICE.match(text):
                severity, source, line, message = match.groups()
                target = _HSPICE_OBJECT.search(message)
                findings.append(Finding(severity.upper(), "HSPICE", source or "", int(line or 0),
                                        target[1] if target else "", message.strip()))
            elif match := _SPECTRE.match(text):
                severity, code, message = match.groups()
                location = _SPECTRE_LOCATION.match(message)
                source, line, message = location.groups() if location else ("", "0", message)
                target = _SPECTRE_OBJECT.search(message)
                findings.append(Finding(severity.upper(), code, source, int(line), target[1] if target else "",
                                        message.strip()))
                spectre_state = len(findings) - 1 if location is None else None
            elif spectre_state is not None:
                if match := _SPECTRE_LOCATION.match(text.strip()):
                    source, line, message = match.groups()
                    previous = findings[spectre_state]
                    findings[spectre_state] = Finding(previous.severity, previous.code, source, int(line), "",
                                                      " ".join(part for part in (previous.message, message) if part))
                spectre_state = None
    return tuple(dict.fromkeys(findings))


def lint_local(graph):
    """Evaluate structural and passive-device rules on the elaborated graph."""
    from flat_spice import environments
    from hspice_measure import scalar

    scope_values = environments(graph)
    findings = []
    primitive_keys = set()

    def record(severity, code, origin, target, text):
        filename, separator, line = origin.rpartition(":")
        findings.append(Finding(severity, code, filename if separator else origin, int(line) if line.isdigit() else 0,
                                target, text))

    for path, scope in graph.scopes.items():
        counts = Counter(device.name.casefold() for device in scope.cell.devices)
        for device in scope.cell.devices:
            target = "/".join((*path, device.name))
            if counts[device.name.casefold()] > 1:
                record("ERROR", "NRD", device.source, target, "当前作用域中的实例名重复。")
            if not device.pins:
                if (*path, device.name) not in graph.instances:
                    record("ERROR", "XREF", device.source, target, f"无法展开子电路 {device.master}。")
                continue
            primitive_keys.add((path, device.name))
            nets = [scope.nets[node.casefold()][1] for node in device.nodes]
            if len(nets) == 2 and nets[0] == nets[1]:
                record("WARNING", "TSD", device.source, target, "两个端子连接到同一个展平网。")
            kind = device.name[:1].casefold()
            if kind in "rcl" and device.expression:
                try:
                    value = scalar(device.expression, scope_values[path])
                except (ValueError, ArithmeticError):
                    continue
                if value <= 0:
                    code = {"r":"PNR", "c":"PNC", "l":"WVS-NONPOS-L"}[kind]
                    record("WARNING", code, device.source, target, f"元件值为 {value:g}。")
    for net, links in graph.links.items():
        primitive = [(path, name, source) for path, name, _, source in links if (path, name) in primitive_keys]
        if len(primitive) == 1 and net != ("0",):
            _, _, source = primitive[0]
            record("WARNING", "DGN", source, "/".join(net), "该网只连接了一个基本元件端子。")
    for note in graph.notes:
        before, _, message = note.partition(" ")
        if "未找到 include" in message:
            record("ERROR", "FNF", before, "", message)
    return tuple(dict.fromkeys(findings))


def run_vendor(path, ssh_host=None):
    """Use native licensed SPICELint to produce and read its own result format."""
    from simulation_formats import _converter, _convert_via_ssh, _execute

    source = Path(path).resolve()
    with TemporaryDirectory(prefix="wvs-spice-lint-") as folder:
        directory = Path(folder)
        report = directory / "wv_splint_result.txt"
        options = ["-b", "-dump_splint", "-spicelint"]
        executable = _converter("wv")
        if ssh_host:
            # This transport intentionally sends just the selected deck.
            with source.open(encoding="utf-8-sig", errors="replace") as stream:
                if any(re.match(r"^\s*\.(?:inc(?:lude)?|lib)\b", line, re.I) for line in stream):
                    raise ValueError("SSH 仿真主机只接收所选网表。含外部 .include 或 .lib 的网表请在本机使用原厂工具。")
            command = ["sh", "-c", 'wv "$@" && test -f wv_splint_result.txt && printf "\\n" >> wv_splint_result.txt',
                       "spicelint", *options, "./" + source.name]
            _convert_via_ssh(ssh_host, [source], command, report)
        elif executable:
            _execute([executable, *options, str(source)], cwd=directory, stdout=subprocess.DEVNULL)
        else:
            raise ValueError("本机没有已许可的原厂 wv。可在明确授权后选择配置好的 SSH 主机。")
        if not report.is_file():
            raise ValueError("原厂工具没有生成 wv_splint_result.txt。")
        return read_lint_report(report)


def export_report(path, findings):
    with write_text_atomically(path) as stream:
        writer = csv.writer(stream)
        writer.writerow(("severity", "rule", "source", "line", "object", "message"))
        writer.writerows((row.severity, row.code, row.source, row.line, row.object, row.message)
                         for row in findings)


def open_lint_view(parent, explorer=None, path=None):
    import tkinter as tk
    from tkinter import filedialog, messagebox, simpledialog, ttk
    from threading import Thread
    from queue import Empty, Queue

    win = tk.Toplevel(parent)
    win.title("SPICE 规则检查与仿真诊断")
    win.geometry("950x620")
    findings = ()
    result_queue = Queue()
    bar = ttk.Frame(win, padding=8)
    bar.pack(fill="x")
    status = tk.StringVar(win)
    ttk.Label(win, textvariable=status, padding=(8, 4)).pack(fill="x")
    filter_frame = ttk.Frame(win, padding=(8, 3))
    filter_frame.pack(fill="x")
    severity = ttk.Combobox(filter_frame, state="readonly", values=("全部", "ERROR", "WARNING", "FATAL", "INFO", "NOTICE"))
    code = ttk.Combobox(filter_frame, state="readonly")
    severity.current(0)
    severity.pack(side="left", padx=(0, 4))
    code.pack(side="left")
    columns = ("severity", "rule", "source", "line", "object", "message")
    body = ttk.Frame(win, padding=8)
    body.pack(fill="both", expand=True)
    table = ttk.Treeview(body, columns=columns, show="headings")
    for key, title, width in zip(columns, ("级别", "规则", "来源文件", "行", "作用域对象", "说明"),
                                 (85, 100, 150, 55, 140, 380)):
        table.heading(key, text=title)
        table.column(key, width=width)
    scroll = ttk.Scrollbar(body, command=table.yview)
    scroll.pack(side="right", fill="y")
    table.configure(yscrollcommand=scroll.set)
    table.pack(fill="both", expand=True)
    detail = tk.StringVar(win)
    ttk.Label(win, textvariable=detail, padding=8, wraplength=880).pack(fill="x")

    def refresh(event=None):
        table.delete(*table.get_children())
        for index, row in enumerate(findings):
            if severity.get() not in ("全部", row.severity) or code.get() not in ("全部规则", row.code):
                continue
            values = (row.severity, row.code, Path(row.source).name, row.line or "", row.object, row.message)
            table.insert("", "end", iid=str(index), values=values)
        status.set(f"{len(table.get_children())} 条显示 · 共 {len(findings)} 条")
        detail.set("")

    def update(rows):
        nonlocal findings
        findings = tuple(rows)
        code.configure(values=("全部规则", *sorted({row.code for row in findings})))
        code.current(0)
        refresh()

    def load(source=None):
        source = source or filedialog.askopenfilename(parent=win, filetypes=[
            ("SPICE 报告或仿真日志", ("*.lis", "*.log", "*.txt", "*.rpt")), ("所有文件", "*")])
        if not source:
            return
        try:
            rows = read_lint_report(source)
            if not rows:
                raise ValueError("未找到受支持的原厂 SPICELint、HSPICE 或 Spectre 日志诊断记录。")
            update(rows)
        except (OSError, ValueError) as error:
            messagebox.showerror("诊断报告", str(error), parent=win)

    def save():
        target = filedialog.asksaveasfilename(parent=win, defaultextension=".csv", filetypes=[("CSV", "*.csv")])
        if target:
            try:
                export_report(target, (findings[int(key)] for key in table.get_children()))
            except OSError as error:
                messagebox.showerror("诊断报告", str(error), parent=win)

    def show_source(event=None):
        if explorer is None or not table.selection():
            return
        row = findings[int(table.selection()[0])]
        files = explorer.graph.source_files.get(Path(row.source).name, ())
        if len(files) == 1:
            from current_debug import source_view
            source_view(explorer, location=(files[0], row.line or None))

    def poll():
        try:
            rows, error = result_queue.get_nowait()
        except Empty:
            win.after(120, poll)
            return
        if error:
            status.set(error)
        else:
            update(rows)
        for button in vendor_buttons:
            button.state(["!disabled"])

    def run_native(remote=False):
        host = None
        if remote:
            host = simpledialog.askstring("原厂 SPICELint", "输入获准接收所选网表的 SSH 主机。", parent=win)
            if not host:
                return
        for button in vendor_buttons:
            button.state(["disabled"])
        status.set("正在运行原厂 SPICELint…")
        source = explorer.graph.origin

        def worker():
            try:
                result_queue.put((run_vendor(source, host), None))
            except (OSError, ValueError) as error:
                result_queue.put(((), str(error)))

        Thread(target=worker, daemon=True).start()
        win.after(120, poll)

    ttk.Button(bar, text="打开报告…", command=load).pack(side="left")
    ttk.Button(bar, text="导出显示项…", command=save).pack(side="left", padx=4)
    vendor_buttons = []
    if explorer is not None:
        def run_local():
            chosen = [name for name, enabled in rules.items() if enabled.get()]
            wanted = set().union(*(groups[name] for name in chosen))
            update(row for row in lint_local(explorer.graph) if row.code in wanted)

        groups = {"语法": {"NRD", "FNF"}, "连通性": {"XREF", "TSD", "DGN"}, "元件值": {"PNR", "PNC", "WVS-NONPOS-L"}}
        rules = {name: tk.BooleanVar(win, True) for name in groups}
        for label, value in rules.items():
            ttk.Checkbutton(filter_frame, text=label, variable=value).pack(side="right", padx=3)
        ttk.Button(bar, text="运行本地检查", command=run_local).pack(side="left")
        for label, callback in (("原厂本机检查", run_native), ("原厂 SSH 检查…", lambda:run_native(True))):
            button = ttk.Button(bar, text=label, command=callback)
            button.pack(side="left", padx=3)
            vendor_buttons.append(button)
        table.bind("<Double-Button-1>", show_source)
        run_local()
    else:
        update(())
    severity.bind("<<ComboboxSelected>>", refresh)
    code.bind("<<ComboboxSelected>>", refresh)
    table.bind("<<TreeviewSelect>>", lambda event: detail.set(
        findings[int(table.selection()[0])].message if table.selection() else ""))
    if path:
        load(path)
    return win
