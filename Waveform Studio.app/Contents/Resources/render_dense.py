"""Pixel-limited waveform rendering for views with many samples per pixel."""

import math
from bisect import bisect_left
from amplitude_axis import draw_clipped


def _columns(viewer, times, lo, hi):
    """Partition actual events at pixel edges, using the viewer's axis transform."""
    width = int(viewer.width)
    start = bisect_left(times, viewer.left, 0, hi)
    for col in range(width):
        pixel = viewer.GUTTER + col
        stop = hi if col == width - 1 else bisect_left(
            times, viewer.to_time(pixel + 1), start, hi)
        yield pixel, start, stop
        start = stop


def _interpolate(times, values, left_index, t):
    a, b = values[left_index:left_index + 2]
    if not math.isfinite(a) or not math.isfinite(b):
        return None
    fraction = (t - times[left_index]) / (times[left_index + 1] - times[left_index])
    return (1 - fraction) * a + fraction * b


def draw_analog(viewer, signal, lo, hi, top, color, axis=None):
    times, values = signal.time, signal.values
    compressed = []
    axis = axis or {}
    logarithmic = axis.get("scale") == "log"
    valid = (lambda y: math.isfinite(y) and y > 0) if logarithmic else math.isfinite

    def point(i):
        return (viewer.position(times[i]), values[i])

    # Preserve interpolation at both viewport boundaries, without extrapolating
    # a trace beyond the first and last recorded sample.
    if times[lo] < viewer.left and lo + 1 < len(times):
        value = _interpolate(times, values, lo, viewer.left)
        if value is not None:
            compressed.append((viewer.GUTTER, value))

    if hi-lo < max(256, 4*viewer.width):
        start = bisect_left(times, viewer.left, 0, hi)
        compressed.extend(point(i) if valid(values[i]) else None for i in range(start, hi))
    else:
        for _, start, stop in _columns(viewer, times, lo, hi):
            if start == stop:
                continue
            samples = values[start:stop]
            if all(map(valid, samples)):
                minimum, maximum = min(samples), max(samples)
                indices = {start, stop - 1, start + samples.index(minimum), start + samples.index(maximum)}
                compressed.extend(point(i) for i in sorted(indices))
            else:
                # A gap within a pixel must break the line. Isolate the finite
                # extrema in that pixel, preserving peaks without bridging the gap.
                if valid(samples[0]):
                    compressed.append(point(start))
                compressed.append(None)
                finite = [v for v in samples if valid(v)]
                if finite:
                    for value in set((min(finite), max(finite))):
                        compressed.extend((point(start + samples.index(value)), None))
                if valid(samples[-1]):
                    compressed.append(point(stop - 1))

    if 0 < hi < len(times) and times[hi - 1] < viewer.right:
        value = _interpolate(times, values, hi - 1, viewer.right)
        if value is not None:
            compressed.append((viewer.GUTTER + viewer.width, value))
    limits = axis.get("limits")
    if limits is None:
        finite = [pair[1] for pair in compressed if pair is not None and valid(pair[1])]
        if not finite:
            if logarithmic:
                viewer.canvas.create_text(viewer.GUTTER+10, top+42, text="当前区间没有正值",
                                          anchor="w", fill="#aabed1")
            return
        minimum, maximum = min(finite), max(finite)
    else:
        minimum, maximum = limits
    viewer.monitors.ranges[id(signal)] = (minimum, maximum)
    if logarithmic:
        viewer.canvas.create_text(viewer.GUTTER-6, top+50, text="log", anchor="e", fill="#aabed1")
    for y, value in ((top + 20, maximum), (top + 83, minimum)):
        viewer.canvas.create_text(viewer.GUTTER - 6, y, text=f"{value:.4g}", anchor="e", fill="#aabed1")
    draw_clipped(viewer, compressed, minimum, maximum, logarithmic, top, color)


def _logic(viewer, signal, lo, hi, top, color):
    """Draw stable intervals and mark pixel columns containing transitions."""
    c = viewer.canvas
    times, values = signal.time, signal.values
    first_x = viewer.position(max(times[0], viewer.left))
    end_x = viewer.position(min(viewer.data.end, viewer.right))
    levels = {"0": top + 82, "1": top + 23}
    middle = top + 53

    def paint(x1, x2, state):
        x1, x2 = max(first_x, x1), min(end_x, x2)
        if x2 < x1:
            return
        mixed, unknown, value = state
        if mixed:
            c.create_rectangle(x1, top + 24, x2, top + 82, fill=color, outline="")
            if unknown:
                c.create_line(x1, middle, x2, middle, fill="#413654", width=2, dash=(2, 2))
        elif signal.kind == "bus":
            c.create_rectangle(x1, top + 32, x2, top + 72, outline=color)
            label = viewer.bus_label(value,signal)
            if x2 - x1 > 8 * len(label) + 6:
                c.create_text((x1 + x2) / 2, top + 52, text=label, fill=color)
        else:
            y = levels.get(value, middle)
            c.create_line(x1, y, x2, y, fill=color, width=2, dash=(3, 3) if unknown else ())
            if unknown and x2 - x1 > 20:
                c.create_text((x1 + x2) / 2, y - 9, text=value, fill=color)

    state = None
    x_start = None
    for pixel, start, stop in _columns(viewer, times, lo, hi):
        if pixel + 1 < first_x or pixel > end_x:
            continue
        # The previous event holds until the first event in the column. If
        # the first event is on the border it immediately replaces that state.
        previous = start - 1
        if start < stop:
            seen = set(values[start:stop])
            if previous >= 0 and viewer.position(times[start]) > pixel:
                seen.add(values[previous])
        elif previous >= 0:
            seen = {values[previous]}
        else:
            continue
        unknown = any("x" in v or "z" in v for v in seen)
        mixed = len(seen) > 1
        current = (mixed, unknown, None if mixed else next(iter(seen)))
        if current != state:
            if state is not None:
                paint(x_start, pixel, state)
                if signal.kind == "digital" and not mixed and not state[0]:
                    c.create_line(pixel, levels.get(state[2], middle), pixel, levels.get(current[2], middle),
                                  fill=color)
            x_start, state = pixel, current
    if state is not None:
        paint(x_start, end_x, state)


def draw_dense(viewer, signal, lo, hi, top, color):
    """Return True when this viewport used the display-resolution renderer."""
    if hi - lo < max(256, 4 * viewer.width):
        return False
    if signal.kind == "analog":
        draw_analog(viewer, signal, lo, hi, top, color)
    else:
        _logic(viewer, signal, lo, hi, top, color)
    return True
