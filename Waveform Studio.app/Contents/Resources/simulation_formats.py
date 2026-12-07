"""Additional simulator imports. Vendor conversion is local unless an SSH host is supplied."""

import importlib.util
import json
import math
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tarfile
from tempfile import TemporaryDirectory


FILE_TYPES = (
    ("FSDB / VPD / FST / GHW / WDB", ("*.fsdb", "*.vpd", "*.fst", "*.ghw", "*.wdb")),
    ("Spectre PSFXL", ("*.psfxl",)),
    ("Synopsys WDF / OUT / WaveView 表格", ("*.wdf", "*.out", "*.dat")),
    ("HSPICE / HSIM 测量表 / 模拟器打印表", ("*.mt*", "*.ma*", "*.ms*", "*.mc*", "*.print", "*.lis", "*.out")),
    ("HSPICE 谐波平衡 / 周期噪声", ("*.hb*", "*.pn*", "*.printpn*")),
    ("CITIfile / CSDF", ("*.cti", "*.citi", "*.csdf", "*.csd")),
)
_MEASURE = re.compile(r"\.(?:mt|ma|ms|mc|mct)\d+")
_HSIM_MEASURE = re.compile(r"\.mt(?:\.(?:a?\d+|all))?$", re.I)
_MEASURE_ASSIGNMENT = re.compile(r"^([^=\s]+)\s*=\s*(\S+)\s*$")
_HSPICE_RF = re.compile(r"\.(hb|pn)\d+")
_PRINT_RF = re.compile(r"\.printpn\d+")
_CSDF_PROBE = re.compile(r"\.(?:tr|ac|sw|hb|hr|pn|sn|no)\d+")
_HOST = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]*(?:@[A-Za-z0-9_][A-Za-z0-9_.-]*)?")
_BAD_VALUE = {"failed", "fail", "error", "not_found", "undefined", "*****", "n/a"}
_WV_EXPORT = """if {[catch {
    set dataFile [lindex [glob source.*] 0]
    if {[file extension $dataFile] eq ".wdf"} {
        sx_open_wdf $dataFile
    } else {
        set handle [sx_open_sim_file_read $dataFile]
        sx_current_sim_file $handle
    }
    sx_export_precision 17
    sx_export_data trace-table.dat * -radix binary
} reason]} {
    puts stderr $reason
    exit 1
}
exit
"""
_PRINT_AXIS = {"time", "freq", "frequency", "hertz", "v-sweep", "i-sweep"}
_PRINT_TRACE = re.compile(r"[a-z][a-z0-9]*\(.*\)", re.IGNORECASE)
_PRINT_DESCRIPTOR = re.compile(r"voltage(?: [mri])?|current(?: [mri])?|volt phase|curr phase|volt db|curr db",
                               re.IGNORECASE)
_SCALE = {"t": 1e12, "g": 1e9, "meg": 1e6, "x": 1e6, "k": 1e3, "m": 1e-3, "u": 1e-6,
          "n": 1e-9, "p": 1e-12, "f": 1e-15, "a": 1e-18}
_ENGINEERING = re.compile(r"([-+]?(?:\d+(?:\.\d*)?|\.\d+))([a-z]+)", re.IGNORECASE)
_OCEAN_EXPORT = r"""
openResults(getWorkingDir())
out = outfile("trace-data.tsv" "w")
foreach(res results()
  selectResult(res)
  foreach(name outputs()
    wave = getData(name)
    when(drIsWaveform(wave)
      xv = drGetWaveformXVec(wave)
      yv = drGetWaveformYVec(wave)
      n = drVectorLength(xv)
      when(n > 0 && numberp(drGetElem(yv 0))
        fprintf(out "TRACE\t%s\t%L\n" name res)
        for(i 0 n - 1
          fprintf(out "POINT\t%.17g\t%.17g\n" drGetElem(xv i) drGetElem(yv i))
        )
        fprintf(out "END\n")
      )
    )
  )
)
close(out)
exit()
"""


