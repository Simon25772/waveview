"""Read HSPICE POST results in formats 9601, 2001 and 2013."""

import math
from pathlib import Path
import re
import struct


_MARKER = b"$&%#"
_ASCII_NUMBER = re.compile(rb"[-+]?\d*\.\d+[EeDd][+-]\d{2}")
_TERMINATOR = 1e30


def _blocks(content, endian):
    offset = 0
    metadata = struct.Struct(endian + "4I")
    tail = struct.Struct(endian + "I")
    while offset < len(content):
        if len(content) - offset < 20:
            raise ValueError("Truncated HSPICE block.")
        first, _, third, size = metadata.unpack_from(content, offset)
        start = offset + metadata.size
        end = start + size
        if (first, third) != (4, 4) or end + tail.size > len(content):
            raise ValueError("Invalid HSPICE block boundaries.")
        if tail.unpack_from(content, end)[0] != size:
            raise ValueError("HSPICE block length mismatch.")
        yield content[start:end]
        offset = end + tail.size


def _ascii_values(body):
    for line in body.splitlines():
        end = 0
        for match in _ASCII_NUMBER.finditer(line):
            if line[end:match.start()].strip():
                raise ValueError("Unrecognized HSPICE POST ASCII number.")
            yield float(match[0].replace(b"d", b"e").replace(b"D", b"E"))
            end = match.end()
        if line[end:].strip():
            raise ValueError("Unrecognized HSPICE POST ASCII number.")


def _binary_values(blocks, endian, version):
    record = struct.Struct(endian + ("f" if version == 9601 else "d"))
    for block in blocks:
        if len(block) % record.size:
            raise ValueError("Incomplete number in HSPICE binary data.")
        for (value,) in record.iter_unpack(block):
            yield value


def _mixed_values(blocks, endian, widths, parameters):
    """Version 2013 uses doubles on the sweep axis and floats for signal values."""
    cursor = 0
    chunk = memoryview(b"")
    axis = struct.Struct(endian + "d")
    scalar = struct.Struct(endian + "f")

    def read(record):
        nonlocal cursor, chunk
        while len(chunk) - cursor < record.size:
            following = next(blocks, None)
            if following is None:
                if len(chunk) != cursor:
                    raise ValueError("Incomplete number in HSPICE 2013 data.")
                return None
            chunk = following if len(chunk) == cursor else memoryview(bytes(chunk[cursor:]) + bytes(following))
            cursor = 0
        number, = record.unpack_from(chunk, cursor)
        cursor += record.size
        return number

    point_values = sum(widths[1:])
    while (first := read(scalar if parameters else axis)) is not None:
        if parameters:
            yield first
            for _ in range(parameters - 1):
                if (parameter := read(scalar)) is None:
                    raise ValueError("Incomplete HSPICE 2013 sweep parameters.")
                yield parameter
            first = read(axis)
        coordinate = first
        while coordinate is not None:
            yield coordinate
            if math.isclose(coordinate, _TERMINATOR, rel_tol=1e-6):
                break
            for _ in range(point_values):
                if (value := read(scalar)) is None:
                    raise ValueError("Incomplete HSPICE 2013 waveform point.")
                yield value
            coordinate = read(axis)
        if coordinate is None:
            raise ValueError("Missing end marker in HSPICE 2013 waveform run.")


def _layout(header, extension):
    counts = (header[0:4], header[4:8], header[8:12])
    if any(len(field) != 4 or not field.isdigit() for field in counts):
        raise ValueError("Unrecognized HSPICE POST header.")
    try:
        version = int(header[16:24])
    except ValueError as error:
        raise ValueError("Unrecognized HSPICE POST header.") from error
    automatic, probed, sweep_count = map(int, counts)
    if version not in (9601, 2001, 2013):
        raise ValueError("HSPICE POST version must be 9601, 2001 or 2013.")
    size = automatic + probed
    if size < 2:
        raise ValueError("HSPICE results contain no waveform variables.")
    tokens = header.split()
    suffix = tokens[-(size * 2 + sweep_count):]
    if len(suffix) != size * 2 + sweep_count:
        raise ValueError("Incomplete HSPICE variable declarations.")
    try:
        codes = list(map(int, suffix[:size]))
    except ValueError as error:
        raise ValueError("Unrecognized HSPICE variable declarations.") from error
    names = [part.decode("utf-8", errors="replace") for part in suffix[size:]]
    names = [name + ")" * max(0, name.count("(") - name.count(")")) for name in names]
    axis = names[0]
    ac = extension.startswith(".ac") or axis.upper() in ("FREQUENCY", "HERTZ", "FREQ")
    if ac:
        caption, unit = "AC Analysis", "Hz"
    elif extension.startswith(".tr") or axis.upper() == "TIME":
        caption, unit = "Transient Analysis", "s"
    else:
        caption, unit = "DC Sweep", axis
    widths = [2 if ac and code % 7 == 1 else 1 for code in codes]
    widths[0] = 1
    parameters=names[size:]
    # HB POST includes the literal heading "sweep" ahead of the parameter names.
    # It carries no sample value. Ordinary transient/AC sweep layouts stay independent.
    if re.fullmatch(r"\.hb\d+",extension) and parameters[:1]==["sweep"]:
        parameters=parameters[1:]
    return version, caption, unit, names[:size], parameters, widths


