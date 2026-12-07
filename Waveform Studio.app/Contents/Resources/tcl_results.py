"""ACE result-file reload, hierarchy inspection and waveform persistence."""

from dataclasses import dataclass, field
from fnmatch import fnmatchcase
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
from tempfile import TemporaryDirectory

from file_input import load_plots
from mixed_signal import write_vcd
from text_wave_import import engineering_number
from workspace_io import export_samples, write_text_atomically


def convert_wdf(path, mode=0, current=None, voltage=None, *, backend="local", host=None):
    """Run the licensed WaveView batch compressor on source bytes."""
    from simulation_formats import _converter, _convert_via_ssh, _execute

    source = Path(path).expanduser().resolve()
    if not source.is_file():
        raise ValueError(f"找不到波形：{path}")
    if backend not in ("local", "ssh") or (backend == "ssh" and not host):
        raise ValueError("请明确选择本机或 SSH 原厂转换器。")
    if source.suffix.lower() == ".wdf":
        raise ValueError("WDF 批处理需要待转换的波形作为输入。")
    if mode not in (0, 1, 2):
        raise ValueError("压缩模式必须为 0、1 或 2。")
    options = ["-c", "-r", str(mode)]
    for flag, value in (("-ri", current), ("-rv", voltage)):
        if value is not None:
            tolerance = engineering_number(value)
            if tolerance < 0 or not math.isfinite(tolerance):
                raise ValueError("压缩容差必须为非负有限数值。")
            options.extend((flag, value))
    target = source.with_name(source.name + ".wdf")
    with TemporaryDirectory(prefix=".wvs-compress-", dir=target.parent) as folder:
        folder = Path(folder)
        temporary = folder / target.name
        if backend == "ssh":
            _convert_via_ssh(host, [source], ["wv", *options, "./" + source.name], temporary)
        else:
            executable = _converter("wv")
            if not executable:
                raise ValueError("本机未配置已许可的原厂 WaveView。")
            shutil.copyfile(source, folder / source.name)
            _execute([executable, *options, "./" + source.name], cwd=folder, stdout=subprocess.DEVNULL)
        with temporary.open("rb") as binary:
            if not binary.read(8).startswith(b"WDF"):
                raise ValueError("原厂批处理未生成有效的 WDF 文件。")
        os.replace(temporary, target)
    return target


@dataclass
class Writer:
    path: Path
    data: object = None
    signals: list = field(default_factory=list)
    vendor: tuple | None = None


def reduced_samples(signal, tolerance):
    """Keep endpoints and recursive maximum vertical-error points."""
    count = len(signal.time)
    if tolerance <= 0 or count < 3 or signal.kind != "analog":
        return signal.time, signal.values
    retained = set()
    first = None

    def reduce_run(start, stop):
        retained.update((start, stop))
        pending = [(start, stop)]
        while pending:
            left, right = pending.pop()
            if right <= left + 1:
                continue
            xa, xb = signal.time[left], signal.time[right]
            ya, yb = signal.values[left], signal.values[right]
            worst = tolerance
            knot = None
            for index in range(left + 1, right):
                phase = (signal.time[index] - xa) / (xb - xa)
                expected = (1 - phase) * ya + phase * yb
                error = abs(signal.values[index] - expected)
                roundoff = max(math.ulp(expected), math.ulp(signal.values[index]))
                if error > worst or (knot is None and math.isclose(error, tolerance, abs_tol=2 * roundoff,
                                                                    rel_tol=1e-14)):
                    worst, knot = error, index
            if knot is not None:
                retained.add(knot)
                pending.append((left, knot))
                pending.append((knot, right))

    for index, (x, y) in enumerate(zip(signal.time, signal.values)):
        if not math.isfinite(y):
            if first is not None:
                reduce_run(first, index - 1)
                first = None
            retained.add(index)
        elif first is None:
            first = index
        elif x <= signal.time[index - 1]:
            reduce_run(first, index - 1)
            first = index
    if first is not None:
        reduce_run(first, count - 1)
    ordered = sorted(retained)
    return [signal.time[index] for index in ordered], [signal.values[index] for index in ordered]


