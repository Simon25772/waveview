"""Read table exports from Waveform Studio and Synopsys WaveView ACE."""

import csv
import math
import re
import shlex


def is_export_signature(signature):
    return (signature.startswith("#format table")
            and ("Custom WaveView" in signature or "Waveform Studio" in signature))


def read_waveview_table(path):
    from waveview import Dataset, Signal

    widths = None
    names = None
    coordinates = []
    columns = []
    comma_separated = False
    radix = "binary"
    with open(path, encoding="utf-8-sig", errors="strict") as stream:
        signature = stream.readline().strip()
        if not is_export_signature(signature):
            raise ValueError("未找到 WaveView 或 Waveform Studio 表格文件头。")
        has_coordinate = "#dataonly" not in signature.lower()
        explicit_csv = "#csv" in signature.lower()
        for line in stream:
            line = line.strip()
            if not line:
                continue
            if line.startswith("#logic"):
                widths = list(map(int, line.split()[1:]))
                continue
            if line.startswith("#radix"):
                radix = line.partition(" ")[2].strip()
                if radix not in ("binary", "decimal", "hex", "octal"):
                    raise ValueError("表格包含未知的逻辑进制。")
                continue
            if line.startswith("#"):
                continue
            if names is None:
                comma = line.find(",")
                comma_separated = explicit_csv or (comma >= 0 and len(line[:comma].split()) == 1)
                parts = next(csv.reader([line], skipinitialspace=True)) if comma_separated else shlex.split(line)
                parts = [word.strip() for word in parts]
                names = parts[1:] if has_coordinate else parts
                axes = {"TIME": "s", "FREQ": "Hz", "FREQUENCY": "Hz", "VOLT": "V",
                        "VOLTAGE": "V", "CURRENT": "A"}
                unit = axes.get(parts[0].upper(), parts[0]) if has_coordinate else "sample"
                if not names or (widths is not None and len(widths) != len(names)):
                    raise ValueError("WaveView 表格的信号类型或列名不完整。")
                if widths is None:
                    widths = [0] * len(names)
                if any(width < 0 for width in widths):
                    raise ValueError("WaveView 表格包含无效信号位宽。")
                columns = [[] for _ in names]
            else:
                parts = next(csv.reader([line], skipinitialspace=True)) if comma_separated else line.split()
                parts = [word.strip() for word in parts]
                if len(parts) != len(columns) + has_coordinate:
                    raise ValueError("WaveView 表格的信号数据列数不符。")
                coordinate = float(parts[0]) if has_coordinate else len(coordinates)
                if not math.isfinite(coordinate) or (coordinates and coordinate < coordinates[-1]):
                    raise ValueError("WaveView 表格坐标必须有限并递增。")
                coordinates.append(coordinate)
                for width, column, text in zip(widths, columns, parts[has_coordinate:]):
                    if width == 0:
                        column.append(float(text))
                    else:
                        logic = text.lower()
                        if radix != "binary" and "x" not in logic and "z" not in logic:
                            base = {"decimal": 10, "hex": 16, "octal": 8}[radix]
                            logic = f"{int(logic, base):0{width}b}"
                        if len(logic) != width or not re.fullmatch("[01xz]+", logic):
                            raise ValueError("WaveView 表格包含无效逻辑值。")
                        column.append(logic)
    if not coordinates or not columns:
        raise ValueError("WaveView 表格没有采样数据。")
    signals = [Signal(name, coordinates, values, "analog" if not width else "digital" if width == 1 else "bus")
               for name, width, values in zip(names, widths, columns)]
    return [("WaveView Table", Dataset(signals, coordinates[0], coordinates[-1], unit))]


def read_waveview_out(path):
    """Read indexed time-domain WaveView OUT 5.x with analog and logic values."""
    from waveview import Dataset, Signal

    resolutions = {"voltage": 1.0, "current": 1.0}
    logic_states = {"0": "0", "1": "1", "5": "z", "10": "x", "z": "z", "x": "x"}
    variables = {}
    timestamp, first = None, None
    with open(path, encoding="utf-8-sig") as stream:
        signature = stream.readline().strip().casefold()
        if not signature.startswith(";! output_format 5."):
            raise ValueError("此 OUT 文件不是受支持的 WaveView 5.x 输出。")
        for line in stream:
            words = shlex.split(line, comments=False)
            if not words or words[0].startswith(";"):
                continue
            command = words[0].lower()
            if command == ".index" and len(words) == 4:
                _, name, code, category = words
                category = {"v": "voltage", "i": "current", "l": "logic"}.get(category.lower())
                if category is None or code in variables:
                    raise ValueError("WaveView OUT 包含重复编号或不支持的变量类型。")
                variables[code] = (Signal(name, [], [], "digital" if category == "logic" else "analog"), category)
            elif command in (".time_resolution", ".voltage_resolution", ".current_resolution") and len(words) == 2:
                resolution = float(words[1])
                if not math.isfinite(resolution) or resolution <= 0:
                    raise ValueError("WaveView OUT 包含无效的分辨率。")
                resolutions[command[1:].split("_")[0]] = resolution
            elif command.startswith("."):
                continue
            elif len(words) == 1:
                if not variables or "time" not in resolutions:
                    raise ValueError("WaveView OUT 缺少时域索引或时间分辨率。")
                coordinate = int(words[0]) * resolutions["time"]
                if not math.isfinite(coordinate) or (timestamp is not None and coordinate < timestamp):
                    raise ValueError("WaveView OUT 的时间坐标必须有限并递增。")
                if first is None:
                    first = coordinate
                timestamp = coordinate
            elif len(words) == 2 and timestamp is not None and words[0] in variables:
                signal, category = variables[words[0]]
                text = words[1].lower()
                signal.time.append(timestamp)
                signal.values.append(logic_states.get(text, "x") if category == "logic"
                                     else float(text) * resolutions[category])
            else:
                raise ValueError("WaveView OUT 中存在无效的信号变化记录。")
    if timestamp is None or not any(signal.time for signal, _ in variables.values()):
        raise ValueError("WaveView OUT 文件没有采样数据。")
    return [("WaveView OUT", Dataset([signal for signal, _ in variables.values()], first, timestamp, "ns"))]