def handles(path):
    suffix = Path(path).suffix.lower()
    return (suffix in (".fsdb", ".vpd", ".fst", ".ghw", ".wdb", ".psfxl", ".wdf", ".print", ".lis",
                       ".cti", ".citi", ".csdf", ".csd")
            or bool(_MEASURE.fullmatch(suffix)) or bool(_HSIM_MEASURE.search(Path(path).name)) or _is_csdf(path)
            or bool(_HSPICE_RF.fullmatch(suffix)) or bool(_PRINT_RF.fullmatch(suffix))
            or (suffix == ".out" and _is_pspice(path))
            or (suffix in (".dat", ".out", ".txt", ".csv") and bool(_waveview_text_format(path))))


def _is_pspice(path):
    try:
        with open(path, "rb") as stream:
            return b"pspice" in stream.read(4096).lower()
    except OSError:
        return False


def _waveview_text_format(path):
    from waveview_table import is_export_signature

    try:
        with open(path, "rb") as stream:
            header = stream.readline(512).lstrip(b"\xef\xbb\xbf \t")
    except OSError:
        return None
    if is_export_signature(header.decode("utf-8", errors="replace")):
        return "table"
    if header.lower().startswith(b";! output_format 5."):
        return "out"
    return None


def _is_csdf(path):
    if _CSDF_PROBE.fullmatch(Path(path).suffix.lower()):
        try:
            with open(path, "rb") as stream:
                return stream.read(16).lstrip(b"\xef\xbb\xbf \r\n\t")[:2].upper() == b"#H"
        except OSError:
            return False
    return False


def _num(word):
    if word.lower() in _BAD_VALUE:
        return math.nan
    engineering = _ENGINEERING.fullmatch(word)
    if engineering and engineering[2].lower() in _SCALE:
        return float(engineering[1]) * _SCALE[engineering[2].lower()]
    return float(word.replace("d", "e").replace("D", "E"))


def _measure_dataset(names, fields, parameter_count):
    from waveview import Dataset, Signal

    if not names or not fields or len(fields) % len(names):
        raise ValueError("HSPICE 测量表缺少表头，或存在不完整的数据行。")
    rows = [fields[index:index + len(names)] for index in range(0, len(fields), len(names))]
    alter = next((i for i, name in enumerate(names) if name.lower() in ("alter#", "alter", "alter_index")), None)
    axis = [row[alter] for row in rows] if alter is not None else []
    def is_axis(values):
        return (values and all(math.isfinite(value) for value in values)
                and all(a < b for a, b in zip(values, values[1:])))

    indexed = names[0].casefold() == "index" and is_axis(indices := [row[0] for row in rows])
    if indexed:
        axis, unit, alter = indices, "index", 0
    elif is_axis(axis):
        unit = "alter"
    elif parameter_count == 1 and is_axis(parameter_axis := [row[0] for row in rows]):
        axis, unit, alter = parameter_axis, names[0], 0
    else:
        axis, unit = list(range(1, len(rows) + 1)), "run"
        alter = None
    signals = [Signal(name, axis, [row[index] for row in rows])
               for index, name in enumerate(names) if index != alter]
    if not signals:
        raise ValueError("HSPICE 测量表没有可显示的结果列。")
    return Dataset(signals, axis[0], axis[-1], unit)


def read_measure(path):
    """Parse a wrapped HSPICE .measure table, retaining failed measurements as gaps."""
    groups = []
    title = "HSPICE Measure"
    parameter_count = 0
    columns, fields = [], []
    with open(path, encoding="utf-8-sig", errors="replace") as stream:
        for line in stream:
            line = line.strip()
            if not line or line.startswith(("*", "#")):
                continue
            if line.upper().startswith(("$DATA", ".TITLE")):
                if fields:
                    groups.append((title, _measure_dataset(columns, fields, parameter_count)))
                    columns, fields = [], []
                if line.upper().startswith(".TITLE"):
                    title = line[6:].strip().strip("'\"") or "HSPICE Measure"
                else:
                    count = re.search(r"PARAM_COUNT\s*=\s*(\d+)", line, re.IGNORECASE)
                    parameter_count = int(count[1]) if count else 0
                continue
            if line.startswith("$"):
                continue
            if assignment := _MEASURE_ASSIGNMENT.fullmatch(line):
                name, value = assignment.groups()
                if fields and name in columns:
                    groups.append((title, _measure_dataset(columns, fields, parameter_count)))
                    columns, fields = [], []
                if len(columns) != len(fields):
                    raise ValueError("混合测量表与 HSIM 键值记录的列数不一致。")
                columns.append(name)
                fields.append(_num(value))
                continue
            words = line.split()
            try:
                _num(words[0])
            except ValueError:
                if fields:
                    groups.append((title, _measure_dataset(columns, fields, parameter_count)))
                    columns, fields = [], []
                columns.extend(words)
            else:
                if not columns:
                    raise ValueError("HSPICE 测量表缺少列名。")
                fields.extend(map(_num, words))
    if fields:
        groups.append((title, _measure_dataset(columns, fields, parameter_count)))
    if not groups:
        raise ValueError("HSPICE 测量表没有结果。")
    return groups


