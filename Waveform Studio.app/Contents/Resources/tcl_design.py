"""Local SPICE design handles and ConnectionView-style ACE queries."""

from dataclasses import dataclass
from pathlib import Path

from design_paths import passive_path, ports
from flat_spice import environments, flatten, write_flat_spice
from hspice_measure import scalar
from netlist_probe import NetExplorer, norm, read_netlist, wave_key


@dataclass
class Design:
    name: str
    graph: object
    scope: tuple = ()
    window: object = None
    waveform: str | None = None


class DesignCommands:
    def __init__(self, engine):
        self.engine = engine
        self.designs = {}
        self.active = None
        self.directory = Path.cwd()
        self.sequence = 0
        from design_stimuli import extract_measures,stimuli
        binding = {
            "sx_convert_stimuli":lambda out,span="200n":stimuli(self.design().graph,out,span),
            "sx_extract_PWL_source":lambda out:stimuli(self.design().graph,out,only_pwl=True),
            "sx_extract_meas":lambda out:extract_measures(self.design().graph,out),
            "sx_import_design": self.load,
            "sx_current_design": self.current,
            "sx_design_dir": self.set_directory,
            "sx_design_scope": self.set_scope,
            "sx_design_signal": self.signal,
            "sx_bind_waveform": self.bind_waveform,
            "sx_get_instance_definition": self.instance_definition,
            "sx_get_instance_parameter": self.instance_parameter,
            "sx_dump_connections": self.connections,
            "sx_trace_connection": self.trace,
            "sx_show_connections": self.show,
            "sx_param_report": self.parameters,
            "sx_report_net_wl": self.width_length,
            "sx_is_obj": self.is_object,
            "wvs_export_flat_spice": self.export,
            "sx_write_flatten_netlist": self.native_flatten,
            "sx_show_parasitic": self.parasitic,
            "sx_get_wave_schematic_name": self.wave_schematic_name,
            "wvs_design_lint": self.lint,
            "wvs_spice_lint": self.rule_check,
            "wvs_read_spice_diagnostics": self.read_diagnostics,
            "wvs_design_ports": self.ports,
            "wvs_trace_passive_path": self.passive_path,
        }
        for name, operation in binding.items():
            engine.register(name, operation)

    def is_object(self, handle):
        return int(handle == "NULL" or handle in self.designs or handle in self.engine.files or handle in self.engine.waves)

    def current(self, handle=None):
        if handle is not None:
            if handle not in self.designs:
                matches = [key for key, design in self.designs.items() if design.name.casefold() == handle.casefold()]
                if not matches:
                    raise ValueError(f"未载入设计 {handle}。")
                handle = matches[0]
            self.active = handle
        return self.active or "NULL"

    def design(self):
        if self.active is None:
            raise ValueError("请先使用 sx_import_design 载入 SPICE 设计。")
        return self.designs[self.active]

    def set_directory(self, path):
        directory = Path(path).expanduser()
        if not directory.is_absolute():
            directory = self.directory / directory
        if not directory.is_dir():
            raise ValueError(f"设计目录不存在：{directory}")
        self.directory = directory.resolve()

    def load(self, *arguments):
        if len(arguments) % 2 or len(arguments) not in (2, 4):
            raise ValueError("使用 sx_import_design -design 名称 -spice 文件。")
        options = dict(zip(arguments[::2], arguments[1::2]))
        if options.keys() - {"-design", "-spice"} or not options.get("-spice"):
            raise ValueError("本地设计导入支持 -design 名称和 -spice 文件。")
        source = Path(options["-spice"]).expanduser()
        if not source.is_absolute():
            source = self.directory / source
        graph = read_netlist(source)
        name = options.get("-design", source.stem)
        existing = next((key for key, design in self.designs.items() if design.name.casefold() == name.casefold()), None)
        if existing is None:
            self.sequence += 1
            existing = f"wvs_design_{self.sequence}"
        elif (window := self.designs[existing].window) is not None and window.win.winfo_exists():
            window.win.destroy()
        self.designs[existing] = Design(name, graph)
        self.active = existing
        return existing

    def scope(self, name):
        design = self.design()
        key = norm(name)
        root_names = {"", "top", norm(design.graph.top), norm(design.name), "topcell"}
        if key in root_names:
            return ()
        root, _, rest = key.partition("/")
        absolute = root in root_names or name.startswith("/")
        key = rest if root in root_names else key
        choices = [key] if absolute else [norm("/".join((*design.scope, key))), key]
        for candidate in choices:
            matches = [path for path in design.graph.scopes if norm("/".join(path)) == candidate]
            if len(matches) == 1:
                return matches[0]
            if matches:
                break
        raise ValueError(f"无法唯一定位设计作用域 {name}。")

    def set_scope(self, name):
        self.design().scope = self.scope(name)

    def net(self, name):
        design = self.design()
        graph = design.graph
        scope = graph.scopes[design.scope]
        lookup = name.casefold()
        if lookup in scope.nets:
            return scope.nets[lookup][1]
        qualified = wave_key(name)
        local = {net for key, (_, net) in scope.nets.items() if norm(key) == qualified}
        if len(local) == 1:
            return next(iter(local))
        candidates = graph.match(name)
        if len(candidates) != 1:
            raise ValueError(f"无法唯一定位设计网 {name}。")
        return next(iter(candidates))

    def bind_waveform(self, design, source):
        target = self.designs.get(design)
        if target is None:
            target = next((item for item in self.designs.values() if design.casefold() in
                           {item.name.casefold(), Path(item.graph.origin).name.casefold()}), None)
        if target is None:
            return f"Can't find design {design}!"
        if source in self.engine.files:
            target.waveform = source
            return ""
        path = Path(source).expanduser()
        if not path.is_file():
            return "NULL", f"Can't find waveform file {source}!"
        resolved = path.resolve()
        existing = next((handle for handle, file in self.engine.files.items() if file.path == resolved), None)
        if existing is not None:
            target.waveform = existing
            return ""
        opened = self.engine.open(str(path))
        handle = opened if isinstance(opened, str) else next(iter(opened), "NULL")
        target.waveform = handle if handle != "NULL" else None
        return handle

    def signal(self, name):
        try:
            net = self.net(name)
        except ValueError:
            return ()
        handle = self.design().waveform or self.engine.current
        if handle not in self.engine.files:
            return ()
        run = self.engine.files[handle]
        ids = self.design().graph.waveform_indices(net, run.data.signals)
        return tuple(run.waves[index] for index in ids)

    def connections(self, name):
        graph = self.design().graph
        return tuple(("/".join((*path, device)), pin, source)
                     for path, device, pin, source in graph.links[self.net(name)])

    def show(self, name):
        design = self.design()
        net = self.net(name)
        connections = self.connections(name)
        if self.engine.viewer is not None:
            viewer = self.engine.viewer
            bound = self.engine.files.get(design.waveform)
            if bound is not None and viewer.data is not bound.data:
                for index, (_, dataset, _) in enumerate(viewer.runs):
                    if dataset is bound.data:
                        viewer.switch(index)
                        break
            if design.window is None or not design.window.win.winfo_exists():
                design.window = NetExplorer(self.engine.viewer, design.graph, design.name)
            aliases = design.graph.nets[net]
            path, local = next((alias for alias in aliases if alias[0] == design.scope), aliases[0])
            design.window.select_path(path, local)
            design.window.win.lift()
        return connections

    def trace(self, name):
        design = self.design()
        net = self.net(name)
        return tuple("/".join((*path, local)) for path, local in design.graph.nets[net])

    def ports(self, scope=None):
        design = self.design()
        return ports(design.graph, design.scope if scope is None else self.scope(scope))

    def passive_path(self, first, second):
        return passive_path(self.design().graph, self.net(first), self.net(second))

    @staticmethod
    def finding_rows(rows):
        return tuple((row.severity, row.code, row.source, row.line, row.object, row.message) for row in rows)

    def rule_check(self, *options):
        from spice_lint import lint_local, run_vendor

        graph = self.design().graph
        if not options:
            return self.finding_rows(lint_local(graph))
        if options == ("-vendor",):
            return self.finding_rows(run_vendor(graph.origin))
        if len(options) == 2 and options[0] == "-ssh":
            return self.finding_rows(run_vendor(graph.origin, options[1]))
        raise ValueError("使用 wvs_spice_lint、wvs_spice_lint -vendor 或 wvs_spice_lint -ssh 主机。")

    def read_diagnostics(self, path):
        from spice_lint import read_lint_report

        return self.finding_rows(read_lint_report(path))

    def instance(self, name):
        design = self.design()
        key = norm(name)
        if "/" in key:
            path, _, key = key.rpartition("/")
            scope = self.scope(path)
        else:
            scope = design.scope
        matches = [item for item in design.graph.scopes[scope].cell.devices if item.name.casefold() == key]
        if len(matches) != 1:
            raise ValueError(f"无法唯一定位元件 {name}。")
        return scope, matches[0]

    def instance_definition(self, name):
        return self.instance(name)[1].master

    def instance_values(self, name):
        design = self.design()
        scope, item = self.instance(name)
        values = environments(design.graph)
        child = (*scope, item.name)
        if child in values:
            cell = design.graph.scopes[child].cell
            declared = cell.parameters.keys() | item.parameters.keys()
            return {key: val for key, val in values[child].items() if key in declared}
        env = values[scope]
        expressions = dict(item.parameters)
        if item.expression:
            expressions[item.master.lower()] = item.expression
        result = {}
        for key, expression in expressions.items():
            try:
                result[key] = scalar(expression, env)
            except (ValueError, ArithmeticError):
                result[key] = expression
        return result

    def instance_parameter(self, name, parameter):
        values = self.instance_values(name)
        key = parameter.casefold()
        if key not in values:
            raise ValueError(f"{name} 没有可读取的参数 {parameter}。")
        return values[key]

    def parameters(self, name=None):
        design = self.design()
        if not name:
            return tuple(environments(design.graph)[design.scope].items())
        try:
            return tuple(self.instance_values(name).items())
        except ValueError:
            from design_reports import parameter_rows

            net = self.net(name)
            return tuple(parameter_rows(design.graph, design.scope, net=net))

    def width_length(self, name):
        graph = self.design().graph
        net = self.net(name)
        results = []
        seen = set()
        for path, device, _, _ in graph.links[net]:
            label = "/".join((*path, device))
            absolute = "TOP/" + label
            if label in seen or self.instance_definition(absolute) != "M":
                continue
            seen.add(label)
            values = self.instance_values(absolute)
            results.append((label, values.get("w", ""), values.get("l", ""), values.get("m", "")))
        return tuple(results)

    def export(self, output, option=None):
        if option not in (None, "-partial"):
            raise ValueError("扁平导出只接受可选参数 -partial。")
        result = write_flat_spice(output, self.design().graph, partial=option == "-partial")
        return len(result.statements)

    def native_flatten(self, output):
        self.export(output)

    def parasitic(self, name):
        from design_reports import net_parasitics, open_report

        design = self.design()
        net = self.net(name)
        if self.engine.viewer is not None:
            self.show(name)
            open_report(design.window, "rc")
        return net_parasitics(design.graph, net)

    def wave_schematic_name(self, wave):
        if self.active is None:
            return ""
        design = self.design()
        matches = design.graph.match(self.engine.signal(wave).name)
        if len(matches) != 1:
            return ""
        aliases = design.graph.nets[next(iter(matches))]
        local = next(((path, name) for path, name in aliases if path == design.scope), aliases[0])
        return "/".join((*local[0], local[1]))

    def lint(self):
        result = flatten(self.design().graph)
        return tuple((*result.notes, *(f"未复制控制卡：{source} {card}" for source, card in result.omissions)))
