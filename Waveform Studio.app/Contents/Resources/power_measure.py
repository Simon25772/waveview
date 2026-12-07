"""Power-domain graphical compression, intercept and spurious-free range."""
import math

from analysis_tools import sample


POWER = {"p1db", "dbcp", "ip2", "ipn", "ip3_sfdr"}
SWITCHES = {"-sfdr", "-useintegnf", "-ylock", "-showyrange", "-showrefyrange"}


def options_dict(options):
    options = iter(options)
    result = {}
    for key in options:
        if key in SWITCHES:
            result[key] = True
        else:
            value = next(options, None)
            if value is None:
                raise ValueError(f"{key} 缺少选项值")
            result[key] = value
    return result


def power_result(op, line, ref, opts, eng, number):
    allowed = {"-x"}
    if op == "dbcp":
        allowed.add("-gaindec")
    if op == "ipn":
        allowed.add("-termorder")
    if op == "ip3_sfdr":
        allowed.update(("-sfdr", "-useintegnf", "-nf", "-inf", "-snr", "-bw"))
    if opts.keys() - allowed:
        raise ValueError("不支持此功率测量选项")
    s = line.signal
    x = number(opts["-x"]) if "-x" in opts else (s.time[0] / 2 + s.time[-1] / 2) * line.scale
    y = sample(s, x / line.scale)
    if not s.time[0] <= x / line.scale <= s.time[-1]:
        raise ValueError("功率锚点超出信号范围")
    if op in ("dbcp", "p1db"):
        decrement = int(number(opts.get("-gaindec", 1)))
        if decrement < 0:
            raise ValueError("增益压缩量须为非负值")
        if x <= 0 or y <= 0 or not math.isfinite(y):
            return "dBCP: "
        gain = y / x * 10 ** (-decrement / 10)
        previous = None
        for t, value in zip(s.time, s.values):
            u = t * line.scale
            if u <= 0 or not math.isfinite(value):
                previous = None
                continue
            delta = value - u * gain
            if delta == 0:
                return f"dBCP: in:{eng(x)} dBCP:{eng(u)},{eng(value)}"
            if previous is not None:
                left, before = previous
                if before > 0 > delta:
                    cross = left + (u - left) * before / (before - delta)
                    return f"dBCP: in:{eng(x)} dBCP:{eng(cross)},{eng(cross * gain)}"
            previous = (u, delta)
        return "dBCP: "
    if ref is None:
        raise ValueError("截点需要同一面板中的参考轨道 -refline")
    # The native fixed-order IP2 command uses the zero-order default. An explicit
    # order of two on IPn measures a physical second-order response.
    order = 3 if op == "ip3_sfdr" else int(opts.get("-termorder", 0))
    if order == 1:
        raise ValueError("平行的一阶外推线没有唯一截点")
    r = sample(ref.signal, x / ref.scale)
    xi = yi = math.nan
    if (ref.signal.time[0] <= x / ref.scale <= ref.signal.time[-1] and
            min(x, y, r) > 0 and all(map(math.isfinite, (x, y, r)))):
        try:
            xi = x * math.exp((math.log(y) - math.log(r)) / (order - 1))
            yi = xi * y / x
        except OverflowError:
            pass
    def fmt(n):
        if not math.isfinite(n):
            return "Nan"
        return f"{n:.3g}" if .01<=abs(n)<1000 else eng(n)
    pt = f"{fmt(xi)},{fmt(yi)}"
    if op != "ip3_sfdr":
        return f"IPn: in:{eng(x)} IPn:{pt}"
    if not opts.get("-sfdr"):
        return f"SFDR: in:{eng(x)} IP3:{pt}"
    if opts.get("-useintegnf"):
        floor = number(opts.get("-inf", 0))
    else:
        bw = number(opts.get("-bw", 1))
        if bw <= 0:
            raise ValueError("噪声带宽须为正值")
        floor = number(opts.get("-nf", 0)) + 20 * math.log10(bw)
    low = -174 + floor + number(opts.get("-snr", 0))
    span = 2 * (xi - low) / 3
    return (f"IP3: in:{eng(x)} IP3:{pt} inUpperLimit:{fmt(low+span)} "
            f"inLowerLimit:{fmt(low) if math.isfinite(span) else 'Nan'} SFDR:{fmt(span)}")


def settings_dialog(parent, operation, submit):
    import tkinter as tk
    from tkinter import messagebox, ttk
    dialog = tk.Toplevel(parent)
    names = {"dbcp":"自定义增益压缩","ipn":"指定阶数的截点","ip3_sfdr":"三阶截点及无杂散动态范围"}
    dialog.title(names[operation])
    dialog.transient(parent.winfo_toplevel())
    body=ttk.Frame(dialog,padding=14)
    body.pack(fill="both",expand=True)
    fields={"dbcp":[("-gaindec","增益压缩量 (dB)","1")],
            "ipn":[("-termorder","外推阶数","2")],
            "ip3_sfdr":[("-nf","噪声系数 (dB)","5"),("-bw","带宽 (Hz)","1e6"),
                         ("-inf","带内积分噪声系数 (dB)","0"),("-snr","信噪比 (dB)","10")]}
    controls={}
    for row,(key,label,initial) in enumerate(fields[operation]):
        ttk.Label(body,text=label).grid(row=row,column=0,sticky="w",pady=3)
        value=tk.StringVar(dialog,initial)
        ttk.Entry(body,textvariable=value,width=15).grid(row=row,column=1,sticky="ew",padx=(12,0))
        controls[key]=value
    integrated=tk.BooleanVar(dialog,False)
    if operation=="ip3_sfdr":
        ttk.Checkbutton(body,text="使用带内积分噪声",variable=integrated).grid(columnspan=2,sticky="w",pady=5)
    def apply():
        try:
            options=[]
            if operation=="ip3_sfdr":
                options.append("-sfdr")
                if integrated.get():
                    options.append("-useintegnf")
            for key,variable in controls.items():
                if operation=="ip3_sfdr" and ((integrated.get() and key in ("-nf","-bw")) or (not integrated.get() and key=="-inf")):
                    continue
                raw=variable.get().strip()
                if not raw:
                    raise ValueError("请填写选用的测量参数")
                options.extend((key,raw))
            submit(tuple(options))
        except ValueError as exc:
            messagebox.showerror(dialog.title(),str(exc),parent=dialog)
            return
        dialog.destroy()
    ttk.Button(body,text="添加测量",command=apply).grid(columnspan=2,sticky="e",pady=(9,0))
    return dialog
