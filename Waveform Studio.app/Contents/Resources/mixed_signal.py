"""Mixed-signal conversions and SPICE/VCD stimulus export."""
import heapq
import math
import re


def threshold_logic(signal, level):
    from waveview import Signal
    if signal.kind != "analog" or not math.isfinite(level):
        raise ValueError("请选择模拟信号并输入有限的阈值。")
    times, values = [], []
    previous = None
    for x, y in zip(signal.time, signal.values):
        state = "x" if not math.isfinite(y) else ("1" if y >= level else "0")
        if not values or state != values[-1]:
            crossing = x
            if previous and math.isfinite(previous[1]) and math.isfinite(y) and previous[1] != y:
                t0, y0 = previous
                crossing = t0 + (x - t0) * ((level - y0) / (y - y0))
            times.append(crossing)
            values.append(state)
        previous = (x, y)
    return Signal(f"{signal.name} ≥ {level:g}", times, values, "digital")


def analog_codes(signal, gain, end):
    from waveview import Signal
    if signal.kind == "analog" or not math.isfinite(gain):
        raise ValueError("请选择数字信号或总线，并输入有限的每码增量。")
    times, values = [], []
    for x, bits in zip(signal.time, signal.values):
        value = math.nan if any(c in "xz" for c in bits) else int(bits, 2) * gain
        if values and times[-1] != x:
            times.append(x)
            values.append(values[-1])
        times.append(x)
        values.append(value)
    if times and times[-1] < end:
        times.append(end)
        values.append(values[-1])
    return Signal(f"{signal.name} × {gain:g}", times, values)


def write_pwl(stream, signal, unit):
    from waveview import TIME_SCALE
    if signal.kind != "analog" or unit not in TIME_SCALE or not signal.time:
        raise ValueError("PWL 需要一个时域模拟信号。")
    if signal.time[0] < 0 or not all(map(math.isfinite, signal.values)):
        raise ValueError("PWL 时间必须非负，所有样本必须是有限数值。")
    stream.write("* Waveform Studio voltage stimulus\nVstim out 0 PWL(\n")
    for x, y in zip(signal.time, signal.values):
        stream.write(f"+ {x * TIME_SCALE[unit]:.17g} {y:.17g}\n")
    stream.write("+ )\n")


def write_vcd(stream, signals, data):
    from waveview import TIME_SCALE
    if data.unit not in TIME_SCALE and data.unit != "ticks":
        raise ValueError("VCD 需要时域数据。")
    if data.start < 0:
        raise ValueError("VCD 时间戳必须非负。")
    if data.unit == "ticks":
        factor = 1
    else:
        factor = round(TIME_SCALE[data.unit] * 1e15)
        stream.write("$timescale 1 fs $end\n")
    stream.write("$scope module traces $end\n")
    events = []
    for i, sig in enumerate(signals):
        reference = re.sub(r"[^a-zA-Z0-9_$]", "_", sig.name)
        kind = "real" if sig.kind == "analog" else "wire"
        width = 64 if kind == "real" else max((len(v) for v in sig.values), default=1)
        stream.write(f"$var {kind} {width} id{i} s{i}_{reference} $end\n")
        if sig.time:
            heapq.heappush(events, (sig.time[0], i, 0))
    stream.write("$upscope $end\n$enddefinitions $end\n")
    last = None
    while events:
        time, i, index = heapq.heappop(events)
        sig = signals[i]
        tick = round(time * factor)
        if tick != last:
            stream.write(f"#{tick}\n")
            last = tick
        value = sig.values[index]
        if sig.kind == "analog":
            stream.write(f"r{value:.17g} id{i}\n")
        elif sig.kind == "bus":
            stream.write(f"b{value} id{i}\n")
        else:
            stream.write(f"{value}id{i}\n")
        index += 1
        if index < len(sig.time):
            heapq.heappush(events, (sig.time[index], i, index))
    end = round(data.end * factor)
    if last != end:
        stream.write(f"#{end}\n")


