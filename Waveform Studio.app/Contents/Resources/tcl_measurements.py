"""Local implementations of the ACE waveform measurement procedure family."""

from bisect import bisect_left, bisect_right
import cmath
from heapq import merge
from itertools import groupby
import math
import re
from statistics import fmean, stdev

from analysis_tools import TIME_SCALE, clipped, measure, numeric, sample
from frequency_metrics import complex_pairs,crossing_fraction,first_margin
from text_wave_import import engineering_number
from timing_tools import edge_runs


_BASIC = {"min": "最小值", "max": "最大值", "peak2peak": "峰峰值", "average": "加权平均值"}
_WAVE_NAMES = {"threshold": "THRESHOLD", "period": "PERIOD", "freq": "FVST",
               "duty": "DUTY", "width": "WIDTH", "risefall": "RISEFALL",
               "slewrate": "SLEWRATE", "delay2": "DELAY", "crossing": "CROSSING"}
_SINGLE_LEVEL = {"-y", "-ytype", "-yrange"}
_TWO_LEVELS = {"-y1", "-y2", "-ytype", "-yrange"}
_OUTPUT = {"-outstyle", "-count"}


def _settled_range(signal, bounds):
    _, values = clipped(signal, bounds)
    finite = [value for value in values if math.isfinite(value)]
    if not finite:
        raise ValueError("测量区间内没有有效数值。")
    return min(finite), max(finite)


def _match_sides(first, second, reset=()):
    for start in first:
        stop_index = bisect_left(second, start)
        if stop_index == len(second):
            break
        stop = second[stop_index]
        reset_index = bisect_right(reset, start)
        if reset_index < len(reset) and reset[reset_index] < stop:
            continue
        yield start, stop


def yield_summary(values,lo,hi):
    if not values:
        raise ValueError("良率区间内没有有效采样。")
    passed = sum(lo <= value <= hi for value in values)
    center = fmean(values)
    deviation = stdev(values) if len(values) > 1 else 0
    distance = min(hi - center, center - lo)
    if deviation:
        cpk = distance / (3 * deviation)
        dpu = sum(math.erfc(abs(limit - center) / (deviation * math.sqrt(2))) / 2 for limit in (lo, hi))
    else:
        cpk = math.copysign(math.inf, distance) if distance else math.nan
        dpu = math.nan
    return {"yield": passed / len(values), "npass": passed, "nfail": len(values) - passed,
            "cpk": cpk, "dpu": dpu}