def _table_dataset(head, rows):
    from waveview import Dataset, Signal

    unit = {"time": "s", "frequency": "Hz", "freq": "Hz", "hertz": "Hz", "v-sweep": "V", "i-sweep": "A"}.get(head[0].lower(), head[0])
    order = sorted(range(len(rows)), key=lambda index: rows[index][0])
    axis = [rows[index][0] for index in order]
    if not all(map(math.isfinite, axis)):
        raise ValueError("模拟器打印表的扫描轴包含非有限坐标。")
    signals = [Signal(name, axis, [rows[index][column] for index in order])
               for column, name in enumerate(head[1:], 1)]
    return Dataset(signals, axis[0], axis[-1], unit)


def read_print_table(path):
    """Parse ngspice's indexed tables or HSPICE/PSpice text .PRINT results."""
    tables = []
    header, rows, last_index = None, [], None
    unindexed, descriptors = False, None
    with open(path, encoding="utf-8-sig", errors="replace") as stream:
        for line in stream:
            words = line.split()
            if not words:
                continue
            if words[0].lower() == "index" and len(words) >= 3:
                next_header = words[1:]
                if header != next_header and rows:
                    tables.append((header, rows))
                    rows, last_index = [], None
                header, unindexed, descriptors = next_header, False, None
            elif words[0].lower() in _PRINT_AXIS and len(words) >= 2:
                tail = line.strip().partition(words[0])[2].strip()
                labels = _PRINT_DESCRIPTOR.findall(tail)
                if all(_PRINT_TRACE.fullmatch(word) for word in words[1:]):
                    next_header, descriptors = words, None
                elif labels and not _PRINT_DESCRIPTOR.sub("", tail).strip():
                    next_header, descriptors = [words[0]], labels
                else:
                    continue
                if rows:
                    tables.append((header, rows))
                    rows, last_index = [], None
                header, unindexed = next_header, True
            elif header and descriptors is not None and len(words) == len(descriptors):
                header.extend(f"{node} ({label})" for node, label in zip(words, descriptors))
                descriptors = None
            elif header and unindexed:
                try:
                    values = list(map(_num, words))
                except ValueError:
                    if rows and not line.lstrip().startswith(("-", "*")):
                        tables.append((header, rows))
                        header, rows, last_index = None, [], None
                else:
                    if len(values) != len(header):
                        raise ValueError("模拟器打印表的数据列数错误。")
                    rows.append(values)
            elif header and words[0].isdigit():
                sample_index = int(words[0])
                if len(words) != len(header) + 1:
                    raise ValueError(f"模拟器打印表第 {sample_index} 个数据点的列数错误。")
                if rows and sample_index <= last_index:
                    tables.append((header, rows))
                    rows = []
                rows.append(list(map(_num, words[1:])))
                last_index = sample_index
    if rows:
        tables.append((header, rows))
    if not tables:
        raise ValueError("没有找到已知格式的 ngspice、HSPICE 或 PSpice .PRINT 数据。")
    return [(f".print · #{index}", _table_dataset(head, samples))
            for index, (head, samples) in enumerate(tables, 1)]