def _samples(numbers, widths, sweep_count):
    for first in numbers:
        if sweep_count:
            parameters = [first]
            for _ in range(sweep_count - 1):
                parameters.append(next(numbers, None))
            coordinate = next(numbers, None)
        else:
            parameters, coordinate = [], first
        columns = [[] for _ in widths]
        while coordinate is not None and not math.isclose(coordinate, _TERMINATOR, rel_tol=1e-6):
            if not math.isfinite(coordinate):
                raise ValueError("HSPICE results contain a non-finite sweep coordinate.")
            columns[0].append(coordinate)
            for width, column in zip(widths[1:], columns[1:]):
                real = next(numbers, None)
                imag = next(numbers, None) if width == 2 else 0
                if real is None or imag is None:
                    raise ValueError("Truncated HSPICE waveform samples.")
                column.append(complex(real, imag) if width == 2 else real)
            coordinate = next(numbers, None)
        if coordinate is None or not columns[0]:
            raise ValueError("Incomplete or empty HSPICE waveform run.")
        yield parameters, columns


def read_hspice(path):
    """Return (plot name, dataset) pairs from the HSPICE waveform file."""
    from waveview import Dataset, Signal

    path = Path(path)
    content = path.read_bytes()
    endian = {b"\x04\0\0\0": "<", b"\0\0\0\x04": ">"}.get(content[:4])
    if endian:
        blocks = _blocks(memoryview(content), endian)
        sections = []
        for block in blocks:
            piece = bytes(block)
            sections.append(piece)
            if _MARKER in b"".join(sections[-2:]):
                break
        header, marker, _ = b"".join(sections).partition(_MARKER)
    else:
        header, marker, body = content.partition(_MARKER)
        header = header.replace(b"\r", b"").replace(b"\n", b"")
    if not marker:
        raise ValueError("HSPICE POST header is missing its end marker.")
    version, caption, unit, names, parameter_names, widths = _layout(header, path.suffix.lower())
    if endian:
        numbers = (_mixed_values(blocks, endian, widths, len(parameter_names)) if version == 2013
                   else _binary_values(blocks, endian, version))
    else:
        numbers = _ascii_values(body)
    carrier=None
    if re.fullmatch(r"\.pn\d+",path.suffix.lower()):
        field=re.search(rb"carrier_mag:\s*([-+0-9.eEdD]+)",header,re.I)
        if field:
            v=float(field[1].lower().replace(b"d",b"e"))
            if math.isfinite(v) and v>0:carrier=v
    plots = []
    for parameters, columns in _samples(numbers, widths, len(parameter_names)):
        axis = columns[0]
        if any(a > b for a, b in zip(axis, axis[1:])):
            # Use ascending coordinates for interpolation, retaining ties in original order.
            order = sorted(range(len(axis)), key=axis.__getitem__)
            axis = [axis[index] for index in order]
        else:
            order = None
        signals = []
        for name, width, values in zip(names[1:], widths[1:], columns[1:]):
            if order is not None:
                values = [values[index] for index in order]
            if width == 2:
                for suffix, transform in (
                    ("Re", lambda value: value.real),
                    ("Im", lambda value: value.imag),
                    ("幅值", abs),
                    ("相位 °", lambda value: math.degrees(math.atan2(value.imag, value.real))),
                ):
                    signals.append(Signal(f"{name} · {suffix}", axis, list(map(transform, values))))
            else:
                signals.append(Signal(name, axis, values))
        label = caption
        if parameters:
            label += " · " + ", ".join(f"{name}={value:g}" for name, value in zip(parameter_names, parameters))
        coordinates = dict(zip(parameter_names, parameters))
        if not all(math.isfinite(number) for number in coordinates.values()):
            raise ValueError("HSPICE sweep parameters must be finite.")
        plots.append((label, Dataset(signals, axis[0], axis[-1], unit, coordinates,carrier_magnitude=carrier)))
    if not plots:
        raise ValueError("HSPICE file contains no waveform results.")
    if len(plots) > 1 and not parameter_names:
        return [(f"{label} · #{index}", dataset) for index, (label, dataset) in enumerate(plots, 1)]
    return plots
