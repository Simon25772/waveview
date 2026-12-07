"""Read ngspice and LTspice RAW simulations."""

from array import array
import math
import mmap
import os
from pathlib import Path
import re
import struct

from sample_storage import FloatColumn, LARGE_FILE, snapshot


class RawFile:
    def __init__(self, content):
        self.content = content
        self.offset = 0
        leader = content[:64]
        if leader.startswith(b"\xff\xfe"):
            self.encoding, self.offset = "utf-16-le", 2
        elif leader.startswith(b"\xef\xbb\xbf"):
            self.encoding, self.offset = "utf-8", 3
        elif "Title:".encode("utf-16-le") in content[:64]:
            self.encoding = "utf-16-le"
        else:
            self.encoding = "utf-8"
        self.newline = "\n".encode(self.encoding)

    def line(self):
        start = self.offset
        end = self.content.find(self.newline, start)
        while end >= 0 and (end - start) % len(self.newline):
            end = self.content.find(self.newline, end + 1)
        self.offset = len(self.content) if end < 0 else end + len(self.newline)
        line = self.content[start:self.offset].decode(self.encoding)
        return line.strip()

    def header(self):
        headers = {}
        variables = []
        in_variables = False
        while self.offset < len(self.content):
            line = self.line()
            if not line:
                continue
            key, colon, value = line.partition(":")
            key = key.lower()
            if key in ("values", "binary") and colon:
                return headers, variables, key
            if key == "variables" and colon:
                in_variables = True
                if not value.strip():
                    continue
                line = value.strip()
            if in_variables:
                fields = line.split()
                if len(fields) < 3 or fields[0] != str(len(variables)):
                    raise ValueError(f"Invalid RAW variable declaration: {line}")
                variables.append((fields[1], fields[2].lower()))
            elif colon:
                headers[key] = value.strip()
            else:
                raise ValueError(f"Invalid RAW header line: {line}")
        if headers or variables:
            raise ValueError("RAW file ended before its data section.")
        return None

    def ascii_values(self, count, width, complex_values):
        columns = [[] for _ in range(width)]
        token_pattern = re.compile(r"[^\s,()]+\s*,\s*[^\s,()]+|[^\s,()]+")
        pending = []
        for index in range(count):
            while len(pending) < width + 1:
                if self.offset >= len(self.content):
                    raise ValueError("Truncated RAW Values section.")
                line = self.line()
                if line and ":" in line:
                    raise ValueError("Truncated RAW Values section.")
                pending.extend(token_pattern.findall(line))
            if pending[0] != str(index):
                raise ValueError(f"Invalid RAW point index at sample {index}.")
            for column, value in zip(columns, pending[1:width + 1]):
                if complex_values:
                    parts = value.split(",")
                    real = _number(parts[0])
                    imag = _number(parts[1]) if len(parts) == 2 else 0.0
                    column.append(complex(real, imag))
                else:
                    column.append(_number(value))
            pending = pending[width + 1:]
        if pending:
            raise ValueError("Extra sample data in RAW Values section.")
        return columns

    def binary_values(self, count, width, flags, headers):
        is_complex = "complex" in flags
        all_double = "d" * width
        mixed = "d" + "f" * (width - 1)
        ltspice = ("ltspice" in headers.get("command", "").lower()
                   or self.encoding == "utf-16-le")
        if is_complex:
            layouts = [("dd",) * width]
        elif "double" in flags:
            layouts = [tuple(all_double)]
        else:
            layouts = [tuple(mixed), tuple(all_double)] if ltspice else [tuple(all_double), tuple(mixed)]

        padding_end = None
        for layout in layouts:
            size = sum(struct.calcsize("<" + field) for field in layout)
            end = self.offset + size * count
            if self.is_boundary(end):
                break
            if ltspice and 0 < len(self.content) - end <= size and not any(self.content[end:]):
                padding_end = (layout, end)
        else:
            if padding_end is None:
                raise ValueError("Unsupported or truncated RAW Binary section.")
            layout, end = padding_end

        size = sum(struct.calcsize("<" + field) for field in layout)
        offset = self.offset
        self.offset = len(self.content) if padding_end == (layout, end) else end
        if isinstance(self.content, mmap.mmap) and not is_complex:
            # Only the shared sweep axis is materialized below. The file's
            # record/column layout supplies zero-copy views for all channels.
            columns = []
            position = offset
            for field in layout:
                field_size = struct.calcsize("<" + field)
                fast = "fastaccess" in flags
                columns.append(FloatColumn(self.content, position, field_size if fast else size, count, field))
                position += field_size * (count if fast else 1)
            return columns

        columns = [[] for _ in range(width)]
        data = memoryview(self.content)
        if "fastaccess" in flags:
            position = offset
            for field, column in zip(layout, columns):
                record = struct.Struct("<" + field)
                limit = position + count * record.size
                column.extend(_unpack_number(row) for row in record.iter_unpack(data[position:limit]))
                position = limit
        else:
            record = struct.Struct("<" + "".join(layout))
            for row in record.iter_unpack(data[offset:end]):
                if is_complex:
                    row = map(complex, row[::2], row[1::2])
                for column, value in zip(columns, row):
                    column.append(value)
        return columns

    def is_boundary(self, offset):
        if offset > len(self.content):
            return False
        # Binary plots can be followed directly by another text header.
        leader = self.content[offset:offset + 64]
        if not leader:
            return True
        if self.encoding == "utf-16-le":
            leader = leader[:len(leader) // 2 * 2]
        try:
            line = leader.decode(self.encoding, errors="ignore").lstrip()
        except UnicodeError:
            return False
        return line.lower().startswith("title:") or (
            offset + len(leader) == len(self.content) and not line and b"\x00" not in leader)


def _unpack_number(row):
    return complex(*row) if len(row) == 2 else row[0]


def _number(text):
    return float(text.replace("d", "e").replace("D", "E"))


def _sweep_ranges(axis, stepped):
    start = 0
    direction = 0
    iterator = iter(axis)
    previous = next(iterator)
    for index, value in enumerate(iterator, 1):
        delta = (value > previous) - (value < previous)
        restarted = stepped and value == axis[start] and (previous != value or direction == 0)
        if restarted or (delta and direction and delta != direction):
            yield start, index, direction
            start, direction = index, 0
        elif delta:
            direction = delta
        previous = value
    yield start, len(axis), direction


def _build_plots(headers, variables, flags, columns):
    from waveview import Dataset, Signal

    plot_name = headers.get("plotname") or "SPICE RAW"
    probe, axis_kind = variables[0]
    if len(variables) == 1 or "operating point" in plot_name.lower():
        axis = list(range(len(columns[0])))
        traces = list(zip(variables, columns))
        unit = "sample"
    else:
        absolute = axis_kind == "time" and ("ltspice" in headers.get("command", "").lower() or
                                            "forward" in flags)
        if isinstance(columns[0], FloatColumn):
            axis = array("d", map(abs, columns[0]) if absolute else columns[0])
        else:
            axis = [abs(value.real) if absolute else value.real for value in columns[0]]
        if not all(map(math.isfinite, axis)):
            raise ValueError("RAW contains a non-finite axis value.")
        unit = {"time": "s", "frequency": "Hz", "voltage": "V", "current": "A"}.get(
            axis_kind, probe)
        traces = list(zip(variables[1:], columns[1:]))

    ranges = list(_sweep_ranges(axis, "stepped" in flags))
    for run, (start, stop, direction) in enumerate(ranges, 1):
        coordinates = axis if start == 0 and stop == len(axis) else axis[start:stop]
        if direction < 0:
            coordinates.reverse()
        signals = []
        for (name, quantity), samples in traces:
            if isinstance(samples, FloatColumn):
                values = (samples.window(stop-1, start-1, -1) if direction < 0 else
                          samples.window(start, stop))
            else:
                values = samples[start:stop]
                if direction < 0:
                    values.reverse()
            if "complex" in flags:
                for suffix, transform in (
                    ("Re", lambda value: value.real),
                    ("Im", lambda value: value.imag),
                    ("幅值", abs),
                    ("相位 °", lambda value: math.degrees(math.atan2(value.imag, value.real))),
                ):
                    signals.append(Signal(f"{name} · {suffix}", coordinates, list(map(transform, values)),quantity=quantity))
            else:
                signals.append(Signal(name, coordinates, values,quantity=quantity))
        name = f"{plot_name} · #{run}" if len(ranges) > 1 else plot_name
        yield name, Dataset(signals, coordinates[0], coordinates[-1], unit)


def read_raw(path):
    """Return the analyses and detectable sweep runs in a supported RAW file."""
    with Path(path).open("rb") as source:
        content = snapshot(source) if os.fstat(source.fileno()).st_size >= LARGE_FILE else source.read()
    raw = RawFile(content)
    plots = []
    while (header := raw.header()) is not None:
        headers, variables, mode = header
        flags = set(headers.get("flags", "").lower().split())
        if "unpadded" in flags:
            raise ValueError("Unpadded RAW vectors are unsupported.")
        count = int(headers.get("no. points", "0"))
        width = int(headers.get("no. variables", "0"))
        if count <= 0 or width <= 0 or len(variables) != width:
            raise ValueError("RAW has no samples or inconsistent variable definitions.")
        if mode == "binary":
            columns = raw.binary_values(count, width, flags, headers)
        else:
            columns = raw.ascii_values(count, width, "complex" in flags)
        plots.extend(_build_plots(headers, variables, flags, columns))
    if not plots:
        raise ValueError("No SPICE RAW analyses found.")
    return plots