def _converter(tool):
    for path in (
        shutil.which(tool),
        Path(os.environ["VERDI_HOME"]) / "bin" / tool if tool in ("fsdb2vcd", "vcd2fsdb") and os.environ.get("VERDI_HOME") else None,
        Path(os.environ["VCS_HOME"]) / "bin" / tool if tool == "vpd2vcd" and os.environ.get("VCS_HOME") else None,
        Path(os.environ["WAVEVIEW_HOME"]) / "bin" / tool if tool == "wv" and os.environ.get("WAVEVIEW_HOME") else None,
        Path(os.environ["CDS_INST_DIR"]) / "tools/dfII/bin" / tool if tool == "ocean" and os.environ.get("CDS_INST_DIR") else None,
        Path.home() / "Library/Application Support/Waveform Studio/bin" / tool,
        Path("/opt/homebrew/bin") / tool,
        Path("/usr/local/bin") / tool,
    ):
        if path and Path(path).is_file() and os.access(path, os.X_OK):
            return str(path)
    return None


def _execute(arguments, **kwargs):
    try:
        result = subprocess.run(arguments, check=False, stderr=subprocess.PIPE, timeout=600, **kwargs)
    except subprocess.TimeoutExpired as exc:
        raise ValueError(f"{arguments[0]} 转换超时。") from exc
    if result.returncode:
        message = result.stderr.decode("utf-8", errors="replace").strip().splitlines()
        raise ValueError(f"{arguments[0]} 转换失败（退出码 {result.returncode}）。\n"
                         + "\n".join(message[-8:]))


def _convert_via_ssh(host, input_paths, command, result_path):
    if not _HOST.fullmatch(host):
        raise ValueError("SSH 主机应为已授权的 SSH 别名或 user@host。")
    # Only explicitly selected data and required, exact-name companion files leave the machine.
    with TemporaryDirectory(prefix="waveform-transfer-") as temporary:
        archive_path = Path(temporary) / "files.tar"
        with tarfile.open(archive_path, "w") as archive:
            for source in input_paths:
                with source.open("rb") as stream:
                    info = tarfile.TarInfo(source.name)
                    info.size = os.fstat(stream.fileno()).st_size
                    archive.addfile(info, stream)
        remote = (
            'set -e; tmp=$(mktemp -d); test -n "$tmp"; '
            "trap 'rm -rf -- \"$tmp\"' EXIT; cd \"$tmp\"; "
            f"tar -xf -; {shlex.join(command)} >&2; test -s {shlex.quote(result_path.name)}; "
            f"cat {shlex.quote(result_path.name)}"
        )
        with archive_path.open("rb") as source, result_path.open("wb") as output:
            _execute(["ssh", "-T", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", host,
                      shlex.join(["sh", "-c", remote])], stdin=source, stdout=output)


def _translate(path, tool, options, ssh_host=None):
    from waveview import read_vcd

    with TemporaryDirectory(prefix="waveform-convert-") as temporary:
        root = Path(temporary)
        output = root / "out.vcd"
        binary = _converter(tool)
        if binary:
            _execute([binary, *options(str(path), str(output))], cwd=root, stdout=subprocess.DEVNULL)
        elif ssh_host:
            command = [tool, *options("./" + path.name, output.name)]
            if tool == "vpd2vcd":
                locate = (
                    'if command -v vpd2vcd >/dev/null 2>&1; then exec vpd2vcd "$@"; fi; '
                    'exec "${VCS_HOME:?VCS_HOME not configured}/bin/vpd2vcd" "$@"'
                )
                command = ["sh", "-c", locate, "vpd2vcd", *command[1:]]
            _convert_via_ssh(ssh_host, [path], command, output)
        else:
            raise ValueError(f"此格式需要安装 {tool}，或在明确授权上传后配置 SSH 转换主机。")
        if not output.is_file() or not output.stat().st_size:
            raise ValueError(f"{tool} 未生成有效的转换文件。")
        return [("数字波形", read_vcd(output))]


