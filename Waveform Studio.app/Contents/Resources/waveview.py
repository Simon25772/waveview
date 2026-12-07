"""A local waveform viewer for sampled CSV and VCD files."""

import bisect
from array import array
import csv
import fnmatch
import sys
from dataclasses import dataclass, field
import math
import os
from pathlib import Path
import re
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk
from cursor_tools import hit_cursor
from signal_browser import ALL_SCOPES, SignalBrowser
from render_dense import draw_dense, draw_analog as draw_scaled_analog
from amplitude_axis import open_axis
from sample_storage import LARGE_FILE, LogicBytes, BusLabels
from monitors import MonitorLayer, default_settings
from workspace_io import read_session, write_session, export_samples

TIME_SCALE = {"s": 1., "ms": 1e-3, "us": 1e-6, "ns": 1e-9, "ps": 1e-12, "fs": 1e-15}


@dataclass
class Signal:
    name: str
    time: list
    values: list
    kind: str = "analog"
    quantity: str = ""


@dataclass
class Dataset:
    signals: list
    start: float
    end: float
    unit: str = "s"
    sweep_parameters: dict = field(default_factory=dict)
    port_impedances: tuple = ()
    carrier_magnitude: float | None = None


def read_csv(path):
    with open(path, newline="", encoding="utf-8-sig") as stream:
        rows = csv.reader(stream)
        header = next(rows, None)
        if not header or len(header) < 2:
            raise ValueError("CSV needs a header, a time column and at least one signal.")
        if header == ["id", "signal", "kind", "axis", "unit", "value", "start", "end"]:
            return read_samples(rows)
        units = re.search(r"[\[(]([^()\[\]]+)[\])]$", header[0].strip())
        unit = units.group(1).replace("µ", "u").replace("μ", "u") if units else (
            "Hz" if header[0].strip().casefold() in ("freq", "frequency", "hz") else "s")
        times = []
        signals = [Signal(label.strip() or f"Column {i}", times, [])
                   for i, label in enumerate(header[1:], 2)]
        for row in rows:
            if not row or not any(cell.strip() for cell in row):
                continue
            try:
                if len(row) != len(header):
                    raise ValueError()
                timestamp, *values = map(float, row)
                if not math.isfinite(timestamp) or (times and timestamp < times[-1]):
                    raise ValueError()
            except ValueError as exc:
                raise ValueError(f"Invalid data or out-of-order time on CSV line {rows.line_num}.") from exc
            times.append(timestamp)
            for signal, value in zip(signals, values):
                signal.values.append(value)
        if not times:
            raise ValueError("CSV contains no samples.")
        return Dataset(signals, times[0], times[-1], unit)


def read_samples(rows):
    signals = {}
    axis = None
    for row in rows:
        if not row:
            continue
        try:
            code, name, kind, x, unit, value, start, end = row
            bounds = float(start), float(end), unit
            if (kind not in ("analog", "digital", "bus") or not math.isfinite(bounds[0])
                or not math.isfinite(bounds[1]) or bounds[1] < bounds[0] or (axis and axis != bounds)):
                raise ValueError()
            axis = bounds
            if code not in signals:
                signals[code] = Signal(name, [], [], kind)
            signal = signals[code]
            if (signal.name, signal.kind) != (name, kind):
                raise ValueError()
            if not x and not value:
                continue
            t = float(x)
            if not bounds[0] <= t <= bounds[1] or (signal.time and t < signal.time[-1]):
                raise ValueError()
            if kind == "analog":
                value = float(value)
            elif (kind == "digital" and len(value) != 1) or not re.fullmatch("[01xz]+", value):
                raise ValueError()
            signal.time.append(t)
            signal.values.append(value)
        except ValueError as exc:
            raise ValueError(f"第 {rows.line_num} 行的样本明细无效。") from exc
    if not signals:
        raise ValueError("CSV 没有信号。")
    return Dataset(list(signals.values()), *axis)


def _vcd_tokens(path):
    with open(path, encoding="utf-8-sig") as stream:
        before = os.fstat(stream.fileno())
        for line in stream:
            yield from line.split()
        after = os.fstat(stream.fileno())
        if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
            raise ValueError("读取期间 VCD 发生更改，请重新打开。")


def read_vcd(path):
    compact = Path(path).stat().st_size >= LARGE_FILE
    tokens = iter(_vcd_tokens(path))
    scopes, signals, by_code = [], [], {}
    widths = {}
    timestamp = 0
    scale = 1.0
    unit = "ticks"
    declarations_done = False
    for token in tokens:
        if token.startswith("$"):
            if token in ("$dumpvars", "$dumpall", "$dumpon", "$dumpoff", "$end"):
                continue
            args = []
            for arg in tokens:
                if arg == "$end":
                    break
                args.append(arg)
            else:
                raise ValueError(f"Missing $end for {token}.")
            if token == "$scope" and len(args) >= 2:
                scopes.append(args[1])
            elif token == "$upscope" and scopes:
                scopes.pop()
            elif token == "$timescale":
                match = re.fullmatch(r"(1|10|100)(s|ms|us|ns|ps|fs)", "".join(args))
                if not match:
                    raise ValueError("Invalid VCD timescale.")
                multiplier, unit = match.groups()
                scale = float(multiplier)
            elif token == "$var":
                if len(args) < 4:
                    raise ValueError("Incomplete VCD variable declaration.")
                kind, width, code, reference = args[:4]
                if not width.isdigit() or not 1 <= int(width) <= 1000000:
                    raise ValueError("Invalid VCD signal width.")
                widths[code] = int(width)
                samples = by_code.get(code)
                if samples is None:
                    form = "analog" if kind in ("real", "realtime") else "digital" if width == "1" else "bus"
                    times, values = [], []
                    if compact:
                        times = array("d")
                        values = array("d") if form == "analog" else LogicBytes() if form == "digital" else BusLabels()
                    samples = by_code[code] = Signal(reference, times, values, form)
                name = ".".join([*scopes, reference + "".join(args[4:])])
                sig=Signal(name,samples.time,samples.values,samples.kind)
                sig.native_name="/".join([*scopes,reference+"".join(args[4:])])
                signals.append(sig)
            elif token == "$enddefinitions":
                declarations_done = True
            continue
        if token.startswith("#"):
            latest = int(token[1:])
            if latest < timestamp:
                raise ValueError("VCD timestamps must be nondecreasing.")
            timestamp = latest
            continue
        if not declarations_done:
            continue
        prefix = token[0].lower()
        if prefix in "01xz":
            code, value = token[1:], prefix
        elif prefix in "br":
            code = next(tokens, None)
            value = float(token[1:]) if prefix == "r" else token[1:].lower()
        else:
            continue
        if code in by_code:
            signal = by_code[code]
            signal.time.append(timestamp * scale)
            if signal.kind == "digital":
                if not isinstance(value, str) or not re.fullmatch("[01xz]+", value):
                    raise ValueError("Invalid scalar logic value.")
                value = value[-1:]
            elif signal.kind == "bus":
                if not isinstance(value, str) or not re.fullmatch("[01xz]+", value):
                    raise ValueError("Invalid bus value.")
                value = value.rjust(widths[code], value[0] if value[0] in "xz" else "0")
            elif signal.kind == "analog" and not isinstance(value, float):
                value = math.nan
            signal.values.append(value)
    if not declarations_done or not signals:
        raise ValueError("VCD contains no complete signal declarations.")
    return Dataset(signals, 0, timestamp * scale, unit)


def demo():
    times = [i / 20 for i in range(401)]
    return Dataset([
        Signal("input", times, [math.sin(t * 1.7) for t in times]),
        Signal("response", times, [math.exp(-t / 15) * math.sin(t * 1.7 - .6) for t in times]),
        Signal("clock", list(range(21)), [str(i % 2) for i in range(21)], "digital"),
        Signal("counter[3:0]", list(range(0, 21, 2)), [f"{i:04b}" for i in range(11)], "bus"),
    ], 0, 20, "ns")


