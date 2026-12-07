"""Decode FST or GHW using the optional PyWellen Python package."""

import json
import math
import sys


_LOGIC_ALIASES = str.maketrans("uhwl-", "x1x0x")


def iter_signal_records(path):
    from pywellen import Waveform

    waveform = Waveform(str(path))
    scale = waveform.timescale
    exponents = {0: "s", -3: "ms", -6: "us", -9: "ns", -12: "ps", -15: "fs"}
    exponent = scale.unit.to_exponent() if scale is not None else None
    if scale is None:
        yield "ticks"
        multiplier = 1
    elif exponent in exponents:
        yield exponents[exponent]
        multiplier = scale.factor
    else:
        yield "s"
        multiplier = scale.factor * 10.0 ** exponent

    for variable in waveform.all_vars():
        is_real = variable.is_real
        is_logic = variable.is_bit_vector or variable.is_1bit
        width = variable.bitwidth
        kind = "analog" if is_real else "digital" if width == 1 and is_logic else "bus"
        times, values = [], []
        for tick, value in variable.tv:
            times.append(tick * multiplier)
            if is_real:
                value = float(value)
                value = value if math.isfinite(value) else None
            elif is_logic and isinstance(value, int):
                width = width or 1
                value = f"{value & ((1 << width) - 1):0{width}b}"
            elif is_logic:
                decoded = str(value).lower().translate(_LOGIC_ALIASES)
                value = decoded if all(character in "01xz" for character in decoded) else "x" * (width or 1)
            else:
                value = str(value) or "—"
            values.append(value)
        yield variable.full_name, kind, times, values


def main():
    for record in iter_signal_records(sys.argv[1]):
        print(json.dumps(record, ensure_ascii=True, allow_nan=False))


if __name__ == "__main__":
    main()