def _read_ocean_export(path):
    from waveview import Dataset, Signal

    plots = {}
    trace = None
    with path.open(encoding="utf-8", errors="replace") as stream:
        for line in stream:
            fields = line.rstrip("\n").split("\t")
            if fields[0] == "TRACE" and len(fields) == 3 and trace is None:
                _, name, analysis = fields
                trace = Signal(name, [], [])
            elif fields[0] == "POINT" and len(fields) == 3 and trace is not None:
                _, coordinate, value = fields
                x, y = float(coordinate), float(value)
                if not math.isfinite(x):
                    raise ValueError("OCEAN 输出包含非有限坐标。")
                trace.time.append(x)
                trace.values.append(y)
            elif fields == ["END"] and trace is not None and trace.time:
                if any(a > b for a, b in zip(trace.time, trace.time[1:])):
                    points = sorted(zip(trace.time, trace.values), key=lambda point: point[0])
                    trace.time, trace.values = map(list, zip(*points))
                plots.setdefault(analysis, []).append(trace)
                trace = None
            else:
                raise ValueError("OCEAN 生成了不完整的波形数据。")
    if trace is not None or not plots:
        raise ValueError("OCEAN 没有导出完整的标量实数波形。请检查 Spectre 结果目录及 logFile。")
    units = {"tran": "s", "ac": "Hz", "noise": "Hz"}
    return [(analysis, Dataset(signals, min(s.time[0] for s in signals),
                               max(s.time[-1] for s in signals), units.get(analysis, "sweep")))
            for analysis, signals in plots.items()]


def _read_psfxl(path, ssh_host):
    main = path.with_suffix("")
    logfile = path.parent / "logFile"
    signature = main.with_name(main.name + ".sig")
    if not main.is_file() or not logfile.is_file():
        raise ValueError("PSFXL 需要同一目录下的 PSF 主文件、.psfxl 数据以及 Spectre logFile。")
    inputs = [main, path, logfile] + ([signature] if signature.is_file() else [])
    ocean = _converter("ocean")
    if not ocean and not ssh_host:
        raise ValueError("此格式需要 Cadence OCEAN，或在明确授权上传后配置 SSH 转换主机。")
    with TemporaryDirectory(prefix="waveform-psfxl-") as temporary:
        root = Path(temporary)
        script = root / "waveform-export.ocn"
        script.write_text(_OCEAN_EXPORT, encoding="ascii")
        output = root / "trace-data.tsv"
        if ocean:
            for source in inputs:
                (root / source.name).symlink_to(source)
            with script.open("rb") as source:
                _execute([ocean, "-nograph"], cwd=root, stdin=source, stdout=subprocess.DEVNULL)
        else:
            _convert_via_ssh(ssh_host, [*inputs, script],
                             ["sh", "-c", "ocean -nograph < waveform-export.ocn"], output)
        if not output.is_file():
            raise ValueError("OCEAN 没有生成波形转换文件。")
        return _read_ocean_export(output)


def read_via_waveview(path, *, ssh_host=None):
    """Read a single waveform file with the explicitly selected licensed ACE backend."""
    from waveview_table import read_waveview_table

    path = Path(path).resolve()
    suffix = path.suffix.lower()
    if not path.is_file() or not re.fullmatch(r"\.[a-z0-9]{1,24}", suffix):
        raise ValueError("WaveView ACE 需要具有可识别扩展名的单个波形文件。")
    waveview = _converter("wv")
    if not waveview and not ssh_host:
        raise ValueError("此导入需要已许可的 Synopsys WaveView ACE，或在明确授权上传后配置 SSH 转换主机。")
    with TemporaryDirectory(prefix="waveform-ace-") as temporary:
        root = Path(temporary)
        source = root / ("source" + suffix)
        source.symlink_to(path)
        script = root / "waveform-export.tcl"
        script.write_text(_WV_EXPORT, encoding="ascii")
        output = root / "trace-table.dat"
        if waveview:
            _execute([waveview, "-ace_no_gui", script.name], cwd=root, stdout=subprocess.DEVNULL)
        else:
            _convert_via_ssh(ssh_host, [source, script], ["wv", "-ace_no_gui", script.name], output)
        if not output.is_file():
            raise ValueError("WaveView ACE 未生成波形表格。")
        label = "WaveView WDF" if suffix == ".wdf" else "WaveView ACE"
        return [(label, dataset) for _, dataset in read_waveview_table(output)]