def timing_demo():
    """A 500 MHz clock with alternating period error and a 150 ps buffer delay."""
    times, states = [0.], ["0"]
    # Integer picoseconds keep the intended reference edges exact until conversion.
    tick = 1000
    for i in range(13):
        times.extend((tick/1000, (tick+900)/1000))
        states.extend(("1", "0"))
        tick += 1900 if i % 2 == 0 else 2100
    delayed = [0., *(t + .15 for t in times[1:])]
    return Dataset([
        Signal("top.pll.clk", times, states, "digital"),
        Signal("top.buffer.out", delayed, states.copy(), "digital"),
        Signal("top.buffer.out_n", delayed, ["1" if v == "0" else "0" for v in states], "digital"),
    ], 0., delayed[-1] + .5, "ns")


class Viewer:
    COLORS = ("#61e6c0", "#f2bd77", "#a4aeff", "#f59fbc", "#81caee")
    GUTTER = 166
    ROW = 108

    def __init__(self, root):
        self.root = root
        from session_history import History
        self.journal=History(self)
        root.title("Waveform Studio")
        root.geometry("1120x700")
        root.minsize(700, 400)
        self.cursors = [None, None]
        self.drag = None
        self.cursor_target = None
        self.box_start = None
        self.history = []
        self.redo_history = []

        self.yscales = {}
        self.monitors = MonitorLayer(self)
        from navigation_links import NavigationLinks
        self.navigation = NavigationLinks(self)
        self.runs = []
        self.current = None
        self.basket = []
        self.row_indices = []
        self.selected = set()
        self.plot_order = []
        self.query = tk.StringVar()
        self.scope = tk.StringVar(value=ALL_SCOPES)
        self.highlighted = set()
        self.direct_plot = tk.BooleanVar(value=False)
        self.log_x = tk.BooleanVar(value=False)
        self.snap = tk.BooleanVar(value=False)
        self.radix = tk.StringVar(value="二进制")
        from desktop_settings import Preferences
        self.preferences = Preferences(self)
        from interface_options import InterfaceOptions
        self.options=InterfaceOptions(self)
        self.build_menu()
        ribbon = self.ribbon = ttk.Notebook(root)
        ribbon.pack(fill="x", padx=8, pady=(4, 2))
        groups = [
            ("文件", (("打开波形…", self.open), ("重新载入", self.reload_current), ("保存会话", self.save_session),
                     ("打开会话", self.restore_session), ("导出图表", self.export_plot))),
            ("波形", (("数据表", self.table_view), ("适合窗口", self.fit), ("放大", lambda: self.zoom(.5)), ("缩小", lambda: self.zoom(2)),
                     ("撤销缩放", self.undo_zoom), ("面板布局", self.layouts), ("视图联动", self.navigation.open), ("清除游标", self.clear))),
            ("工具", (("测量与计算", self.analysis), ("叠加对比", self.compare), ("回归比较", self.wave_checks),
                     ("监测器", self.monitors.open), ("信号转换", self.processing), ("网表探针", self.netlist), ("通道仿真", self.channel))),
            ("配置", (("快捷键", self.preferences.edit), ("横轴范围", self.set_range),
                     ("纵轴刻度", lambda: open_axis(self)), ("Tcl 工作台", self.script_console))),
        ]
        for title, actions in groups:
            page = ttk.Frame(ribbon, padding=(5,3))
            ribbon.add(page, text=title)
            for label, action in actions:
                ttk.Button(page,text=label,command=action).pack(side="left",padx=2)
            if title=="波形":
                bar=page
                ribbon.select(page)
        self.active_cursor = tk.IntVar(value=0)
        for index, label in enumerate(("游标 A", "游标 B")):
            ttk.Radiobutton(bar, text=label, variable=self.active_cursor,
                            value=index).pack(side="right", padx=3)
        nav = self.nav = ttk.Frame(root, padding=(12, 1, 8, 6))
        nav.pack(fill="x")
        ttk.Label(nav, text="数据集").pack(side="left", padx=(0, 8))
        self.run_picker = ttk.Combobox(nav, state="readonly", width=36)
        self.run_picker.pack(side="left")
        self.run_picker.bind("<<ComboboxSelected>>", lambda e: self.switch(self.run_picker.current()))
        ttk.Checkbutton(nav, variable=self.snap, text="游标吸附采样点").pack(side="left", padx=10)
        ttk.Checkbutton(nav, variable=self.log_x, text="对数横轴", command=self.toggle_log).pack(side="left")
        ttk.Label(nav, text="总线进制").pack(side="left")
        radix = ttk.Combobox(nav, state="readonly", textvariable=self.radix,
                             values=("二进制","八进制","十六进制","无符号十进制","有符号十进制","助记符"), width=11)
        radix.pack(side="left", padx=4)
        radix.bind("<<ComboboxSelected>>", lambda e: self.draw())
        self.status = ttk.Label(root, padding=(10, 8), anchor="w")
        self.status.pack(side="bottom", fill="x")
        body = self.body = ttk.Panedwindow(root, orient="horizontal")
        body.pack(fill="both", expand=True)
        left, right = ttk.Frame(body, padding=7), ttk.Frame(body)
        self.side=left
        body.add(left, weight=0)
        body.add(right, weight=1)
        self.filename = ttk.Label(left, padding=(0, 3), wraplength=175)
        self.filename.pack(anchor="w")
        self.browser = SignalBrowser(self, left)
        ttk.Button(left, text="将高亮信号加入跨文件对比",
                   command=self.browser.collect_highlighted).pack(fill="x", pady=(4, 0))
        self.compare_button = ttk.Button(left, text="查看对比集合 (0)", command=self.show_basket)
        self.compare_button.pack(fill="x")
        self.canvas = tk.Canvas(right, background="#111b28", highlightthickness=0)
        scrollbar = ttk.Scrollbar(right, command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side="right", fill="y")
        self.canvas.pack(side="left", fill="both", expand=True)
        from plot_notes import MainDrawings
        self.notes = MainDrawings(self)
        self.canvas.bind("<Configure>", lambda event: self.draw())
        self.canvas.bind("<MouseWheel>", self.wheel)
        self.canvas.bind("<Button-4>", self.wheel)
        self.canvas.bind("<Button-5>", self.wheel)
        self.canvas.bind("<Motion>", self.hover)
        self.canvas.bind("<Button-3>", self.plot_menu)
        self.canvas.bind("<Control-Button-1>", self.plot_menu)
        if root.tk.call("tk", "windowingsystem") == "aqua":
            self.canvas.bind("<Button-2>", self.plot_menu)
        self.canvas.bind("<ButtonPress-1>", self.press)
        self.canvas.bind("<B1-Motion>", self.motion)
        self.canvas.bind("<ButtonRelease-1>", self.release)
        self.canvas.bind("<Shift-ButtonPress-1>", self.box_press)
        self.canvas.bind("<Shift-B1-Motion>", self.box_motion)
        self.canvas.bind("<Shift-ButtonRelease-1>", self.box_release)
        root.bind("<Escape>", self.cancel_box)
        root.bind("<Control-o>", lambda event: self.open())
        self.preferences.bind()
        self.load(demo(), "混合信号示例")
        self.options.start()

    def build_menu(self):
        menu = tk.Menu(self.root)
        for title, actions in [
            ("文件", [("打开波形…", self.open), ("使用 SSH 转换器导入…", self.remote_open), ("使用 WaveView ACE 导入…",lambda:self.remote_open(ace=True)), ("按列导入文本…", self.import_text), ("打开仿真错误报告…", self.errors), ("打开 SPICE 诊断报告…", self.spice_diagnostics), ("打开 CircuitCheck 结果…", self.circuit_check), ("Tcl 脚本工作台…", self.script_console), ("运行 Perl ACE 脚本…",self.perl_script), ("重新载入当前数据", self.reload_current), ("打开网表与探针…", self.netlist), ("打开会话…", self.restore_session), ("保存当前视图为 WaveView SX…", self.save_sx),
                    ("保存工作区…", self.save_session), ("导出波形图…", self.export_plot), ("打印多图或保存 PDF…",self.print_plots), ("导出所选信号样本 CSV…", self.export),
                    ("导出 VCD…", lambda: self.stimulus("vcd")), ("导出 SPICE PWL…", lambda: self.stimulus("pwl")), ("数字波形转 SPICE 激励…", self.logic_stimulus),
                    ("混合信号示例", lambda: self.load(demo(), "混合信号示例")),
                    ("时钟与缓冲器示例", lambda: self.load(timing_demo(), "时钟与缓冲器示例")),
                    ("电阻寿命角点示例", self.aging_demo)]),
            ("视图", [("显示与操作设置…", self.options.dialog), ("操作记录与重放…", self.journal.dialog), ("自定义快捷键…", self.preferences.edit),("适合窗口", self.fit), ("撤销缩放或平移", self.undo_zoom),
                    ("重做缩放或平移", self.redo_zoom), ("数据表…", self.table_view), ("总线助记符…",self.mnemonics), ("指定横轴范围…", self.set_range), ("多面板布局…", self.layouts), ("交互测量面板…", self.measurement_chart),
                    ("游标与监测器…", self.monitors.open), ("模拟信号纵轴…", lambda: open_axis(self))]),
            ("分析", [("自动测量与波形计算…", self.analysis), ("波形回归比较…", self.wave_checks), ("编辑并运行检查规则…",self.rules), ("方程与宏…", self.equations), ("HSPICE 测量指令…", self.hspice_measure), ("叠加对比…", self.compare),
                    ("眼图、直方图与 X-Y 图…", self.special), ("眼图触发与测量…",self.eye_workbench), ("PAM4 眼图与误码统计…",self.pam4), ("StatEye 概率矩阵…",self.stat_eye), ("Smith 圆图与极坐标…", self.rf),
                    ("多维扫描图…", self.sweeps), ("ADE 结果汇总与寿命角点…", self.ade_results), ("通道仿真分析…", self.channel),
                    ("PWL 激励编辑器…", self.pwl), ("环路与 S 参数…",self.frequency_metrics), ("信号处理与数据转换…", self.processing), ("模拟 → 数字（阈值）…", lambda: self.convert(True)),
                    ("数字 → 模拟（比例）…", lambda: self.convert(False)),
                    ("将所选信号加入跨文件对比", self.collect),
                    ("打开跨文件对比集合", self.show_basket), ("清空对比集合", self.reset_basket)]),
        ]:
            submenu = tk.Menu(menu, tearoff=False)
            for label, action in actions:
                submenu.add_command(label=label, command=action)
            if title == "文件":
                self.preferences.menu = tk.Menu(submenu, tearoff=False)
                submenu.insert_cascade(1, label="最近打开", menu=self.preferences.menu)
                submenu.insert_command(2, label="文件书签…", command=self.preferences.manage_bookmarks)
                submenu.insert_command(3, label="自定义文件类型…", command=self.preferences.edit_file_filters)
                submenu.insert_command(3, label="保存信号列表…", command=lambda:self.browser.save_siglist())
                submenu.insert_command(4, label="打开信号列表…", command=lambda:self.browser.open_siglist())
                submenu.insert_command(5, label="文件分组…", command=lambda:self.browser.group_dialog())
                submenu.insert_command(6, label="跟踪更新波形…", command=lambda:self.browser.marching_dialog())
                self.preferences.refresh_menu()
            menu.add_cascade(label=title, menu=submenu)
        self.root.configure(menu=menu)

    def toggle_browser(self):
        if str(self.side) in self.body.panes():
            self.body.forget(self.side)
        else:
            self.body.insert(0,self.side,weight=0)

    def toggle_ribbon(self):
        if self.ribbon.winfo_manager():
            self.ribbon.pack_forget()
        else:
            self.ribbon.pack(fill="x",padx=8,pady=(4,2),before=self.nav)

    def jump_forward(self):
        from interface_options import jump
        jump(self,True)

    def jump_backward(self):
        from interface_options import jump
        jump(self,False)

    def analysis(self):
        from analysis_tools import open_analysis
        open_analysis(self)

    def measurement_chart(self):
        from tcl_views import open_measurement_chart
        return open_measurement_chart(self)

    def layouts(self):
        from panel_layouts import open_layouts
        return open_layouts(self)

    def compare(self):
        from comparison import open_comparison
        open_comparison(self)

    def sweeps(self):
        from sweep_charts import open_sweeps
        return open_sweeps(self)

    def rf(self):
        from rf_tools import open_rf
        open_rf(self)

    def stat_eye(self):
        from stateye_window import open_stateye
        return open_stateye(self)

    def pam4(self):
        from pam4_window import open_pam4
        return open_pam4(self)

    def eye_workbench(self):
        from tcl_eye import open_eye_workbench
        return open_eye_workbench(self)

    def special(self):
        from special_plots import open_special
        open_special(self)

    def print_plots(self):
        from print_plots import dialog
        return dialog(self)

    def export_plot(self):
        from plot_export import export_dialog
        export_dialog(self.canvas)

    def pwl(self):
        from pwl_editor import Editor
        return Editor(self)

    def channel(self):
        from channel_sim import ChannelWindow
        return ChannelWindow(self)

    def frequency_metrics(self):
        from frequency_metrics import open_frequency_metrics
        return open_frequency_metrics(self)

    def table_view(self):
        from table_view import open_table
        return open_table(self)

    def equations(self):
        from equation_builder import open_equations
        open_equations(self)

    def hspice_measure(self):
        from hspice_measure import open_measure
        open_measure(self)

    def netlist(self):
        from netlist_probe import open_netlist
        open_netlist(self)

    def rules(self):
        from wave_checks import rule_window
        return rule_window(self)

    def wave_checks(self):
        from wave_checks import open_checks
        open_checks(self)

    def processing(self):
        from processing_tools import open_processing
        open_processing(self)

    def perl_script(self):
        from perl_ace import run_perl
        path=filedialog.askopenfilename(parent=self.root,filetypes=[("Perl ACE","*.pl"),("所有文件","*")])
        if path:
            result=run_perl(path,viewer=self)
            self.status.configure(text=f"Perl · {Path(path).name} · 退出码 {result}")

    def script_console(self):
        from batch_tcl import console
        console(self)

    def errors(self):
        from error_report import open_error_report
        return open_error_report(self)

    def spice_diagnostics(self):
        from spice_lint import open_lint_view
        return open_lint_view(self.root)

    def circuit_check(self):
        from circuit_check import open_circuit_check
        return open_circuit_check(self)

    def import_text(self):
        from desktop_settings import import_table
        return import_table(self)

    def remote_open(self,ace=False):
        path = filedialog.askopenfilename(parent=self.root, filetypes=[("厂商数据库", ("*.fsdb", "*.psfxl", "*.wdf","*.vpd","*.wdb")), ("所有文件", "*")])
        if not path:
            return
        host = simpledialog.askstring("SSH 转换器", "将所选波形及转换所需的同组文件发送到哪台 SSH 主机？",
                                      parent=self.root)
        if host and host.strip():
            self.open_path(path, ssh_host=host.strip(),ace_backend=ace)

    def open(self):
        from file_input import FILE_TYPES
        paths = filedialog.askopenfilenames(parent=self.root, filetypes=[
            *((name, tuple(patterns.split())) for name,patterns in self.preferences.file_filters.items()),
            ("所有文件", "*"), *FILE_TYPES, ("数字波形与数据表", ("*.vcd", "*.csv")),
            ("SPICE RAW", "*.raw"), ("HSPICE", ("*.tr0", "*.ac0", "*.sw0")),
            ("Spectre PSF", ("*.psfascii", "*.psfbin", "*.psf", "*.tran", "*.ac", "*.dc")),
            ("Touchstone", ("*.s1p", "*.s2p", "*.s3p", "*.s4p"))])
        for path in paths:
            self.open_path(path)

    def aging_demo(self):
        self.open_path(Path(__file__).with_name("aging_divider.tr0"))
        return self.ade_results()

    def ade_results(self):
        from ade_results import open_results
        return open_results(self)

    def open_path(self, path, ssh_host=None, *, text_options=None, ace_backend=False):
        from file_input import load_plots
        from error_report import is_error_report,open_error_report
        if is_error_report(path) and not ace_backend:
            return open_error_report(self,path)
        if Path(path).suffix.lower() in (".sx",".wvs"):
            return self.restore_session(path)
        if Path(path).suffix.lower() == ".sig" and not ace_backend:
            return self.browser.open_siglist(path)
        try:
            plots = load_plots(path, ssh_host=ssh_host,text_options=text_options,ace_backend=ace_backend)
        except (OSError, ValueError, OverflowError, csv.Error) as exc:
            messagebox.showerror("无法打开波形文件", str(exc), parent=self.root)
            return
        first = len(self.runs)
        for title, dataset in plots:
            name = Path(path).name + (" · " + title if title else "")
            left, right = self.default_range(dataset)
            view = dict(source_path=str(Path(path).resolve()), source_plot=title, left=left, right=right, cursors=[None, None],
                        selected=list(range(min(4, len(dataset.signals)))))
            if text_options is not None:
                view["text_options"]=text_options
            if ssh_host or ace_backend:
                view["vendor_source"] = True
            self.runs.append([name, dataset, view])
        if plots:
            self.switch(first)
            if not ssh_host:
                self.preferences.record(path)
            return True

    def reload_current(self, index=None, *, quiet=False):
        from file_input import load_plots
        index = self.current if index is None else index
        if index is None:
            return False
        name, old, view = self.runs[index]
        path = (view or {}).get("source_path")
        if not path:
            if not quiet:
                messagebox.showinfo("重新载入", "当前数据集没有关联的本地源文件。", parent=self.root)
            return False
        try:
            plots = load_plots(path,text_options=view.get("text_options"))
            title = view["source_plot"]
            matches = [dataset for plot,dataset in plots if plot == title]
            if len(matches) != 1:
                raise ValueError("源文件中的分析发生变化，请重新打开文件。")
            updated = matches[0]
        except (OSError, ValueError, KeyError, OverflowError, csv.Error) as exc:
            if not quiet:
                messagebox.showerror("无法重新载入", str(exc), parent=self.root)
            return False
        if index == self.current:
            self.capture()
        keys = lambda d: [(s.name,s.kind) for s in d.signals]
        if updated.unit != old.unit or keys(old) != keys(updated):
            if quiet:
                return False
            # Keep prior signal-index references and derived data valid.
            self.load(updated, name+" · 重载")
            self.capture()
            self.runs[self.current][2].update(source_path=path, source_plot=title,text_options=view.get("text_options"))
        else:
            self.runs[index][1] = updated
            if (view.get("left"),view.get("right")) == self.default_range(old):
                view["left"], view["right"] = self.default_range(updated)
            if index == self.current:
                self.current = None
                self.switch(index)
        self.root.event_generate("<<WaveformDataReloaded>>", when="tail")
        return True

    @staticmethod
    def default_range(data):
        a, b = data.start, data.end
        if a == b:
            margin = max(.5, abs(a) * 1e-8)
            a, b = a - margin, b + margin
        return a, b

    def capture(self):
        if self.current is not None:
            view = self.runs[self.current][2]
            if view is None:
                view = self.runs[self.current][2] = {}
            view["drawings"] = {i:items for i,items in self.notes.rows.items() if items}
            view.update(left=self.left, right=self.right,
                cursors=self.cursors.copy(), selected=self.selected_indices(),
                log=self.log_x.get(), radix=self.radix.get(), snap=self.snap.get(),
                scope=self.scope.get(), query=self.query.get(),
                highlighted=sorted(self.highlighted), direct_plot=self.direct_plot.get(),
                monitors=self.monitors.settings, yscales=self.yscales)

    def load(self, dataset, name):
        self.runs.append([name, dataset, None])
        self.switch(len(self.runs) - 1)

    def switch(self, index, scope_override=None):
        self.capture()
        self.history.clear()
        self.redo_history.clear()
        self.cancel_box()
        self.current = index
        name, self.data, view = self.runs[index]
        self.run_picker.configure(values=[f"{i+1} · {r[0]}" for i, r in enumerate(self.runs)])
        self.run_picker.current(index)
        self.filename.configure(text=name)
        self.left, self.right = self.default_range(self.data)
        self.plot_order = list(range(min(4, len(self.data.signals))))
        self.selected = set(self.plot_order)
        self.cursors = [None, None]
        if view:
            self.plot_order = list(view["selected"])
            self.selected = set(self.plot_order)
            self.left, self.right = view["left"], view["right"]
            self.cursors = view["cursors"].copy()
        settings = view or {}
        self.yscales = settings.get("yscales", {})
        self.monitors.load(settings.get("monitors", default_settings()))
        self.notes.load(settings.get("drawings",{}))
        self.log_x.set(bool(settings.get("log")) and self.left > 0)
        self.radix.set(settings.get("radix", "二进制"))
        self.snap.set(bool(settings.get("snap")))
        self.direct_plot.set(bool(settings.get("direct_plot", False)))
        highlights = settings.get("highlighted")
        self.highlighted = ({i for i in highlights if type(i) is int and 0 <= i < len(self.data.signals)}
                            if isinstance(highlights, list) else set(self.selected))
        self.browser.set_hint()
        self.browser.rebuild_tree(scope_override if scope_override is not None else settings.get("scope", ALL_SCOPES))
        self.query.set(self.browser.pinned_query if self.browser.pinned_query is not None else settings.get("query", ""))
        self.canvas.yview_moveto(0)
        self.navigation.prime(self)
        self.draw()

    def selected_indices(self):
        # Keep existing rows in display order, appending newly plotted signals.
        self.plot_order = [i for i in self.plot_order if i in self.selected]
        self.plot_order.extend(sorted(self.selected.difference(self.plot_order)))
        return self.plot_order.copy()

    def drop_signals(self, signal_indices, canvas_y):
        if not signal_indices:
            return
        shown = self.selected_indices()
        # Dropping in the top or bottom half inserts before or after a row.
        slot = max(0, min(len(shown), int((canvas_y - 43 + self.ROW / 2) // self.ROW)))
        moving = set(signal_indices)
        prefix = [i for i in shown[:slot] if i not in moving]
        suffix = [i for i in shown[slot:] if i not in moving]
        self.plot_order = prefix + signal_indices + suffix
        self.selected.update(moving)
        self.browser.mirror_group(signal_indices)
        self.filter_list()
        self.draw()

    def filter_list(self):
        if self.current is None:
            return
        query = self.query.get().strip().casefold()
        scope = self.scope.get()
        scroll_pos = self.list.yview()[0]
        old_anchor = self.list.index("anchor")
        old_active = self.list.index("active")
        anchor_index = self.row_indices[old_anchor] if old_anchor < len(self.row_indices) else None
        active_index = self.row_indices[old_active] if old_active < len(self.row_indices) else None
        active = self.selected if self.direct_plot.get() else self.highlighted
        self.row_indices = []
        self.list.delete(0, "end")
        pins = self.browser.pins()
        for i, trace in enumerate(self.data.signals):
            name = trace.name.casefold()
            pinned = trace.name in pins
            if not pinned and scope != ALL_SCOPES and not trace.name.startswith((scope + ".", scope + "/")):
                continue
            if not pinned and query and not (query in name or fnmatch.fnmatchcase(name, query)):
                continue
            row = len(self.row_indices)
            self.row_indices.append(i)
            mark = "●  " if i in self.selected else "    "
            self.list.insert("end", mark + ("▣ " if pinned else "") + trace.name)
            if i in active:
                self.list.selection_set(row)
            if i == anchor_index:
                self.list.selection_anchor(row)
            if i == active_index:
                self.list.activate(row)
        self.list.yview_moveto(scroll_pos)

    def add_signals(self, signals):
        first = len(self.data.signals)
        self.data.signals.extend(signals)
        for signal in signals:
            if signal.time:
                self.data.start=min(self.data.start,signal.time[0])
                self.data.end=max(self.data.end,signal.time[-1])
        self.selected.update(range(first, len(self.data.signals)))
        self.browser.rebuild_tree(self.scope.get())
        self.monitors.refresh_sources()
        self.filter_list()
        self.draw()

    def collect(self):
        self.collect_indices(self.selected_indices())

    def collect_indices(self, indices):
        for i in indices:
            pair = (self.current, i)
            if pair not in self.basket:
                self.basket.append(pair)
        self.compare_button.configure(text=f"查看对比集合 ({len(self.basket)})")

    def reset_basket(self):
        self.basket.clear()
        self.compare_button.configure(text="查看对比集合 (0)")

    def show_basket(self):
        if not self.basket:
            messagebox.showinfo("跨文件对比", "请先在数据集中选择信号，再点击「加入跨文件对比」。")
            return
        unit = self.runs[self.basket[0][0]][1].unit
        traces, starts, ends = [], [], []
        for run, i in self.basket:
            name, dataset, _ = self.runs[run]
            if dataset.unit == unit:
                factor = 1.0
            elif dataset.unit in TIME_SCALE and unit in TIME_SCALE:
                factor = TIME_SCALE[dataset.unit] / TIME_SCALE[unit]
            else:
                messagebox.showerror("坐标轴不兼容", f"无法将 {dataset.unit} 与 {unit} 叠加。")
                return
            starts.append(dataset.start * factor)
            end = dataset.end * factor
            ends.append(end)
            src = dataset.signals[i]
            times = [x * factor for x in src.time]
            values = list(src.values)
            traces.append(Signal(f"{run + 1}·{name} / {src.name}", times, values, src.kind))
        max_end = max(ends)
        for trace, end in zip(traces, ends):
            if trace.kind != "analog" and end < max_end:
                trace.time.append(math.nextafter(end, math.inf))
                trace.values.append("x")
        self.load(Dataset(traces, min(starts), max(ends), unit), "跨文件对比")
        self.selected = set(range(len(traces)))
        self.filter_list()
        self.draw()
        self.compare()

    def save_session(self):
        path = filedialog.asksaveasfilename(parent=self.root, defaultextension=".wvs",
            filetypes=[("Waveform Studio 会话", "*.wvs")])
        if path:
            self.capture()
            try:
                write_session(path, self.runs, self.current, self.basket)
            except (OSError, ValueError) as exc:
                messagebox.showerror("无法保存会话", str(exc), parent=self.root)

    def save_sx(self):
        from sx_session import write_sx
        path=filedialog.asksaveasfilename(parent=self.root,defaultextension=".sx",
            filetypes=[("WaveView 源文件引用会话","*.sx")])
        if path:
            self.capture()
            try:
                write_sx(path,self.runs[self.current])
            except (ValueError,OSError) as exc:
                messagebox.showerror("无法保存 SX 视图",str(exc),parent=self.root)

    def restore_session(self, path=None):
        path = path or filedialog.askopenfilename(parent=self.root, filetypes=[("会话", ("*.wvs","*.sx")), ("所有文件","*")])
        if path:
            try:
                warnings=[]
                if Path(path).suffix.lower()==".sx":
                    from sx_session import read_sx
                    runs,active,basket,warnings=read_sx(path)
                else:
                    runs, active, basket = read_session(path)
            except (ValueError, OSError, EOFError) as exc:
                messagebox.showerror("无法打开会话", str(exc), parent=self.root)
                return
            self.runs = runs
            self.current = None
            self.basket = basket
            self.compare_button.configure(text=f"查看对比集合 ({len(basket)})")
            self.switch(active)
            if Path(path).suffix.lower()==".sx" and "layouts" in runs[active][2]:
                self.layouts()
            if warnings:
                self.status.configure(text="SX 已打开；以下设置未应用："+"、".join(warnings))

    def export(self):
        signals = [self.data.signals[i] for i in self.selected_indices()]
        if not signals:
            messagebox.showinfo("导出样本", "请先选择信号。")
            return
        path = filedialog.asksaveasfilename(parent=self.root, defaultextension=".csv",
                    filetypes=[("CSV 样本明细", "*.csv")])
        if path:
            try:
                export_samples(path, self.data, signals)
            except OSError as exc:
                messagebox.showerror("无法导出", str(exc), parent=self.root)

    def convert(self, to_logic):
        from mixed_signal import threshold_logic, analog_codes
        signals = [self.data.signals[i] for i in self.selected_indices()
                   if (self.data.signals[i].kind == "analog") == to_logic]
        if not signals:
            messagebox.showinfo("转换信号", "请选择模拟信号。" if to_logic else "请选择数字信号或总线。")
            return
        label = "判决阈值" if to_logic else "每个无符号码对应的模拟增量"
        level = simpledialog.askfloat("转换所选信号", label, parent=self.root,
                                      initialvalue=0.5 if to_logic else 1.)
        if level is not None:
            try:
                converted = [threshold_logic(s, level) if to_logic else
                             analog_codes(s, level, self.data.end) for s in signals]
                self.add_signals(converted)
            except (OverflowError, ValueError) as exc:
                messagebox.showerror("无法转换", str(exc), parent=self.root)

    def logic_stimulus(self):
        from mixed_signal import open_logic_stimulus
        return open_logic_stimulus(self)

    def stimulus(self, kind):
        from mixed_signal import write_vcd, write_pwl
        from workspace_io import write_text_atomically
        signals = [self.data.signals[i] for i in self.selected_indices()]
        if not signals or (kind == "pwl" and len(signals) != 1):
            messagebox.showinfo("导出激励", "PWL 需要选中一个模拟信号。" if kind == "pwl" else "请先选择信号。")
            return
        path = filedialog.asksaveasfilename(parent=self.root, defaultextension="." + kind,
            filetypes=[(kind.upper(), "*." + kind)])
        if path:
            try:
                with write_text_atomically(path) as stream:
                    if kind == "pwl":
                        write_pwl(stream, signals[0], self.data.unit)
                    else:
                        write_vcd(stream, signals, self.data)
            except (OSError, OverflowError, ValueError) as exc:
                messagebox.showerror("导出失败", str(exc), parent=self.root)

    def remember_range(self):
        state = (self.left, self.right, self.log_x.get())
        self.redo_history.clear()
        if not self.history or self.history[-1] != state:
            self.history.append(state)
            del self.history[:-64]

    def undo_zoom(self):
        if self.history:
            self.redo_history.append((self.left,self.right,self.log_x.get()))
            self.left, self.right, logarithmic = self.history.pop()
            self.log_x.set(logarithmic)
            self.draw()

    def redo_zoom(self):
        if self.redo_history:
            self.history.append((self.left,self.right,self.log_x.get()))
            self.left,self.right,logarithmic=self.redo_history.pop()
            self.log_x.set(logarithmic)
            self.draw()

    def set_range(self):
        text = simpledialog.askstring("横轴范围", f"起点和终点（{self.data.unit}，用空格分隔）",
                 initialvalue=f"{self.left:.10g} {self.right:.10g}", parent=self.root)
        if text is None:
            return
        try:
            a, b = map(float, text.replace(",", " ").split())
            if not self.valid_range(a, b):
                raise ValueError()
        except ValueError:
            messagebox.showerror("范围无效", "请输入两个递增的有限值；对数横轴需要正值。")
            return
        self.remember_range()
        self.left, self.right = a, b
        self.draw()

    def valid_range(self, a, b):
        return (math.isfinite(b-a) and a < b and
                (not self.log_x.get() or (a > 0 and math.log(b) > math.log(a))))

    def box_press(self, event):
        self.drag = None
        self.cursor_target = None
        self.box_start = min(self.GUTTER+self.width, max(self.GUTTER, event.x))
        return "break"

    def box_motion(self, event):
        if self.box_start is not None:
            self.canvas.delete("zoom_box")
            x = min(self.GUTTER+self.width, max(self.GUTTER, event.x))
            y = self.canvas.canvasy(0)
            self.canvas.create_rectangle(self.box_start, y, x, y+self.canvas.winfo_height(),
                outline="#ffdc7a", width=2, dash=(4,3), tags="zoom_box")
        return "break"

    def box_release(self, event):
        if self.box_start is not None and abs(self.box_start-event.x) > 3:
            a, b = sorted((self.to_time(self.box_start), self.to_time(event.x)))
            if self.valid_range(a, b):
                self.remember_range()
                self.left, self.right = a, b
                self.draw()
        self.cancel_box()
        return "break"

    def cancel_box(self, event=None):
        self.box_start = None
        self.canvas.delete("zoom_box")

    def toggle_log(self):
        if self.log_x.get() and self.left <= 0:
            if self.right <= 0:
                self.log_x.set(False)
            else:
                starts = []
                for sig in self.data.signals:
                    i = bisect.bisect_right(sig.time, 0)
                    if i < len(sig.time):
                        starts.append(sig.time[i])
                if starts and min(starts) < self.right:
                    self.left = min(starts)
                else:
                    self.log_x.set(False)
            if not self.log_x.get():
                messagebox.showinfo("对数横轴", "此范围需要至少两个不同的正横坐标。")
        self.draw()

    def fit(self):
        self.remember_range()
        self.log_x.set(False)
        self.left, self.right = self.default_range(self.data)
        self.draw()

    def update_selection(self, event=None):
        chosen = self.browser.rows()
        self.highlighted.difference_update(self.row_indices)
        self.highlighted.update(chosen)
        if self.direct_plot.get():
            removed = self.selected.intersection(self.row_indices).difference(chosen)
            self.selected.difference_update(self.row_indices)
            self.selected.update(chosen)
            self.browser.mirror_group(removed, "remove")
            self.browser.mirror_group(chosen)
            self.filter_list()
            self.canvas.yview_moveto(0)
            self.draw()

    def select_none(self):
        self.selected.clear()
        if self.direct_plot.get():
            self.highlighted.clear()
        self.filter_list()
        self.draw()

    def select_all(self):
        self.selected.update(self.row_indices)
        if self.direct_plot.get():
            self.highlighted.update(self.row_indices)
        self.filter_list()
        self.draw()

    @property
    def width(self):
        return max(self.canvas.winfo_width() - self.GUTTER - 20, 1)

    def position(self, timestamp):
        if self.log_x.get():
            ratio = (math.log(max(self.left, timestamp)) - math.log(self.left)) / (math.log(self.right) - math.log(self.left))
            return self.GUTTER + ratio * self.width
        return self.GUTTER + (timestamp - self.left) * self.width / (self.right - self.left)

    def to_time(self, x):
        ratio = min(1, max(0, (x - self.GUTTER) / self.width))
        return self.axis_value(ratio)

    def axis_value(self, ratio):
        if self.log_x.get():
            return math.exp(math.log(self.left) * (1-ratio) + math.log(self.right) * ratio)
        return self.left + ratio * (self.right - self.left)

    def zoom(self, factor, center=None):
        if self.log_x.get():
            pivot = math.log(center) if center is not None else (math.log(self.left) + math.log(self.right)) / 2
            a, b = [pivot + factor * (math.log(x) - pivot) for x in (self.left, self.right)]
            if -740 < a < b < 709 and b - a > 1e-12:
                self.remember_range()
                self.left, self.right = math.exp(a), math.exp(b)
                self.draw()
            return
        if center is None:
            center = (self.left + self.right) / 2
        left = center + (self.left - center) * factor
        right = center + (self.right - center) * factor
        span = max(self.data.end - self.data.start, right - left, 1e-99)
        if math.isfinite(right - left) and right - left > span * 1e-12:
            self.remember_range()
            self.left, self.right = left, right
            self.draw()

    def wheel(self, event):
        forward = event.num == 4 or event.delta > 0
        self.zoom(.82 if forward else 1.22, self.to_time(event.x))

    def hover(self, event):
        target = hit_cursor(self.cursors, event.x, self.left, self.right, self.position, self.active_cursor.get())
        cursor = "sb_h_double_arrow" if target is not None else ""
        if target is None:
            marker = self.monitors.nearest(event)
            if marker is not None:
                horizontal = self.monitors.settings["markers"][marker]["axis"] == "y"
                cursor = "sb_v_double_arrow" if horizontal else "sb_h_double_arrow"
        if self.canvas.cget("cursor") != cursor:
            self.canvas.configure(cursor=cursor)

    def plot_menu(self, event):
        menu = tk.Menu(self.canvas, tearoff=False)
        indices = self.selected_indices()
        row = int((self.canvas.canvasy(event.y) - 43) // self.ROW)
        def hide(index):
            self.selected.discard(index)
            self.filter_list()
            self.draw()
        if 0 <= row < len(indices):
            index = indices[row]
            menu.add_command(label=f"移出轨道 · {self.data.signals[index].name}", command=lambda: hide(index))
            if self.data.signals[index].kind=="bus":
                from bus_tracks import expand_desktop
                menu.add_command(label="展开总线位",command=lambda:expand_desktop(self,index))
            if self.data.signals[index].kind == "analog":
                menu.add_command(label="设置纵轴…", command=lambda: open_axis(self, index))
            menu.add_separator()
        if self.GUTTER <= event.x <= self.GUTTER + self.width:
            for i, label in enumerate("AB"):
                menu.add_command(label=f"在此放置游标 {label}",
                                 command=lambda i=i: self.place_cursor(i, event.x, event.y))
            menu.add_separator()
        if 0 <= row < len(indices) and self.GUTTER <= event.x <= self.GUTTER + self.width:
            menu.add_command(label="添加命名纵向游标", command=lambda: self.monitors.add(index, "x", self.to_time(event.x)))
            level = self.monitors.y_value(index, self.canvas.canvasy(event.y))
            if level is not None:
                menu.add_command(label="添加命名水平游标", command=lambda: self.monitors.add(index, "y", level))
            menu.add_command(label="游标与监测器…", command=self.monitors.open)
            if index in self.notes.regions:
                drawings = tk.Menu(menu,tearoff=False)
                self.notes.menu_items(drawings,index,event.x,self.canvas.canvasy(event.y))
                menu.add_cascade(label="图形与文字标注",menu=drawings)
            menu.add_separator()
        menu.add_command(label="适合窗口", command=self.fit)
        menu.add_command(label="清除游标", command=self.clear)
        menu.bind("<Unmap>", lambda e: menu.after_idle(menu.destroy))
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()
        return "break"

    def place_cursor(self, index, x, y):
        cursor = self.to_time(x)
        if self.snap.get():
            row = int((self.canvas.canvasy(y) - 43) // self.ROW)
            indices = self.selected_indices()
            if 0 <= row < len(indices):
                times = self.data.signals[indices[row]].time
                i = bisect.bisect_left(times, cursor)
                candidates = times[max(0, i-1):i+1]
                if candidates:
                    cursor = min(candidates, key=lambda t: abs(t-cursor))
        self.active_cursor.set(index)
        self.cursors[index] = cursor
        self.draw_cursors()

    def press(self, event):
        if self.notes.press(event):
            return
        self.cursor_target = hit_cursor(self.cursors, event.x, self.left, self.right,
                                        self.position, self.active_cursor.get())
        self.monitors.drag = self.monitors.nearest(event) if self.cursor_target is None else None
        if self.monitors.drag is not None:
            self.drag = None
            return
        if self.GUTTER <= event.x <= self.GUTTER + self.width:
            self.drag = (event.x, self.left, self.right)

    def motion(self, event):
        if self.notes.move(event):
            return
        if self.box_start is not None:
            return self.box_motion(event)
        if self.monitors.move(event):
            return
        if self.drag is not None:
            x, left, right = self.drag
            if abs(event.x - x) > 3:
                if self.cursor_target is not None:
                    self.place_cursor(self.cursor_target, event.x, event.y)
                    return
                if (left, right) == (self.left, self.right):
                    self.remember_range()
                delta = (x - event.x) * (right - left) / self.width
                if self.log_x.get():
                    shift = (x - event.x) / self.width * (math.log(right) - math.log(left))
                    if not -740 < math.log(left) + shift < math.log(right) + shift < 709:
                        return
                    self.left, self.right = math.exp(math.log(left)+shift), math.exp(math.log(right)+shift)
                else:
                    self.left, self.right = left + delta, right + delta
                self.draw()

    def release(self, event):
        if self.notes.move(event,True):
            return
        if self.box_start is not None:
            return self.box_release(event)
        if self.monitors.move(event):
            self.monitors.drag = None
            return
        if self.drag is not None:
            x, left, right = self.drag
            if self.cursor_target is not None and abs(x - event.x) > 3:
                self.place_cursor(self.cursor_target, event.x, event.y)
            elif abs(x - event.x) <= 3 and (left, right) == (self.left, self.right):
                self.place_cursor(self.active_cursor.get(), event.x, getattr(event, "y", 0))
        self.drag = None
        self.cursor_target = None

    def clear(self):
        self.cursors = [None, None]
        self.cursor_target = None
        self.draw_cursors()

    def draw(self):
        c = self.canvas
        c.delete("all")
        self.monitors.ranges.clear()
        indices = self.selected_indices()
        height = max(c.winfo_height(), 50 + len(indices) * self.ROW)
        c.configure(scrollregion=(0, 0, c.winfo_width(), height))
        for i in range(9):
            x = self.GUTTER + i * self.width / 8
            time = self.axis_value(i / 8)
            grid=self.options.values["grid_brightness"]
            if grid!="off": c.create_line(x,37,x,height,fill="#273749" if grid=="normal" else "#1c2938")
            c.create_text(x, 19, text=f"{time:.5g}", fill="#aabed1")
        c.create_text(15, 19, text=f"{'时间' if self.data.unit in TIME_SCALE else '横轴'} ({self.data.unit})", anchor="w", fill="#aabed1")
        for row, index in enumerate(indices):
            self.draw_signal(self.data.signals[index], row, self.yscales.get(str(index)))
        if not indices:
            c.create_text(self.GUTTER + 12, 65, text="从左侧选择信号", anchor="w", fill="#aabed1")
        self.notes.paint_rows(indices)
        self.draw_cursors()

    def draw_cursors(self):
        self.journal.schedule()
        self.navigation.update(self)
        c = self.canvas
        c.delete("readouts")
        indices = self.selected_indices()
        height = max(c.winfo_height(), 50 + len(indices)*self.ROW)
        for row, index in enumerate(indices):
            readouts = [f"{label}  {self.value_at(self.data.signals[index], cursor)}"
                        for label, cursor in zip("AB", self.cursors) if cursor is not None]
            if readouts:
                c.create_text(15, 73 + row*self.ROW, text="\n".join(readouts), anchor="nw",
                              fill="#aabed1", width=self.GUTTER-24, tags="readouts")
        self.monitors.paint(indices, height)
        labels = []
        for label, timestamp, color in zip("AB", self.cursors, ("#ffdc7a", "#f7a3d7")):
            if timestamp is None:
                continue
            labels.append(f"{label}  {timestamp:.8g} {self.data.unit}")
            if self.left <= timestamp <= self.right:
                x = self.position(timestamp)
                c.create_line(x, 36, x, height, fill=color, dash=(4, 3), tags="readouts")
                c.create_polygon(x-5, 31, x+5, 31, x, 38, fill=color, tags="readouts")
                c.create_text(x + 4, 37, text=label, fill=color, anchor="nw", tags="readouts")
        if all(t is not None for t in self.cursors):
            labels.append(f"Δ(B−A)  {self.cursors[1] - self.cursors[0]:.8g} {self.data.unit}")
        self.status.configure(text="    |    ".join(labels) or f"{len(indices)} 个信号可见　·　点击放置游标，拖动平移，Shift 拖动框选缩放")

    def draw_signal(self, signal, row, y_axis=None):
        c = self.canvas
        top = 43 + row * self.ROW
        bottom = top + self.ROW
        color = self.COLORS[row % len(self.COLORS)]
        name = signal.name if len(signal.name) <= 21 else "…" + signal.name[-20:]
        align=self.options.values["signame_align"]
        xpos,anchor={"left":(15,"w"),"right":(self.GUTTER-6,"e"),"center":(self.GUTTER/2,"center")}[align]
        c.create_text(xpos,top+12,text=name,anchor=anchor,fill=color)
        c.create_line(12, bottom, self.GUTTER + self.width, bottom, fill="#273749")
        times, values = signal.time, signal.values
        if not times:
            return
        lo = max(0, bisect.bisect_right(times, self.left) - 1)
        hi = bisect.bisect_right(times, self.right)
        if y_axis and signal.kind == "analog":
            draw_scaled_analog(self, signal, lo, hi, top, color, y_axis)
            return
        if draw_dense(self, signal, lo, hi, top, color):
            return
        if signal.kind == "analog":
            if self.right < times[0] or self.left > times[-1]:
                return
            self.draw_analog(signal, lo, min(len(times), hi + 1), top, color)
            return
        for i in range(lo, hi):
            x1 = self.position(max(self.left, times[i]))
            end = times[i + 1] if i + 1 < len(times) else self.data.end
            if end < self.left:
                continue
            x2 = self.position(min(self.right, end))
            value = values[i]
            if signal.kind == "digital":
                levels = {"0": top + 82, "1": top + 23}
                y = levels.get(value, top + 53)
                c.create_line(x1, y, x2, y, fill=color, width=2,
                              dash=() if value in levels else (3, 3))
                if i > lo:
                    c.create_line(x1, levels.get(values[i - 1], top + 53), x1, y, fill=color)
            else:
                value = self.bus_label(value,signal)
                c.create_rectangle(x1, top + 32, x2, top + 72, outline=color)
                if x2 - x1 > len(value) * 8 + 6:
                    c.create_text((x1 + x2) / 2, top + 52, text=value, fill=color)

    def mnemonics(self):
        from bus_mnemonic import edit
        return edit(self)

    def bus_label(self, value,signal=None):
        from bus_mnemonic import render
        view=self.runs[self.current][2] or {}
        mapping=view.get("bus_mapping",{}).get(signal.name,{}) if signal is not None else {}
        return render(value,self.radix.get(),mapping)

    def value_at(self, signal, cursor):
        index = bisect.bisect_right(signal.time, cursor) - 1
        if index < 0 or cursor > self.data.end:
            return "—"
        value = signal.values[index]
        if signal.kind != "analog":
            return self.bus_label(value,signal) if signal.kind == "bus" else value
        if cursor == signal.time[index]:
            return f"{value:.6g}" if math.isfinite(value) else "—"
        if index + 1 < len(signal.time):
            ratio = (cursor - signal.time[index]) / (signal.time[index + 1] - signal.time[index])
            value = (1 - ratio) * value + ratio * signal.values[index + 1]
        else:
            return "—"
        return f"{value:.6g}" if math.isfinite(value) else "—"

    def draw_analog(self, signal, lo, hi, top, color):
        times, values = signal.time, signal.values
        visible = [v for v in values[lo:hi] if math.isfinite(v)]
        if not visible:
            return
        minimum, maximum = min(visible), max(visible)
        self.monitors.ranges[id(signal)] = (minimum, maximum)
        magnitude = max(abs(minimum), abs(maximum)) or 1.0
        normalized_minimum = minimum / magnitude
        span = maximum / magnitude - normalized_minimum
        for y, value in ((top + 20, maximum), (top + 83, minimum)):
            self.canvas.create_text(self.GUTTER - 6, y, text=f"{value:.4g}",
                                    anchor="e", fill="#aabed1")
        points = []
        for index in range(lo, hi):
            timestamp, value = times[index], values[index]
            if not math.isfinite(value):
                self.plot_points(points, color)
                points = []
                continue
            clamped = min(self.right, max(self.left, timestamp))
            if clamped != timestamp:
                neighbor = index + (1 if timestamp < self.left else -1)
                if not (lo <= neighbor < hi) or times[neighbor] == timestamp:
                    continue
                other = values[neighbor]
                if not math.isfinite(other):
                    continue
                ratio = (clamped - timestamp) / (times[neighbor] - timestamp)
                value = (1 - ratio) * value + ratio * other
            fraction = (value / magnitude - normalized_minimum) / span if span else 0.5
            y = top + 83 - 63 * fraction
            points.extend((self.position(clamped), y))
        self.plot_points(points, color)

    def plot_points(self, points, color):
        if len(points) == 2:
            x, y = points
            self.canvas.create_oval(x - 2, y - 2, x + 2, y + 2, fill=color, outline="")
        elif points:
            self.canvas.create_line(*points, fill=color, width=2)


def main():
    import argparse
    from batch_tcl import run_script
    parser = argparse.ArgumentParser(prog="Waveform Studio")
    parser.add_argument("-version","--version", action="version", version="Waveform Studio 0.5")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("-ace_no_gui", metavar="SCRIPT")
    mode.add_argument("-ace_perl_gui",metavar="SCRIPT")
    mode.add_argument("-ace_perl_no_gui",metavar="SCRIPT")
    mode.add_argument("-ace_gui","-tcl", metavar="SCRIPT",dest="ace_gui")
    mode.add_argument("-compare", nargs="+", metavar="RULE", help="比较规则和可选输出 CSV")
    mode.add_argument("-c", action="store_true", help="使用已许可的 WaveView 批处理转换为 WDF")
    parser.add_argument("-r", type=int, choices=(0, 1, 2), metavar="MODE")
    parser.add_argument("-ri", metavar="CURRENT_TOLERANCE")
    parser.add_argument("-rv", metavar="VOLTAGE_TOLERANCE")
    converter = parser.add_mutually_exclusive_group()
    converter.add_argument("--vendor-local", action="store_true")
    converter.add_argument("--vendor-ssh", metavar="HOST")
    parser.add_argument("--fail-on-diff", action="store_true")
    parser.add_argument("-ace_cmd_arg", default="", metavar="ARG")
    parser.add_argument("-log",metavar="TCL_LOG")
    parser.add_argument("-spxrc",metavar="PREFERENCES")
    parser.add_argument("-wf", action="append", default=[], metavar="FILE")
    parser.add_argument("-console",action="store_true",help="打开 Tcl 控制台")
    parser.add_argument("-x", metavar="SESSION", help="Waveform Studio .wvs or source-linked WaveView .sx session")
    parser.add_argument("files", nargs="*")
    args = parser.parse_args([a for a in sys.argv[1:] if not a.startswith("-psn_")])
    if args.log and any(p and Path(p).resolve()==Path(args.log).resolve() for p in (args.ace_gui,args.ace_no_gui,args.ace_perl_gui,args.ace_perl_no_gui,args.x,args.spxrc,*args.files,*args.wf)):
        parser.error("日志输出与输入文件重名")
    if args.c:
        from tcl_results import convert_wdf

        if not args.files or args.x or args.wf or not (args.vendor_local or args.vendor_ssh):
            parser.error("-c 需要输入文件及 --vendor-local 或 --vendor-ssh HOST")
        try:
            for path in args.files:
                print(convert_wdf(path, args.r or 0, args.ri, args.rv,
                                  backend="ssh" if args.vendor_ssh else "local", host=args.vendor_ssh))
        except (ValueError, OSError) as exc:
            print(str(exc), file=sys.stderr)
            return 1
        return 0
    if args.r is not None or args.ri or args.rv or args.vendor_local or args.vendor_ssh:
        parser.error("-r/-ri/-rv 和原厂转换主机仅作为 -c 的选项")
    if args.compare:
        from wave_checks import run_file
        from workspace_io import write_text_atomically
        if len(args.compare) > 2:
            parser.error("-compare RULE [OUTPUT.csv]")
        try:
            if len(args.compare) == 2:
                with write_text_atomically(args.compare[1]) as out:
                    ok = run_file(args.compare[0],out)
            else:
                ok = run_file(args.compare[0],sys.stdout)
        except (ValueError, OSError, ArithmeticError,csv.Error) as exc:
            print(str(exc), file=sys.stderr)
            return 1
        return 2 if args.fail_on_diff and not ok else 0
    if args.ace_perl_no_gui:
        from perl_ace import run_perl
        return run_perl(args.ace_perl_no_gui,args.ace_cmd_arg,prefs=args.spxrc,log=args.log)
    if args.ace_no_gui:
        if args.files or args.wf or args.x:
            parser.error("批处理脚本请通过 sx_open_sim_file_read 打开数据文件")
        return run_script(args.ace_no_gui,args.ace_cmd_arg,log=args.log,prefs=args.spxrc)
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        print(f"无法打开图形显示：{exc}",file=sys.stderr)
        if sys.platform.startswith("linux"):
            print("通过 SSH 启动时，请在客户端开启 X11 服务并使用 ssh -Y。",file=sys.stderr)
        return 1
    viewer = Viewer(root)
    if args.log:viewer.journal.configure(args.log)
    if args.spxrc:viewer.options.load(args.spxrc)
    if root.tk.call("tk","windowingsystem")=="aqua":
        def open_documents(*paths):
            for path in paths:
                viewer.open_path(path)
        root.createcommand("::tk::mac::OpenDocument",open_documents)
    if args.x:
        viewer.restore_session(args.x)
    for path in args.wf + args.files:
        viewer.open_path(path)
    if args.console:viewer.script_console()
    if args.ace_perl_gui:
        from perl_ace import run_perl
        if run_perl(args.ace_perl_gui,args.ace_cmd_arg,viewer,prefs=args.spxrc,log=args.log):
            root.destroy()
            return 1
    if args.ace_gui and run_script(args.ace_gui,args.ace_cmd_arg,viewer):
        root.destroy()
        return 1
    root.mainloop()
    return 0


if __name__ == "__main__":
    sys.modules["waveview"] = sys.modules[__name__]
    sys.exit(main())
