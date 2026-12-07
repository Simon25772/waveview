"""ADC ramp code-density and coherent single-tone dynamic characterization."""

import bisect
import csv
import math
import tkinter as tk
from tkinter import filedialog, ttk

from analysis_tools import TIME_SCALE, sample, spectrum
from timing_tools import edge_runs
from workspace_io import write_text_atomically


def require_uniform(times):
    if len(times) < 2:
        raise ValueError("至少需要两个转换样本。")
    dt = (times[-1] - times[0]) / (len(times) - 1)
    if dt <= 0 or not math.isfinite(dt) or any(
            not math.isclose(b - a, dt, rel_tol=1e-5) for a, b in zip(times, times[1:])):
        raise ValueError("ADC 分析需要均匀转换时刻。可用信号 B 的采样时钟上升沿采集 A。")
    return dt


def record_slice(length, offset, count):
    if type(offset) is not int or not 0 <= offset < length:
        raise ValueError("起始样本索引超出所选区间。")
    if count is not None and (type(count) is not int or count<2 or offset+count>length):
        raise ValueError("记录点数须至少为 2，且不能超出所选区间。")
    return slice(offset, None if count is None else offset+count)


def coherent_plan(sample_rate, requested_frequency, count, coprime=True):
    """Choose the nearest admissible single-tone bin, breaking ties toward lower frequency."""
    if type(count) is not int or count<32 or count>262144 or count & (count-1):
        raise ValueError("记录点数须为 32 至 262144 区间内的 2 的幂。")
    if (not math.isfinite(sample_rate) or not math.isfinite(requested_frequency) or
            not 0 < requested_frequency < sample_rate/2):
        raise ValueError("目标频率须大于零且低于采样率的一半。")
    desired=requested_frequency/sample_rate*count
    # For a power-of-two record, exactly the odd bins are coprime to N.
    stride=2 if coprime else 1
    below=1+stride*math.floor((desired-1)/stride)
    valid=[k for k in (below,below+stride) if 0<k<count//2]
    k=min(valid,key=lambda i:(abs(i-desired),i))
    return k,k*(sample_rate/count),count/sample_rate,count//math.gcd(k,count)


def acquire(signal, clock, bounds, clocked, offset=0, count=None):
    if clocked:
        runs, _ = edge_runs(clock, bounds, rising=True)
        groups = [run.edges for run in runs if run.edges]
        if len(groups) != 1:
            raise ValueError("所选区间需要一段连续有效的采样时钟。")
        times = groups[0][record_slice(len(groups[0]),offset,count)]
        values = []
        for t in times:
            if signal.kind == "analog":
                value = sample(signal, t)
            else:
                i = bisect.bisect_right(signal.time, t) - 1
                bits = signal.values[i] if i >= 0 else ""
                value = int(bits, 2) if bits and all(c in "01" for c in bits) else math.nan
            values.append(value)
    else:
        if signal.kind != "analog":
            raise ValueError("数字总线为事件序列。请选择用 B 的时钟上升沿采样。")
        i = bisect.bisect_left(signal.time, bounds[0])
        end = bisect.bisect_right(signal.time, bounds[1])
        selected=record_slice(end-i,offset,count)
        first=i+selected.start
        stop=end if selected.stop is None else i+selected.stop
        times, values = signal.time[first:stop], signal.values[first:stop]
    require_uniform(times)
    if any(not math.isfinite(v) for v in values):
        raise ValueError("转换样本包含未知数值或超出 A 的有效范围。")
    return times, values


def uniform_acquire(signal,bounds,unit,count,rate=None):
    """Use start and Fs, or place N points in the half-open interval [start, stop)."""
    if type(count) is not int or not 2<=count<=262144:
        raise ValueError("固定采样需要 2 至 262144 个采样点。")
    start,stop=bounds
    if rate is None:
        step=(stop-start)/count
    else:
        if rate<=0 or not math.isfinite(rate) or unit not in TIME_SCALE:
            raise ValueError("采样率须为正且数据须有时间单位。")
        step=1/(rate*TIME_SCALE[unit])
    if step<=0 or start+step<=start or not math.isfinite(step):
        raise ValueError("采样时间步长超出横轴分辨率。")
    times=[start+i*step for i in range(count)]
    if times[-1]>stop and not math.isclose(times[-1],stop,rel_tol=8e-15):
        raise ValueError("采样率和 N 产生的记录超出停止时间。")
    if signal.kind=="analog":
        values=[sample(signal,x) for x in times]
    elif signal.kind in ("digital","bus"):
        values=[]
        for x in times:
            index=bisect.bisect_right(signal.time,x)-1
            word=signal.values[index] if index>=0 else ""
            values.append(int(word,2) if word and all(c in "01" for c in word) else math.nan)
    else:
        raise ValueError("采样需要实数模拟量或数字量。")
    if not all(math.isfinite(v) for v in values):
        raise ValueError("采样时刻含未知值或超出输入信号范围。")
    return times,values


def ramp_linearity(samples, bits):
    if type(bits) is not int or not 2 <= bits <= 16:
        raise ValueError("斜坡测试支持 2 至 16 位无符号整数码。")
    size = 1 << bits
    counts = [0] * size
    for v in samples:
        if not math.isfinite(v) or v != round(v) or not 0 <= v < size:
            raise ValueError(f"需要 0 至 {size-1} 的整数码，请确认位数和输入信号。")
        counts[int(v)] += 1
    interior_hits = sum(counts[1:-1])
    if not counts[0] or not counts[-1] or not interior_hits:
        raise ValueError("满量程均匀斜坡必须命中最小码、最大码和内部码。")
    interior_codes = size - 2
    mean = interior_hits / interior_codes
    dnl = [count / mean - 1. for count in counts[1:-1]]
    # Exact integer cumulative counts avoid accumulating per-bin roundoff.
    cumulative = 0
    inl = []
    for k, count in enumerate(counts[1:-1], start=1):
        cumulative += count
        inl.append(cumulative * interior_codes / interior_hits - k)
    return counts, dnl, inl


def db_ratio(numerator, denominator):
    if denominator == 0:
        return math.inf if numerator else math.nan
    if numerator == 0:
        return -math.inf
    return 10 * (math.log10(numerator) - math.log10(denominator))


def dynamic_metrics(times, samples, unit, order=5, fundamental=None, spectra=None):
    from waveview import Signal
    if unit not in TIME_SCALE:
        raise ValueError("频谱测试需要已知时间单位。")
    n = len(times)
    if n != len(samples) or n < 32 or n > 262144 or n & (n - 1):
        raise ValueError("相干频谱测试要求连续的 2 的幂个样本，范围为 32 至 262144。")
    if type(order) is not int or not 2 <= order <= 20:
        raise ValueError("最高谐波阶数范围为 2 至 20。")
    require_uniform(times)
    if not all(math.isfinite(y) for y in samples):
        raise ValueError("相干频谱测试不支持未知样本。")
    # Remove the mean to limit numerical contamination from DC offset.
    baseline = math.fsum(samples) / n
    centered = Signal("ADC", times, [y - baseline for y in samples])
    trace = spectrum(centered, (times[0], times[-1]), unit, "矩形窗").signals[0]
    nyquist = n // 2
    if fundamental is None:
        fundamental = max(range(1, nyquist), key=trace.values.__getitem__)
    if type(fundamental) is not int or not 1 <= fundamental < nyquist:
        raise ValueError("基波频点必须位于直流与奈奎斯特之间。")
    scale = max(trace.values[1:])
    if not scale or not trace.values[fundamental]:
        raise ValueError("该记录中没有可测基波。")
    powers = [(v / scale)**2 / 2 for v in trace.values]
    powers[-1] *= 2  # A Nyquist bin is real-only and not doubled in the amplitude spectrum.
    harmonics = set()
    for h in range(2, order + 1):
        k = h * fundamental % n
        k = min(k, n - k)
        if k in (0, fundamental) or k in harmonics:
            raise ValueError("谐波折叠到直流、基波或其它待测谐波。请降低最高阶数或改用互质周期数。")
        harmonics.add(k)
    noise_bins = [k for k in range(1, nyquist + 1) if k != fundamental and k not in harmonics]
    if len(noise_bins) < 4:
        raise ValueError("剩余噪声频点不足，请延长记录或降低最高阶数。")
    fund = powers[fundamental]
    noise = math.fsum(powers[k] for k in noise_bins)
    distortion = math.fsum(powers[k] for k in harmonics)
    spur_bin = max((k for k in range(1, nyquist + 1) if k != fundamental), key=powers.__getitem__)
    sinad = db_ratio(fund, noise + distortion)
    adjacent = sum(powers[k] for k in (fundamental - 1, fundamental + 1) if k in noise_bins)
    rows = [
        ("记录样本数", n, ""), ("采样率", n * trace.time[1], "Hz"),
        ("基波频点", fundamental, "bin"), ("基波频率", trace.time[fundamental], "Hz"),
        ("直流分量", baseline, ""), ("基波峰值幅度", trace.values[fundamental], ""),
        ("SNR", db_ratio(fund, noise), "dB"), ("THD", db_ratio(distortion, fund), "dBc"),
        ("SINAD", sinad, "dB"), ("SFDR", db_ratio(fund, powers[spur_bin]), "dBc"),
        ("最大杂散频率", trace.time[spur_bin], "Hz"), ("ENOB（满量程正弦）", (sinad - 1.76) / 6.02, "bit"),
        ("基波相邻非谐波功率", db_ratio(adjacent, fund), "dBc")]
    if spectra is not None:spectra.append(trace)
    return rows, sorted(harmonics)


def add_adc_tab(book, viewer, data, context, selectors, scope):
    from adc_report import ADCReport, dynamic_graphs, static_graphs, load_setup, save_setup, show_dashboard
    tab = ttk.Frame(book, padding=9)
    book.add(tab, text="ADC")
    controls = ttk.Frame(tab)
    controls.pack(fill="x")
    mode = ttk.Combobox(controls, state="readonly", width=18,
                        values=("斜坡码密度 DNL / INL", "相干单音频谱"))
    mode.current(0)
    mode.grid(row=0, column=0, columnspan=2, sticky="w", pady=3)
    source = ttk.Combobox(controls, state="readonly", width=24,
                          values=("A 的等间隔模拟样本", "在 B 上升沿采样 A", "按时长或采样率采样 A"))
    source.current(0)
    source.grid(row=0, column=2, columnspan=2, sticky="w", padx=8)
    def field(row, col, title, default):
        ttk.Label(controls, text=title).grid(row=row, column=col, sticky="w")
        box = ttk.Entry(controls, width=7)
        box.insert(0, default)
        box.grid(row=row, column=col+1, sticky="w", padx=4)
        return box
    bits = field(1, 0, "ADC 位数", "8")
    order = field(1, 2, "最高谐波", "5")
    fund = field(2, 0, "基波 bin（空为最强）", "")
    offset = field(2, 2, "起始样本索引", "0")
    count = field(3, 0, "记录点数（空为全部）", "")
    start = field(4, 0, f"起点 ({data.unit})", "")
    stop = field(4, 2, f"终点 ({data.unit})", "")
    rate = field(5, 0, "采样率 (Hz，可留空)", "")
    setting = tk.StringVar(tab)
    status = tk.StringVar(tab)
    ttk.Label(tab, textvariable=setting, wraplength=595).pack(fill="x", pady=5)
    table = ttk.Treeview(tab, columns=("metric", "value", "unit"), show="headings", height=6)
    for col, title, width in (("metric","测量项",180),("value","值",140),("unit","单位",75)):
        table.heading(col, text=title)
        table.column(col, width=width, anchor="w")
    box = ttk.Frame(tab)
    box.pack(side="bottom", fill="x")
    ttk.Label(box, textvariable=status, wraplength=575).pack(fill="x", pady=4)
    actions = ttk.Frame(box)
    actions.pack(anchor="w")
    list_frame = ttk.Frame(tab)
    list_frame.pack(fill="both", expand=True)
    scroll = ttk.Scrollbar(list_frame, command=table.yview)
    table.configure(yscrollcommand=scroll.set)
    scroll.pack(side="right", fill="y")
    table.pack(in_=list_frame, side="left", fill="both", expand=True)

    def update_mode(event=None):
        linear = mode.current() == 0
        bits.configure(state="normal" if linear else "disabled")
        order.configure(state="disabled" if linear else "normal")
        fund.configure(state="disabled" if linear else "normal")
        plot.configure(state="normal" if linear else "disabled")
        rate.configure(state="normal" if source.current()==2 else "disabled")
        offset.configure(state="disabled" if source.current()==2 else "normal")
        table.delete(*table.get_children())
        status.set("")
        sampling = ("B 使用自动中点阈值；取上升沿处的 A，数字值取同一时刻的最终状态。"
                    if source.current() == 1 else "固定采样按 N 与采样率计算时刻，或将起止区间分为 N 份，取每份左端点。"
                    if source.current()==2 else "")
        setting.set(sampling + ("使用完整、匀速的满量程线性斜坡。排除首尾饱和码，以内部平均计数归一化 DNL。"
                    "INL 为各内部码上边界的端点拟合误差。"
                    if linear else "输入须为相干采样的单音，使用矩形窗、原始采样点和完整奈奎斯特带宽。排除直流，"
                    "SNR 扣除所选谐波，SINAD 与 SFDR 包含谐波。ENOB 按满量程正弦计算。"))

    def read():
        try:
            if data.unit not in TIME_SCALE and data.unit != "ticks":
                raise ValueError("ADC 需要时域转换数据。")
            (a, b), bounds = context()
            left=float(start.get()) if start.get().strip() else bounds[0]
            right=float(stop.get()) if stop.get().strip() else bounds[1]
            if not bounds[0]<=left<=right<=bounds[1]:
                raise ValueError("输入采样区间须位于所选分析区间内。")
            bounds=left,right
            size=int(count.get()) if count.get().strip() else None
            if source.current()==2:
                times,values=uniform_acquire(a,bounds,data.unit,size,float(rate.get()) if rate.get().strip() else None)
            else:
                times,values=acquire(a,b,bounds,source.current()==1,int(offset.get()),size)
            details = (f"{a.name} · {source.get()}" +
                       (f" ({b.name})" if source.current() == 1 else "") +
                       f" · {times[0]:.8g}…{times[-1]:.8g} {data.unit}")
            if mode.current() == 0:
                counts, dnl, inl = ramp_linearity(values, int(bits.get()))
                hits = sum(counts[1:-1]) / len(dnl)
                rows = [("转换样本数", len(values), ""), ("内部平均命中数", hits, "次/码"),
                        ("未命中的内部码", counts[1:-1].count(0), ""),
                        ("最小 DNL", min(dnl), "LSB"), ("最大 DNL", max(dnl), "LSB"),
                        ("最小 INL", min([0, *inl]), "LSB"), ("最大 INL", max([0, *inl]), "LSB")]
                if hits < 10:
                    details += " · 每码平均命中少于 10 次，计数分辨率较低"
                result = counts, dnl, inl
                graphs=static_graphs(times,values,data.unit,result)
            else:
                k = int(fund.get()) if fund.get().strip() else None
                spectra=[]
                rows, bins = dynamic_metrics(times, values, data.unit, int(order.get()), k,spectra)
                details += f" · 谐波 bin {', '.join(map(str,bins))}"
                if rows[-1][1] > -30:
                    details += " · 基波邻频功率较高，请核对相干性或邻近杂散"
                metrics = {name: value for name, value, _ in rows}
                if metrics["SNR"] > 240 or metrics["THD"] < -240:
                    details += " · 噪声或谐波接近数值计算底限"
                result = None
                graphs=dynamic_graphs(times,values,data.unit,spectra[0],rows)
            viewer._adc_report=ADCReport(details,rows,graphs)
            dashboard=getattr(viewer,"_adc_dashboard",None)
            if dashboard and dashboard.window.winfo_exists():dashboard.update(viewer._adc_report)
            status.set(details)
            return rows, result, details
        except (ValueError, ArithmeticError) as exc:
            status.set(str(exc))
            return [], None, ""

    def compute():
        table.delete(*table.get_children())
        rows, result, details = read()
        for name, val, unit in rows:
            table.insert("", "end", values=(name, f"{val:.9g}", unit))
        return rows, result, details

    def show_curves():
        from waveview import Dataset, Signal
        _, result, details = compute()
        if result:
            counts, dnl, inl = result
            codes = list(range(len(counts)))
            viewer.load(Dataset([Signal("命中数", codes, counts),
                                 Signal("DNL (LSB)", codes[1:-1], dnl),
                                 Signal("INL · 码上边界 (LSB)", codes[1:-1], inl)],
                                0, codes[-1], "code"), f"ADC 线性度 · {details}")
            tab.winfo_toplevel().destroy()

    def export():
        rows, result, details = compute()
        if not rows:
            return
        path = filedialog.asksaveasfilename(parent=tab, defaultextension=".csv", filetypes=[("CSV", "*.csv")])
        if path:
            try:
                with write_text_atomically(path, encoding="utf-8-sig") as stream:
                    writer = csv.writer(stream)
                    writer.writerow(["设置",details])
                    writer.writerow(["测量项","值","单位"])
                    writer.writerows(rows)
                    if result:
                        counts, dnl, inl = result
                        writer.writerow(["码","命中数","DNL (LSB)","上边界 INL (LSB)"])
                        writer.writerows((k,h,dnl[k-1] if 0<k<len(counts)-1 else "",
                                          inl[k-1] if 0<k<len(counts)-1 else "") for k,h in enumerate(counts))
            except OSError as exc:
                status.set(str(exc))

    def plan_record():
        win=tk.Toplevel(tab)
        win.title("相干采样规划")
        body=ttk.Frame(win,padding=12)
        body.pack(fill="both",expand=True)
        variables=[]
        # An available capture supplies the initial sample rate.
        sample_rate=""
        try:
            (a,b),bounds=context()
            times,_=acquire(a,b,bounds,source.current()==1,int(offset.get()),2)
            sample_rate=f"{1/((times[1]-times[0])*TIME_SCALE[data.unit]):.12g}"
        except (KeyError,ValueError,ArithmeticError):
            pass
        for i,(label,initial) in enumerate((("采样率 (Hz)",sample_rate),("目标输入频率 (Hz)",""),
                                            ("记录点数 N",count.get() or "1024"))):
            ttk.Label(body,text=label).grid(row=i,column=0,sticky="w")
            value=tk.StringVar(win,value=initial)
            variables.append(value)
            ttk.Entry(body,textvariable=value).grid(row=i,column=1)
        coprime=tk.BooleanVar(win,value=True)
        ttk.Checkbutton(body,text="周期数与 N 互质，覆盖全部采样相位",variable=coprime).grid(
            row=3,columnspan=2,sticky="w",pady=5)
        summary=tk.StringVar(win)
        ttk.Label(body,textvariable=summary,wraplength=340).grid(row=4,columnspan=2,sticky="w")
        def calculate(apply=False):
            try:
                fs=float(variables[0].get())
                n=int(variables[2].get())
                k,freq,duration,phases=coherent_plan(fs,float(variables[1].get()),n,coprime.get())
                message=(f"输入频率 {freq:.12g} Hz，基波 bin {k}，记录时长 {duration:.8g} s，"
                         f"覆盖 {phases} 个采样相位。")
                summary.set(message)
                if apply:
                    mode.current(1)
                    update_mode()
                    for entry,value in ((fund,k),(count,n)):
                        entry.delete(0,"end")
                        entry.insert(0,str(value))
                    status.set(message)
                    win.destroy()
            except (ValueError,ArithmeticError) as exc:
                summary.set(str(exc))
        ttk.Button(body,text="计算频率",command=calculate).grid(row=5,column=0)
        ttk.Button(body,text="应用 N 与基波 bin",command=lambda:calculate(True)).grid(row=5,column=1)

    mode_keys=("ramp","sine")
    sample_keys=("samples","clock","uniform")
    entries={"bits":bits,"order":order,"fundamental":fund,"offset":offset,"count":count,
             "start":start,"stop":stop,"rate":rate}

    def save_inputs():
        try:
            (a,b),_=context()
            settings={key:widget.get().strip() for key,widget in entries.items()}
            settings.update(mode=mode_keys[mode.current()],sampling=sample_keys[source.current()],
                            input=a.name,clock=b.name,scope=scope.get(),unit=data.unit)
            path=filedialog.asksaveasfilename(parent=tab,defaultextension=".ini",
                                              filetypes=[("Waveform Studio ADC INI","*.ini")])
            if path:
                save_setup(path,settings)
                status.set("已保存 ADC 采样与分析设置。")
        except (OSError,ValueError) as exc:status.set(str(exc))

    def restore_inputs():
        try:
            path=filedialog.askopenfilename(parent=tab,filetypes=[("Waveform Studio ADC INI","*.ini")])
            if not path:return
            if viewer.data is not data:raise ValueError("请为当前数据集重新打开 ADC 分析。")
            settings=load_setup(path)
            if settings["unit"]!=data.unit:raise ValueError("ADC 设置的横轴单位与当前数据集不匹配。")
            if settings["scope"] not in ("全部数据","可见区间","游标 A 与 B 之间"):
                raise ValueError("ADC 设置指定的分析区间类型无效。")
            indices=[]
            for key in ("input","clock"):
                exact=[i for i,s in enumerate(data.signals) if s.name==settings[key]]
                if len(exact)!=1:
                    if key=="clock" and settings["sampling"]!="clock":
                        indices.append(selectors[1].current())
                        continue
                    raise ValueError(f"在当前数据中找不到唯一信号 {settings[key]}。")
                indices.append(exact[0])
            for selector,index in zip(selectors,indices):selector.current(index)
            mode.current(mode_keys.index(settings["mode"]))
            source.current(sample_keys.index(settings["sampling"]))
            scope.set(settings["scope"])
            for key,widget in entries.items():
                widget.configure(state="normal")
                widget.delete(0,"end")
                widget.insert(0,settings[key])
            update_mode()
            status.set("已恢复 ADC 设置，可计算当前数据集。")
        except (OSError,ValueError) as exc:status.set(str(exc))

    def chart():
        rows,_,_=compute()
        if rows:show_dashboard(viewer)

    ttk.Button(controls,text="相干采样规划…",command=plan_record).grid(row=3,column=2,columnspan=2,sticky="w")
    ttk.Button(actions, text="计算 ADC 指标", command=compute).pack(side="left")
    plot = ttk.Button(actions, text="打开逐码曲线", command=show_curves)
    plot.pack(side="left", padx=6)
    ttk.Button(actions, text="导出 ADC CSV…", command=export).pack(side="left")
    ttk.Button(actions,text="结果图…",command=chart).pack(side="left",padx=4)
    setup=ttk.Menubutton(actions,text="设置")
    menu=tk.Menu(setup,tearoff=False)
    menu.add_command(label="保存 ADC 设置…",command=save_inputs)
    menu.add_command(label="恢复 ADC 设置…",command=restore_inputs)
    setup.configure(menu=menu)
    setup.pack(side="left")
    mode.bind("<<ComboboxSelected>>", update_mode)
    source.bind("<<ComboboxSelected>>", update_mode)
    update_mode()