class MeasurementCommands:
    def __init__(self, engine):
        self.engine = engine
        self.return_null = False
        self.analysis_filter = None
        for name in (*_BASIC, "baseline", "topline"):
            engine.register("sx_meas_" + name, lambda wave, *args, name=name: self.basic(name, wave, args))
        for name in ("period", "freq", "duty", "width", "threshold", "risefall", "slewrate", "delay2", "crossing"):
            engine.register("sx_meas_" + name, lambda wave, *args, name=name: self.waveform(name, wave, args))
        for name in ("lowpass", "highpass", "gain_m", "phase_m"):
            engine.register("sx_meas_" + name, lambda wave, *args, name=name: self.frequency(name, wave, args))
        for name, action in (
            ("sx_meas_delay", self.delay), ("sx_meas_fail_return_NULL", self.fail_null),
            ("sx_meas_yield", self.yield_stats), ("sx_get_unit", self.unit),
            ("sx_analysis_type", self.analysis_type),
        ):
            engine.register(name, action)

    def fail_null(self):
        self.return_null = True

    def missing(self, name):
        if self.return_null:
            return "NULL"
        raise ValueError(f"sx_meas_{name} 没有找到满足条件的测量结果。")

    def handle(self, value):
        return self.engine.scanner.resolve(value)

    def unit(self, value):
        handle = self.handle(value)
        if handle in self.engine.scanner.units:
            return self.engine.scanner.units[handle]
        signal = self.engine.signal(handle)
        if unit := getattr(signal, "unit", ""):
            return unit
        name = signal.name
        match = re.match(r"(?:^|\.)[vi]\(", name, re.I)
        return match[0].strip(".")[0].upper().replace("I", "A") if match else ""

    def analysis_type(self, value):
        key = value.casefold()
        if key not in ("ac", "dc", "tran"):
            raise ValueError("未知的分析类型字符串。")
        self.analysis_filter = key

    def select_analyses(self, plots):
        if not self.analysis_filter or len(plots) < 2:
            return plots
        matching = []
        for title, data in plots:
            if data.unit in TIME_SCALE:
                kind = "tran"
            elif data.unit.casefold() in ("hz", "khz", "mhz", "ghz"):
                kind = "ac"
            elif data.unit in ("V", "A", "sweep") or "dc" in title.casefold():
                kind = "dc"
            else:
                kind = None
            if kind == self.analysis_filter:
                matching.append((title, data))
        return matching or plots

    @staticmethod
    def pair(text):
        values = re.split(r"[,\s]+", text.strip())
        if len(values) != 2:
            raise ValueError("测量范围需要两个数值，例如 {0,2e-9}。")
        lo, hi = map(engineering_number, values)
        if not math.isfinite(lo) or not math.isfinite(hi) or lo > hi:
            raise ValueError("测量范围必须为有限的升序数值。")
        return lo, hi

    def options(self, arguments, values, flags=()):
        opts = {}
        index = 0
        while index < len(arguments):
            key = arguments[index]
            index += 1
            if key in opts:
                raise ValueError(f"重复的测量选项：{key}")
            if key in flags:
                opts[key] = True
                continue
            if key not in values or index == len(arguments):
                raise ValueError(f"未知的测量选项或缺少值：{key}")
            option = arguments[index]
            index += 1
            if key in ("-xrange", "-refxrange", "-yrange") and not re.search(r"[,\s]", option):
                if index < len(arguments) and arguments[index] not in values and arguments[index] not in flags:
                    option += "," + arguments[index]
                    index += 1
            if key == "-outstyle" and option == "list":
                names = ("x", "y", "xy")
                if index < len(arguments) and arguments[index] in names:
                    option = arguments[index]
                    index += 1
                else:
                    option = "y"
            elif key == "-outstyle" and option != "waveform":
                raise ValueError("输出应为 -outstyle list x|y|xy 或 waveform。")
            opts[key] = option
        return opts

    def trace(self, handle, opts):
        if "-trace" not in opts:
            return handle
        index = int(opts["-trace"])
        related = self.engine.sources.traces(handle)
        if not 0 <= index < len(related):
            raise ValueError("波形的 trace 序号超出范围。")
        return related[index]

    def bounds(self, handle, opts, key="-xrange"):
        data = self.engine.file_of(handle).data
        if key not in opts:
            return data.start, data.end
        factor = self.engine.scale(handle)
        return tuple(x / factor for x in self.pair(opts[key]))

    def output(self, name, handle, points, opts):
        if not points:
            if opts.get("-outstyle", "waveform") != "waveform":
                return ()
            return self.missing(name)
        mode = opts.get("-outstyle", "waveform")
        if mode == "waveform":
            source_name = self.engine.signal(handle).name
            scanner = self.engine.scanner
            wave = scanner.new_signal(f"{_WAVE_NAMES[name]}_{source_name}", "real")
            for x, y in points:
                scanner.append_real(wave, x, y)
            return wave
        column = {"x": 0, "y": 1, "xy": None}[mode]
        values = tuple(row if column is None else row[column] for row in points)
        count = opts.get("-count", "all")
        if count in ("all", "0"):
            return values
        ordinal = len(values) if count == "last" else int(count)
        return values[ordinal - 1] if 0 < ordinal <= len(values) else ()

    def basic(self, name, source, arguments):
        handle = self.handle(source)
        opts = self.options(arguments, {"-trace", "-xrange"})
        handle = self.trace(handle, opts)
        signal = self.engine.signal(handle)
        bounds = self.bounds(handle, opts)
        if name in ("baseline", "topline"):
            lo, hi = _settled_range(signal, bounds)
            return lo if name == "baseline" else hi
        rows = dict((label, value) for label, value, _ in
                    measure(signal, bounds, self.engine.file_of(handle).data.unit))
        value = rows[_BASIC[name]]
        return value if value is not None else self.missing(name)

    @classmethod
    def threshold(cls, signal, bounds, opts, key="-y", default=50):
        text = opts.get(key)
        mode = opts.get("-ytype", "level").lower()
        value = default if text is None else engineering_number(text)
        if text is not None and mode == "level":
            return value
        lower, upper = cls.pair(opts["-yrange"]) if "-yrange" in opts else _settled_range(signal, bounds)
        return lower + (upper - lower) * value / 100

    @staticmethod
    def runs(signal, bounds, level):
        up = edge_runs(signal, bounds, True, level)[0]
        down = edge_runs(signal, bounds, False, level)[0]
        return [(r.edges, f.edges) for r, f in zip(up, down)]

    @staticmethod
    def polarity(value, aliases):
        if value not in aliases:
            raise ValueError(f"无效的极性：{value}")
        return aliases[value]

    def waveform(self, name, source, arguments):
        handle = self.handle(source)
        base = {"-xrange", "-trace"} | _OUTPUT
        specifications = {
            "threshold": ({"-y", "-trigger"}, set()),
            "period": (_SINGLE_LEVEL | {"-trigger"}, set()),
            "freq": (_SINGLE_LEVEL | {"-trigger"}, set()),
            "width": (_SINGLE_LEVEL | {"-pulsetype"}, set()),
            "duty": (_SINGLE_LEVEL, {"-negative"}),
            "risefall": (_TWO_LEVELS | {"-edgetype", "-trigger"}, set()),
            "slewrate": (_TWO_LEVELS | {"-edgetype", "-trigger"}, set()),
            "delay2": (_TWO_LEVELS | {"-refwave", "-trigger", "-reftrigger", "-refxrange", "-premise"}, {"-closestedge"}),
            "crossing": ({"-refwave"}, set()),
        }
        keys, flags = specifications[name]
        opts = self.options(arguments, keys | base, flags)
        handle = self.trace(handle, opts)
        signal = self.engine.signal(handle)
        bounds = self.bounds(handle, opts)
        factor = self.engine.scale(handle)
        if name in ("risefall", "slewrate"):
            points = self.risefall(signal, bounds, opts, factor, name == "slewrate")
        elif name == "delay2":
            points = self.delay_two(handle, opts, bounds)
        elif name == "crossing":
            points = self.crosses(handle, opts, bounds)
        elif name == "threshold":
            if "-y" not in opts:
                raise ValueError("阈值测量需要 -y。")
            level = engineering_number(opts["-y"])
            trigger = self.polarity(opts.get("-trigger", "either"),
                                    {"rise": (0,), "fall": (1,), "either": (0, 1)})
            points = self.threshold_points(signal, bounds, level, trigger, factor)
        else:
            level = self.threshold(signal, bounds, opts)
            points = self.cycles(name, self.runs(signal, bounds, level), opts, factor)
        return self.output(name, handle, sorted(points, key=lambda point: point[0]), opts)

    @classmethod
    def cycles(cls, name, runs, opts, factor):
        for rising, falling in runs:
            if name in ("period", "freq"):
                trigger = cls.polarity(opts.get("-trigger", "rise"), {"rise": "rise", "fall": "fall", "either": "either"})
                edges = falling if trigger == "fall" or (trigger == "either" and len(rising) < 2) else rising
                for start, stop in zip(edges, edges[1:]):
                    period = (stop - start) * factor
                    if period > 0:
                        yield stop * factor, 1 / period if name == "freq" else period
            elif name == "width":
                selector = cls.polarity(opts.get("-pulsetype", "either"),
                                         {"up": (0,), "down": (1,), "either": (0, 1)})
                for side in selector:
                    first, second = (rising, falling) if side == 0 else (falling, rising)
                    for start, stop in _match_sides(first, second, first):
                        yield start * factor, (stop - start) * factor
            else:
                for first, last in zip(rising, rising[1:]):
                    index = bisect_left(falling, first)
                    if index < len(falling) and first < falling[index] <= last and first < last:
                        fraction = 100 * (falling[index] - first) / (last - first)
                        yield last * factor, 100 - fraction if opts.get("-negative") else fraction

    @staticmethod
    def threshold_points(signal, bounds, level, trigger, factor):
        if not math.isfinite(level):
            raise ValueError("阈值必须有限。")
        for run in MeasurementCommands.runs(signal, bounds, level):
            for group in trigger:
                for timestamp in run[group]:
                    yield timestamp * factor, level
        if signal.kind == "analog" and 1 in trigger:
            # ACE's falling-edge list retains both adjoining segments when a sample lands on the threshold.
            times, values = clipped(signal, bounds)
            for index in range(1, len(values) - 1):
                if values[index] == level and values[index - 1] > level > values[index + 1]:
                    yield times[index] * factor, level

    @classmethod
    def risefall(cls, signal, bounds, opts, factor, slope):
        low = cls.threshold(signal, bounds, opts, "-y1", 10)
        high = cls.threshold(signal, bounds, opts, "-y2", 90)
        if not low < high:
            raise ValueError("较低的边沿阈值必须小于较高阈值。")
        select = set(cls.polarity(opts.get("-edgetype", "either"),
                                  {"up": (0,), "down": (1,), "either": (0, 1)}))
        trigger = set(cls.polarity(opts.get("-trigger", "either"),
                                   {"rise": (0,), "fall": (1,), "either": (0, 1)}))
        for (low_up, low_down), (high_up, high_down) in zip(cls.runs(signal, bounds, low),
                                                           cls.runs(signal, bounds, high)):
            if 0 in select & trigger:
                for start, stop in _match_sides(low_up, high_up, low_down):
                    width = (stop - start) * factor
                    if width or not slope:
                        yield start * factor, (high - low) / width if slope else width
            if 1 in select & trigger:
                for start, stop in _match_sides(high_down, low_down, high_up):
                    width = (stop - start) * factor
                    if width or not slope:
                        yield start * factor, (low - high) / width if slope else width

    def delay(self, first, second, threshold_first, threshold_second, range_first, range_second):
        edges = []
        for source, threshold, bounds in ((first, threshold_first, range_first),
                                          (second, threshold_second, range_second)):
            handle = self.handle(source)
            factor = self.engine.scale(handle)
            limits = tuple(value / factor for value in self.pair(bounds))
            level = engineering_number(threshold)
            runs = self.runs(self.engine.signal(handle), limits, level)
            times = sorted(edge * factor for pair in runs for group in pair for edge in group)
            if not times:
                return self.missing("delay")
            edges.append(times[0])
        return edges[1] - edges[0]

    def delay_two(self, handle, opts, bounds):
        if "-refwave" not in opts:
            raise ValueError("延时测量需要 -refwave。")
        reference = self.handle(opts["-refwave"])
        source, target = self.engine.signal(handle), self.engine.signal(reference)
        factor, ref_factor = self.engine.scale(handle), self.engine.scale(reference)
        ref_bounds = self.bounds(reference, opts, "-refxrange")
        level = self.threshold(source, bounds, opts, "-y1")
        ref_level = self.threshold(target, ref_bounds, opts, "-y2")
        trigger = self.polarity(opts.get("-trigger", "either"),
                                {"rise": (0,), "fall": (1,), "either": (0, 1)})
        reference_trigger = self.polarity(opts.get("-reftrigger", "either"),
                                          {"rise": (0,), "fall": (1,), "either": (0, 1),
                                           "same": "same", "opposite": "opposite"})
        premise = self.polarity(opts.get("-premise", "either"),
                               {"positive": "positive", "negative": "negative", "either": "either"})
        if premise == "either" and opts.get("-closestedge"):
            premise = "positive"
        reference_runs = self.runs(target, ref_bounds, ref_level)
        refs = [[x * ref_factor for run in reference_runs for x in run[index]] for index in range(2)]
        for run in self.runs(source, bounds, level):
            for index in trigger:
                polarity = (index,) if reference_trigger == "same" else (1 - index,) if reference_trigger == "opposite" else reference_trigger
                targets = list(merge(*(refs[i] for i in polarity)))
                for value in run[index]:
                    x = value * factor
                    j = bisect_left(targets, x)
                    before = targets[j - 1] if j > 0 else None
                    after = targets[j] if j < len(targets) else None
                    if premise == "positive":
                        matching = x if after == x else before
                    elif premise == "negative":
                        matching = after
                    else:
                        candidates = [point for point in (before, after) if point is not None]
                        matching = min(candidates, key=lambda point: abs(x - point)) if candidates else None
                    if matching is not None:
                        yield x, x - matching

    def crosses(self, handle, opts, bounds):
        if "-refwave" not in opts:
            raise ValueError("交叉测量需要 -refwave。")
        other = self.handle(opts["-refwave"])
        first, second = self.engine.signal(handle), self.engine.signal(other)
        a, b = self.engine.scale(handle), self.engine.scale(other)
        left, right = bounds[0] * a, bounds[1] * a
        if not first.time or not second.time:
            return
        left = max(left, first.time[0] * a, second.time[0] * b)
        right = min(right, first.time[-1] * a, second.time[-1] * b)
        if left > right:
            return
        samples = merge((left, right), (x * a for x in first.time), (x * b for x in second.time))
        previous = None
        for x, _ in groupby(samples):
            if not left <= x <= right:
                continue
            y, z = sample(first, x / a), sample(second, x / b)
            if not (math.isfinite(y) and math.isfinite(z)):
                previous = None
                continue
            diff = y - z
            if diff == 0:
                yield x, y
            elif previous and previous[1] * diff < 0:
                start, earlier = previous
                edge = x if "digital" in (first.kind, second.kind) else start + (x - start) * (-earlier / (diff - earlier))
                yield edge, sample(first, edge / a)
            previous = x, diff

    def _complex_samples(self, handle):
        signal = self.engine.signal(handle)
        data = self.engine.file_of(handle).data
        base = signal.name.rsplit(" · ", 1)[0]
        pair = complex_pairs(data).get(base)
        if pair is None:
            times, values = clipped(signal, (data.start, data.end))
            return times, [complex(value, 0) for value in values]
        real, imag = pair
        if real.time == imag.time:
            return real.time, [complex(a, b) for a, b in zip(real.values, imag.values)]
        low = max(real.time[0], imag.time[0])
        high = min(real.time[-1], imag.time[-1])
        common = [x for x, _ in groupby(merge(real.time, imag.time)) if low <= x <= high]
        return common, [complex(sample(real, x), sample(imag, x)) for x in common]

    @staticmethod
    def _projection(value, mode):
        if mode == "real":
            return value.real
        if mode == "imag":
            return value.imag
        if mode == "phase":
            return math.degrees(cmath.phase(value))
        magnitude = abs(value)
        if mode == "magnitude":
            return magnitude
        if magnitude == 0:
            return -math.inf
        if mode == "dbm":
            return 10 * math.log10(magnitude) + 30
        return (10 if mode == "db10" else 20) * math.log10(magnitude)

    def frequency(self, name, source, arguments):
        handle = self.handle(source)
        available = ({"-y", "-yview", "-offset"} if name in ("lowpass", "highpass")
                     else {"-basedeg", "-trace"} | ({"-phase"} if name == "phase_m" else set()))
        opts = self.options(arguments, available)
        handle = self.trace(handle, opts)
        times, values = self._complex_samples(handle)
        factor = self.engine.scale(handle)
        if name in ("lowpass", "highpass"):
            if "-y" not in opts:
                raise ValueError("截止频率需要 -y。")
            mode = opts.get("-yview", "magnitude")
            if mode not in ("magnitude", "dbm", "db10", "db", "phase", "real", "imag"):
                raise ValueError("无效的 -yview。")
            level = engineering_number(opts["-y"]) + engineering_number(opts.get("-offset", "0"))
            if not math.isfinite(level):
                raise ValueError("频率阈值必须有限。")
            projected = [self._projection(z, mode) for z in values]
            for x1, x2, y1, y2 in zip(times, times[1:], projected, projected[1:]):
                if math.isfinite(y1) and math.isfinite(y2):
                    where = crossing_fraction(y1, y2, level, rising=name == "highpass")
                    if where is not None:
                        return (x1 + (x2 - x1) * where) * factor
            return self.missing(name)

        base_option = engineering_number(opts.get("-basedeg", "1"))
        phase_style = opts.get("-phase", "degree")
        if not math.isfinite(base_option) or phase_style not in ("degree", "radians"):
            raise ValueError("相位基准或单位无效。")
        basedeg = -180 if base_option else 0
        margin=first_margin(values,name,basedeg)
        if margin is None:return self.missing(name)
        return math.radians(margin) if name=="phase_m" and phase_style=="radians" else margin

    def _yield_summary(self, handle, opts):
        signal = self.engine.signal(handle)
        bounds = self.bounds(handle, opts)
        lo = self.threshold(signal, bounds, opts, "-y1", 0)
        hi = self.threshold(signal, bounds, opts, "-y2", 100)
        if not math.isfinite(lo) or not math.isfinite(hi) or lo > hi:
            raise ValueError("良率上下限必须有限且有效。")
        first, last = bisect_left(signal.time, bounds[0]), bisect_right(signal.time, bounds[1])
        values = [value for index in range(first, last) if math.isfinite(value := numeric(signal, index))]
        return yield_summary(values,lo,hi)

    def yield_stats(self, source, *arguments):
        handle = self.handle(source)
        arguments = list(arguments)
        output_kind, output_metric, x_kind = "list", "yield", "index"
        if "-outstyle" in arguments:
            index = arguments.index("-outstyle")
            if index + 2 >= len(arguments):
                raise ValueError("良率输出需要 -outstyle list yield|npass|nfail|cpk|dpu。")
            output_kind = arguments[index + 1]
            if output_kind == "list":
                output_metric = arguments[index + 2]
                del arguments[index:index + 3]
            elif output_kind == "waveform":
                section = arguments[index:index + 6]
                if len(section) != 6 or section[2] != "xval" or section[4] != "yval":
                    raise ValueError("良率波形输出需要 waveform xval parameter|index yval yield|cpk|dpu。")
                x_kind, output_metric = section[3], section[5]
                del arguments[index:index + 6]
            else:
                raise ValueError("不支持的良率输出类型。")
        if output_metric not in ("yield", "npass", "nfail", "cpk", "dpu"):
            raise ValueError("不支持的良率统计量。")
        if output_kind == "waveform" and (output_metric in ("npass", "nfail") or x_kind not in ("parameter", "index")):
            raise ValueError("良率波形需要 index/parameter 与 yield/cpk/dpu。")
        opts = self.options(arguments, _TWO_LEVELS | {"-xrange", "-trace"})
        handles = self.engine.sources.traces(handle)
        if "-trace" in opts:
            index = int(opts["-trace"])
            if not 0 <= index < len(handles):
                raise ValueError("良率测量的 trace 序号超出范围。")
        values = [self._yield_summary(wave, opts)[output_metric] for wave in handles]
        if output_kind == "list":
            return (tuple((value,) for value in values),)
        parameters = [self.engine.file_of(wave).data.sweep_parameters for wave in handles]
        if x_kind == "parameter" or all(len(item) == 1 for item in parameters):
            if any(len(item) != 1 for item in parameters):
                raise ValueError("参数横轴需要一维扫描。")
            coords = [next(iter(item.values())) for item in parameters]
        else:
            coords = list(range(len(handles)))
        scanner = self.engine.scanner
        wave = scanner.new_signal(f"{output_metric.upper()}_{self.engine.signal(handle).name}", "real")
        for x, y in sorted(zip(coords, values), key=lambda row: row[0]):
            scanner.append_real(wave, x, y)
        return wave