class ResultCommands:
    def __init__(self, engine):
        self.engine = engine
        self.directories = ()
        self.writers = {}
        self.reports = {}
        self.vendor_backend = None
        self.sequence = 0
        names = {
            "sx_open_sim_file_read": self.open,
            "sx_open_wdf": self.open,
            "sx_close_sim_file": self.close,
            "sx_close_wdf": self.close,
            "sx_set_data_directory": self.data_directories,
            "sx_get_current_result_dir": self.result_directory,
            "sx_selected_sim_file": self.selected,
            "sx_reload": self.reload_current,
            "sx_reload_wdf": self.reload,
            "sx_dump_hier": self.hierarchy,
            "sx_reduce": self.reduce,
            "sx_get_op_parameters": self.op_parameters,
            "sx_get_op_values": self.op_values,
            "sx_get_op_value": self.op_value,
            "sx_open_sim_file_write": self.open_writer,
            "sx_save_signal": self.save_signal,
            "sx_export_fsdb": self.export_fsdb,
            "sx_write_open": self.native_open_writer,
            "sx_write_add_signal": self.native_add_signal,
            "sx_write_close": self.close_writer,
            "sx_open_err_file": self.open_error_report,
            "wvs_error_report_rows": self.error_rows,
            "wvs_vendor_backend": self.configure_vendor,
            "wvs_write_vendor_waveforms": self.write_vendor,
            "sx_is_obj": self.is_object,
        }
        for name, function in names.items():
            engine.register(name, function)

    def is_object(self, handle):
        return int(handle in self.writers or handle in self.reports or handle in self.engine.scanner.scans or handle in self.engine.eyes.objects or handle in self.engine.eyes.cursors
                   or self.engine.charts.contains(handle) or self.engine.design.is_object(handle))

    def configure_vendor(self, mode=None, host=None):
        if mode is None:
            return self.vendor_backend or ("off",)
        if mode == "off" and host is None:
            self.vendor_backend = None
        elif mode == "local" and host is None:
            self.vendor_backend = ("local",)
        elif mode == "ssh" and host:
            from simulation_formats import _HOST
            if not _HOST.fullmatch(host):
                raise ValueError("SSH 主机应为已授权的 SSH 别名或 user@host。")
            self.vendor_backend = ("ssh", host)
        else:
            raise ValueError("使用 wvs_vendor_backend off、local 或 ssh 主机。")

    def vendor_host(self):
        if self.vendor_backend is None:
            raise ValueError("请使用 wvs_vendor_backend 显式选择有授权的原厂转换器。")
        return self.vendor_backend[1] if self.vendor_backend[0] == "ssh" else None

    def open_error_report(self, path):
        from error_report import open_error_report, read_error_report

        records = read_error_report(path)
        if self.engine.viewer is not None:
            open_error_report(self.engine.viewer, path, diagnostics=records)
        self.sequence += 1
        handle = f"wvs_report_{self.sequence}"
        self.reports[handle] = records
        return handle

    def error_rows(self, handle):
        return tuple((row.number, row.category, row.signal, row.reference, row.time_unit,
                      "" if row.time is None else row.time, "" if row.reference_time is None else row.reference_time,
                      row.detail) for row in self.reports[handle])

    def data_directories(self, *values):
        if not values:
            raise ValueError("请提供一个或多个数据目录。")
        paths = tuple(Path(value).expanduser().resolve() for value in values)
        if not all(path.is_dir() for path in paths):
            raise ValueError("指定的一个或多个数据目录不存在。")
        self.directories = tuple(dict.fromkeys(paths))

    def open(self, path):
        candidate = Path(path).expanduser()
        if not candidate.is_file() and not candidate.is_absolute():
            for directory in self.directories:
                if (directory / candidate).is_file():
                    candidate = directory / candidate
                    break
        return self.engine.sources.open(str(candidate))

    def result_directory(self):
        handle = self.engine.current
        if handle:
            path = self.engine.files[handle].path
            if path.is_file():
                return str(path.resolve().parent)
        if self.directories:
            return str(self.directories[0])
        raise ValueError("当前没有关联仿真结果目录的文件。")

    def selected(self):
        viewer = self.engine.viewer
        if viewer is None:
            return "NULL"
        for key, file in self.engine.files.items():
            if viewer.data is file.data:
                return self.engine.sources.group(key)[0]
        return "NULL"

    @staticmethod
    def _matching(existing, fresh):
        exact = [(title, data) for title, data in fresh
                 if title == existing.title or title and existing.title.endswith(" · " + title)]
        if exact:
            fresh = exact
        if existing.data.sweep_parameters:
            fresh = [(title, data) for title, data in fresh if data.sweep_parameters == existing.data.sweep_parameters]
        if len(fresh) != 1:
            raise ValueError(f"仿真文件的分析或扫描条件有变化：{existing.title}。")
        return fresh[0][1]

    @staticmethod
    def _ordered(existing, fresh):
        original=[s for s in existing.signals if not getattr(s,"calculated_snapshot",False)]
        before = [(signal.name, signal.kind) for signal in original]
        after = [(signal.name, signal.kind) for signal in fresh.signals]
        if before == after and existing.unit == fresh.unit:
            sequence=iter(fresh.signals)
            return [s if getattr(s,"calculated_snapshot",False) else next(sequence) for s in existing.signals]
        if (existing.unit != fresh.unit or len(before) != len(after) or len(set(before)) != len(before)
                or set(before) != set(after)):
            raise ValueError("仿真源的信号名称、类型或单位改变；请重新打开以创建新的一组句柄。")
        by_name = dict(zip(after, fresh.signals))
        return [s if getattr(s,"calculated_snapshot",False) else by_name[(s.name,s.kind)] for s in existing.signals]

    def reload_current(self):
        if self.engine.current is not None:
            self.reload(self.engine.current)

    def reload(self, handle):
        key = self.engine.sources.source(handle)
        file = self.engine.files[key]
        if not file.path.is_file():
            raise ValueError("当前波形没有可重载的本地源文件。")
        plots = load_plots(file.path)
        pending = []
        for associated in self.engine.files.values():
            if associated.path == file.path:
                new = self._matching(associated, plots)
                pending.append((associated.data, new, self._ordered(associated.data, new)))
        for data, fresh, signals in pending:
            for previous, updated in zip(data.signals, signals):
                previous.time, previous.values = updated.time, updated.values
            data.start=min([fresh.start]+[s.time[0] for s in data.signals if s.time and getattr(s,"calculated_snapshot",False)])
            data.end=max([fresh.end]+[s.time[-1] for s in data.signals if s.time and getattr(s,"calculated_snapshot",False)])
            if hasattr(fresh, "operating_points"):
                data.operating_points = fresh.operating_points
        viewer = self.engine.viewer
        if viewer is not None and any(viewer.data is data for data, _, _ in pending):
            viewer.draw()
        return self.engine.sources.group(key)[0]

    def _op(self, handle, instance):
        key = self.engine.sources.source(handle)
        reports = getattr(self.engine.files[key].data, "operating_points", {})
        return next((fields for name, fields in reports.items() if name.casefold() == instance.casefold()), {})

    def op_parameters(self, handle, instance):
        return tuple(self._op(handle, instance))

    def op_values(self, handle, instance):
        return tuple("NaN" if math.isnan(prop.value) else prop.value for prop in self._op(handle, instance).values())

    def op_value(self, handle, instance, parameter):
        for name, prop in self._op(handle, instance).items():
            if name.casefold() == parameter.casefold():
                return "NaN" if math.isnan(prop.value) else prop.value
        return ""

    def hierarchy(self, handle, output=None):
        key = self.engine.sources.source(handle)
        result = {}
        file = self.engine.files[key]
        for signal in file.data.signals:
            name = re.sub(r"\s+·\s+.*$", "", signal.name)
            wrapped = re.fullmatch(r"[vi]\((.*)\)", name, flags=re.I)
            if wrapped:
                name = wrapped[1]
            words = [word for word in re.split(r"[./]", name) if word]
            for count in range(1, len(words)):
                result.setdefault("/".join(words[:count]), None)
        if output is None:
            return tuple(result)
        with write_text_atomically(output) as stream:
            for scope in result:
                stream.write(scope + "\n")

    def reduce(self, wave, tolerance):
        from waveview import Dataset, Signal

        handle = self.engine.scanner.resolve(wave)
        origin = self.engine.file_of(handle)
        signal = self.engine.signal(handle)
        threshold = engineering_number(tolerance)
        if not math.isfinite(threshold):
            raise ValueError("波形降采样容差必须为有限数值。")
        times, values = reduced_samples(signal, threshold)
        if handle in self.engine.scanner.widths:
            times, values = tuple(times), tuple(values)
        data = Dataset([Signal(signal.name, times, values, signal.kind)],
                       origin.data.start, origin.data.end, origin.data.unit)
        target = self.engine.add(Path("USER"), "USER", data)
        return self.engine.first_wave(target)

    def open_writer(self, path):
        output = Path(path).expanduser().resolve()
        suffix = output.suffix.lower()
        if suffix in (".wdf", ".fsdb"):
            return self._open_writer(output, (suffix, self.vendor_host()))
        if suffix not in (".csv", ".vcd"):
            raise ValueError("本地写入支持 .csv 和 .vcd。WDF/FSDB 请使用 wvs_write_vendor_waveforms。")
        return self._open_writer(output)

    def native_open_writer(self, path):
        return self._open_writer(Path(path).expanduser().resolve(), (".wdf", self.vendor_host()))

    def _open_writer(self, output, vendor=None):
        if not output.parent.is_dir() or output.is_dir():
            raise ValueError("输出目录不存在，或指定路径不是文件。")
        self.sequence += 1
        key = f"wvs_writer_{self.sequence}"
        self.writers[key] = Writer(output, vendor=vendor)
        return key

    def native_add_signal(self, target, wave):
        self.save_signal(target, wave)

    def close_writer(self, handle):
        if handle not in self.writers:
            raise ValueError("句柄不是打开的写入文件。")
        self.close(handle)

    def save_signal(self, target, wave, option=None):
        from waveview import Dataset, Signal

        if option not in (None, "-noprefix"):
            raise ValueError("保存信号只接受可选参数 -noprefix。")
        writer = self.writers[target]
        handle = self.engine.scanner.resolve(wave)
        data = self.engine.file_of(handle).data
        original = self.engine.signal(handle)
        if writer.data is not None and writer.data.unit != data.unit:
            raise ValueError("写入同一文件的信号需要相同的横轴单位。")
        name = original.name.removeprefix("USER.") if option else original.name
        timestamps = original.time
        values = original.values
        if handle in self.engine.scanner.widths:
            timestamps, values = tuple(timestamps), tuple(values)
        if original.kind == "complex":
            if writer.vendor or writer.path.suffix.lower() != ".csv":
                raise ValueError("复数源只可通过 CSV 保存为实部与虚部两列。")
            signals = [Signal(f"{name} · Re", timestamps, [value.real for value in values]),
                       Signal(f"{name} · Im", timestamps, [value.imag for value in values])]
        else:
            signals = [Signal(name, timestamps, values, original.kind)]
        if writer.data is None:
            writer.data = Dataset([], data.start, data.end, data.unit)
        else:
            writer.data.start = min(data.start, writer.data.start)
            writer.data.end = max(data.end, writer.data.end)
        writer.signals.extend(signals)
        return 1

    def close(self, handle):
        if handle in self.reports:
            del self.reports[handle]
            return
        if handle not in self.writers:
            return self.engine.sources.close(handle)
        writer = self.writers[handle]
        if not writer.signals:
            raise ValueError("写入句柄中没有信号。")
        if writer.vendor:
            suffix, host = writer.vendor
            self._write_vendor(writer.path, writer.signals, writer.data, suffix, host)
        elif writer.path.suffix.lower() == ".csv":
            export_samples(writer.path, writer.data, writer.signals)
        else:
            with write_text_atomically(writer.path) as stream:
                write_vcd(stream, writer.signals, writer.data)
        del self.writers[handle]

    def write_vendor(self, path, selection, ssh_host=None):
        target = Path(path).expanduser().resolve()
        suffix = target.suffix.lower()
        if suffix not in (".fsdb", ".wdf"):
            raise ValueError("原厂输出仅支持 .fsdb 或 .wdf。")
        file, signals = self.engine.exporter.select(selection)
        self._write_vendor(target, signals, file.data, suffix, ssh_host)
        return str(target)

    def export_fsdb(self, path, selection, *options):
        from waveview import Signal

        host = self.vendor_host()
        if len(options) % 2:
            raise ValueError("FSDB 导出选项需要参数。")
        settings = dict(zip(options[::2], options[1::2]))
        if settings.keys() - {"-exclude", "-pskip_hier"} or len(settings) * 2 != len(options):
            raise ValueError("FSDB 支持 -exclude 和 -pskip_hier。")
        file, signals = self.engine.exporter.select(selection)
        if excluded := settings.get("-exclude"):
            patterns = self.engine.tk.splitlist(excluded)
            signals = [signal for signal in signals if not any(fnmatchcase(signal.name, p) for p in patterns)]
        if prefix := settings.get("-pskip_hier"):
            qualified = prefix.rstrip("./:") + "."
            signals = [Signal(signal.name.removeprefix(qualified), signal.time, signal.values, signal.kind)
                       for signal in signals]
        self._write_vendor(Path(path).expanduser().resolve(), signals, file.data, ".fsdb", host)

    @staticmethod
    def _write_vendor(target, signals, data, suffix, ssh_host):
        from simulation_formats import _converter, _convert_via_ssh, _execute

        if not target.parent.is_dir() or target.is_dir():
            raise ValueError("原厂输出路径无效。")
        vendor = "vcd2fsdb" if suffix == ".fsdb" else "wv"
        tool = None if ssh_host else _converter(vendor)
        if tool is None and not ssh_host:
            raise ValueError(f"未找到已许可的 {vendor}，也没有提供明确授权的 SSH 主机。")
        if not signals:
            raise ValueError("没有选择可写入的波形。")
        if any(signal.kind == "complex" for signal in signals):
            raise ValueError("原厂 VCD 转换器需要实数时域或数字波形。")
        with TemporaryDirectory(prefix=".wvs-vendor-", dir=target.parent) as directory:
            root = Path(directory)
            source = root / "source.vcd"
            with source.open("w", encoding="ascii") as stream:
                write_vcd(stream, signals, data)
            output = root / ("converted" + suffix)
            if suffix == ".fsdb":
                command = [tool or vendor, source.name, "-o", output.name]
            else:
                command = ["sh", "-c", '"$1" -b -convert source.vcd && mv source.vcd.wdf converted.wdf',
                           "waveview", tool or vendor]
            if tool is not None:
                _execute(command, cwd=root, stdout=subprocess.DEVNULL)
            else:
                _convert_via_ssh(ssh_host, [source], command, output)
            if not output.is_file() or not output.stat().st_size:
                raise ValueError(f"{vendor} 未生成原厂波形。")
            os.replace(output, target)