def read_extra(path, *, ssh_host=None):
    """Return named Dataset pairs. ssh_host is an opt-in transfer destination."""
    path = Path(path).resolve()
    suffix = path.suffix.lower()
    if _MEASURE.fullmatch(suffix) or _HSIM_MEASURE.search(path.name):
        return read_measure(path)
    if suffix == ".wdf":
        return read_via_waveview(path, ssh_host=ssh_host)
    if suffix in (".dat", ".out", ".txt", ".csv") and (text_format := _waveview_text_format(path)):
        from waveview_table import read_waveview_out, read_waveview_table

        return (read_waveview_table if text_format == "table" else read_waveview_out)(path)
    if suffix in (".print", ".lis") or (suffix == ".out" and _is_pspice(path)) or _PRINT_RF.fullmatch(suffix):
        return read_print_table(path)
    if suffix in (".citi", ".cti"):
        from citi_import import read_citi

        return read_citi(path)
    if suffix in (".csdf", ".csd") or _is_csdf(path):
        from csdf_import import read_csdf

        return read_csdf(path)
    rf = _HSPICE_RF.fullmatch(suffix)
    if rf:
        from hspice_import import read_hspice

        title = {"hb": "Harmonic Balance", "pn": "Periodic Noise"}[rf[1]]
        return [(name.replace("AC Analysis", title, 1), dataset)
                for name, dataset in read_hspice(path)]
    if suffix == ".fsdb":
        return _translate(path, "fsdb2vcd", lambda source, target: [source, "-o", target],
                          ssh_host=ssh_host)
    if suffix == ".vpd":
        return _translate(path, "vpd2vcd", lambda source, target: [source, target],
                          ssh_host=ssh_host)
    if suffix == ".fst":
        plots = _read_wellen(path)
        if plots is not None:
            return plots
        return _translate(path, "fst2vcd", lambda source, target: ["-f", source, "-o", target],
                          ssh_host=ssh_host)
    if suffix == ".psfxl":
        return _read_psfxl(path, ssh_host)
    if suffix in (".ghw", ".wdb"):
        return _read_hdl(path, ssh_host)
    raise ValueError(f"此导入器无法处理 {path.suffix}。")


def _wellen_records(path):
    support = Path.home() / "Library/Application Support/Waveform Studio"
    default = sys.executable if importlib.util.find_spec("pywellen") is not None else support / "wellen/bin/python"
    executable = Path(os.environ.get("WAVEFORM_STUDIO_WELLEN_PYTHON", str(default)))
    if not executable.is_file():
        return
    script = Path(__file__).with_name("hdl_wave_reader.py")
    with TemporaryDirectory(prefix="waveform-hdl-") as temporary:
        output = Path(temporary) / "signals.jsonl"
        with output.open("wb") as stream:
            _execute([str(executable), str(script), str(path)], stdout=stream)
        with output.open(encoding="ascii") as stream:
            yield from map(json.loads, stream)


def _read_wellen(path):
    from waveview import Dataset, Signal

    records = iter(_wellen_records(path))
    unit = next(records, None)
    if unit is None:
        return None
    signals = [
        Signal(name, times, [math.nan if value is None else value for value in values]
               if kind == "analog" else values, kind)
        for name, kind, times, values in records
    ]
    if not any(signal.time for signal in signals):
        raise ValueError("HDL 文件没有可显示的事件。")
    start = min(0, min(signal.time[0] for signal in signals if signal.time))
    end = max(signal.time[-1] for signal in signals if signal.time)
    return [(path.suffix.upper().lstrip("."), Dataset(signals, start, end, unit))]


def _read_hdl(path, ssh_host):
    if path.suffix.lower() == ".ghw":
        plots = _read_wellen(path)
        if plots is None:
            raise ValueError("GHW 需要为 Waveform Studio 安装 PyWellen。")
        return plots
    with TemporaryDirectory(prefix="waveform-wdb-") as temporary:
        output = Path(temporary) / "out.fst"
        converter = _converter("wdbcvt")
        if converter:
            _execute([converter, "-in", str(path), "-fst", str(output)], stdout=subprocess.DEVNULL)
        elif ssh_host:
            _convert_via_ssh(ssh_host, [path], ["wdbcvt", "-in", "./" + path.name, "-fst", output.name], output)
        else:
            raise ValueError("WDB 需要安装 wdbcvt，或明确授权在配置的 SSH 主机上转换。")
        if not output.is_file() or not output.stat().st_size:
            raise ValueError("wdbcvt 未生成 FST 数据。")
        return [("Vivado WDB", dataset) for _, dataset in read_extra(output, ssh_host=ssh_host)]
