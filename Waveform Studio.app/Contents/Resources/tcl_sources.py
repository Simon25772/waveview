"""ACE file and sweep metadata over Waveform Studio's independent run objects."""

from pathlib import Path
import math
import re

from analysis_tools import TIME_SCALE
from text_wave_import import engineering_number


class SourceCommands:
    def __init__(self, engine):
        self.engine = engine
        procedures = {
            "sx_open_sim_file_read": self.open,
            "sx_open_wdf": self.open,
            "sx_close_sim_file": self.close,
            "sx_close_wdf": self.close,
            "sx_current_sim_file": self.current,
            "sx_first_wdf": self.first,
            "sx_next_wdf": self.follow,
            "sx_find_wdf": self.find,
            "sx_get_num_sweeps": lambda handle: len(self.group(handle)),
            "sx_get_sim_file_index": lambda handle: self.files().index(self.group(handle)[0]),
            "sx_get_sweep_parameters": self.parameters,
            "sx_get_sweep_condition": self.condition,
            "sx_get_sweep_conditions": self.conditions,
            "sx_extract_trace": self.extract,
            "sx_find_trace_in_file": self.find_trace,
            "sx_next_trace": self.next_trace,
        }
        for name, command in procedures.items():
            engine.register(name, command)

    def source(self, handle):
        if handle in self.engine.files:
            return handle
        if handle in self.engine.waves:
            return self.engine.waves[handle][0]
        raise ValueError("未知的文件或信号句柄。")

    @staticmethod
    def key(file):
        parameters = file.data.sweep_parameters
        return (file.path, file.title.partition(" · ")[0], file.data.unit, tuple(parameters)) if parameters else None

    def group(self, handle):
        root = self.source(handle)
        key = self.key(self.engine.files[root])
        if key is None:
            return [root]
        return [candidate for candidate, file in self.engine.files.items() if self.key(file) == key]

    def files(self):
        seen = set()
        output = []
        for handle in self.engine.files:
            if handle not in seen:
                output.append(handle)
                seen.update(self.group(handle))
        return output

    def open(self, path):
        loaded = self.engine.open(path)
        targets = (loaded,) if isinstance(loaded, str) else loaded
        output = tuple(dict.fromkeys(self.group(handle)[0] for handle in targets))
        if output:
            self.engine.current = output[-1]
        return output[0] if len(output) == 1 else output

    def close(self, handle):
        for item in self.group(handle):
            self.engine.close(item)

    def current(self, handle=None):
        result = self.engine.current_file(handle)
        return self.group(result)[0] if result != "NULL" else result

    def first(self):
        return next(iter(self.files()), "NULL")

    def follow(self, handle):
        return self.engine.follow(self.files(), self.group(handle)[0])

    def find(self, filename, kind=None):
        resolved = Path(filename).expanduser().resolve()
        for handle in self.files():
            file = self.engine.files[handle]
            if file.path.name != filename and file.path.resolve() != resolved:
                continue
            if kind is None:
                return handle
            axis = file.data.unit
            analysis = ("tran" if axis in TIME_SCALE else "ac" if axis.casefold() in ("hz", "khz", "mhz", "ghz")
                        else "dc")
            if kind.casefold() == analysis:
                return handle
        return "NULL"

    def script_parameters(self,handle):
        return getattr(self.engine.signal(handle),"declared_parameters",{}) if handle in self.engine.waves else {}

    def parameters(self, handle):
        if params:=self.script_parameters(handle):return tuple(params)
        file = self.engine.files[self.source(handle)]
        return tuple(file.data.sweep_parameters)

    @staticmethod
    def _with_names(flag):
        return flag is not None and flag.lower() in ("withname", "1", "true")

    def condition(self, handle, index, flag=None):
        if params:=self.script_parameters(handle):
            return self._format_condition({k:v[0] for k,v in params.items()},flag) if int(index)==0 else ()
        group = self.group(handle)
        index = int(index)
        if not 0 <= index < len(group):
            return ()
        return self._format_condition(self.engine.files[group[index]].data.sweep_parameters, flag)

    def _format_condition(self, parameters, flag):
        if self._with_names(flag):
            return " ".join(f"{name}={value:g}" for name, value in parameters.items())
        values = tuple(f"{value:g}" for value in parameters.values())
        return values[0] if len(values) == 1 else values

    def conditions(self, handle, flag=None):
        if self.script_parameters(handle):return (self.condition(handle,0,flag),)
        if not self.parameters(handle):
            return ()
        return tuple(self._format_condition(self.engine.files[item].data.sweep_parameters, flag)
                     for item in self.group(handle))

    def traces(self, handle):
        primary=self.engine.file_of(handle).waves[0]
        if primary in self.engine.family_handles:return self.engine.family_handles[primary]
        signal = self.engine.signal(handle)
        output = [self.engine.find(file, signal.name) for file in self.group(handle)]
        return [candidate for candidate in output if candidate != "NULL"]

    def match_condition(self, file, text):
        fields = re.split(r"[,\s]+", text.strip())
        criteria = {}
        try:
            for field in fields:
                name, separator, value = field.partition("=")
                if not separator or not name or name in criteria:
                    return None
                criteria[name] = engineering_number(value)
        except ValueError:
            return None
        if not criteria or not all(map(math.isfinite, criteria.values())):
            return None
        for child in self.group(file):
            values = self.engine.files[child].data.sweep_parameters
            if all(name in values and math.isclose(values[name], value, rel_tol=1e-12)
                   for name, value in criteria.items()):
                return child
        return None

    def find_trace(self, file, name, condition):
        child = self.match_condition(file, condition)
        return self.engine.find(child, name) if child is not None else "NULL"

    def extract(self, signal, selector, *args):
        handle = self.engine.scanner.resolve(signal)
        if selector == "-trace":
            if len(args) != 1:
                raise ValueError("请提供 -trace 的零起点序号。")
            index = int(args[0])
            choices = self.traces(handle)
            return choices[index] if 0 <= index < len(choices) else "NULL"
        if args:
            raise ValueError("扫描条件应为参数名=数值。")
        return self.find_trace(self.source(handle), self.engine.signal(handle).name, selector)

    def next_trace(self, handle):
        if handle not in self.engine.waves:
            return ""
        options = self.traces(handle)
        if handle not in options:return options[0] if options else ""
        index = options.index(handle) + 1
        return options[index] if index < len(options) else ""