def logic_stimulus(signal, unit, end, low, high, edge, node="in"):
    """Compose an include file from known scalar logic and set edge duration in seconds."""
    from waveview import TIME_SCALE
    if signal.kind != "digital" or unit not in TIME_SCALE or len(signal.time) == 0:
        raise ValueError("请选择带时间单位的单比特数字信号。")
    if not re.fullmatch(r"[a-zA-Z_][a-zA-Z0-9_.$]*", node):
        raise ValueError("目标网名必须是单个 SPICE 节点名。")
    if not all(map(math.isfinite, (low, high, edge, end))) or edge <= 0 or high <= low:
        raise ValueError("高电平必须大于低电平，边沿时间必须为正。")
    scale = TIME_SCALE[unit]
    previous = None
    points = []
    for tick, bit in zip(signal.time, signal.values):
        if bit == previous:
            continue
        if bit not in {"0", "1"}:
            raise ValueError("驱动含有 X 或 Z，请选用已完全确定的逻辑信号。")
        time = tick * scale
        voltage = low if bit == "0" else high
        if previous is None:
            if tick != 0:
                raise ValueError("驱动必须从零时刻给出明确逻辑电平。")
            points.append((0., voltage))
        else:
            if time < points[-1][0]:
                raise ValueError("数字事件间隔小于边沿时间。")
            if time > points[-1][0]:
                points.append((time, points[-1][1]))
            points.append((time + edge, voltage))
        previous = bit
    if end * scale > points[-1][0]:
        points.append((end * scale, points[-1][1]))
    rows = ["* Waveform Studio digital voltage stimulus", f"Vdigital_bridge {node} 0 PWL("]
    rows.extend(f"+ {time:.17g} {voltage:.17g}" for time, voltage in points)
    rows.append("+ )")
    return "\n".join(rows) + "\n"


def open_logic_stimulus(viewer):
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk
    from text_wave_import import engineering_number
    from workspace_io import write_text_atomically

    data = viewer.data
    signals = [s for s in data.signals if s.kind == "digital"]
    if not signals:
        messagebox.showinfo("数字波形转 SPICE 激励", "请先打开包含单比特信号的数字仿真波形。",
                            parent=viewer.root)
        return
    top = tk.Toplevel(viewer.root)
    top.title("数字波形转 SPICE 激励")
    body = ttk.Frame(top, padding=12)
    body.pack(fill="both", expand=True)
    body.columnconfigure(1, weight=1)
    ttk.Label(body, text="驱动信号").grid(row=0, column=0, sticky="w")
    choice = ttk.Combobox(body, values=[s.name for s in signals], state="readonly", width=30)
    choice.grid(row=0, column=1, sticky="ew")
    picked = {id(data.signals[i]) for i in viewer.selected_indices()}
    choice.current(next((i for i, signal in enumerate(signals) if id(signal) in picked), 0))
    fields = []
    for row, (label, value) in enumerate((("SPICE 目标网", "in"), ("低电平 (V)", "0"),
                                            ("高电平 (V)", "1"), ("边沿时间 (s)", "10p")), 1):
        ttk.Label(body, text=label).grid(row=row, column=0, sticky="w", pady=2)
        field = ttk.Entry(body)
        field.insert(0, value)
        field.grid(row=row, column=1, sticky="ew", pady=2)
        fields.append(field)
    status = tk.StringVar(top)
    ttk.Label(body, textvariable=status, wraplength=360).grid(row=6, columnspan=2, sticky="w")

    def export():
        try:
            text = logic_stimulus(signals[choice.current()], data.unit, data.end,
                                  *(engineering_number(f.get()) for f in fields[1:]),
                                  node=fields[0].get().strip())
            path = filedialog.asksaveasfilename(parent=top, defaultextension=".inc",
                                               filetypes=[("SPICE include", "*.inc")])
            if path:
                with write_text_atomically(path) as stream:
                    stream.write(text)
                status.set(f'在模拟网表中使用 .include "{path}"')
        except (ValueError, OSError) as exc:
            status.set(str(exc))

    ttk.Button(body, text="导出 SPICE 驱动…", command=export).grid(row=5, columnspan=2, sticky="e")
    return top
