"""Read Cadence ADE/OCEAN PSF ASCII runObject manifests and collect physical sweep results."""
from dataclasses import dataclass
import math
from pathlib import Path

from psf_import import _lines, _name, _tokens
from text_wave_import import engineering_number

_RESULT_SUFFIXES = {".tran", ".ac", ".dc", ".info", ".psf", ".psfascii", ".psfbin"}


@dataclass(frozen=True)
class Run:
    logs: tuple
    parent: str
    sweeping: tuple
    properties: dict


def _list(tokens, depth=0):
    if depth > 4:
        raise ValueError("ADE 运行对象的嵌套层级无效。")
    result = []
    for token in tokens:
        if token == ")":
            return result
        if token == "(":
            result.append(_list(tokens, depth + 1))
        else:
            result.append(_name(token) if token.startswith('"') else token)
    raise ValueError("ADE 运行对象列表缺少右括号。")


def _records(path, kind):
    with open(path, "rb") as stream:
        lines = iter(_lines(stream))
        if next(lines, (None, ""))[1] != "HEADER":
            raise ValueError("ADE 索引需要 PSF ASCII HEADER。")
        if not any(line == "VALUE" for _, line in lines):
            raise ValueError("ADE 索引缺少 VALUE 区。")
        tokens = iter(_tokens(lines))
        token = next(tokens, None)
        while token and token != "END":
            name = _name(token)
            if next(tokens, None) != f'"{kind}"' or next(tokens, None) != "(":
                raise ValueError(f"ADE 运行对象结构无效：{name}")
            fields = _list(tokens)
            token = next(tokens, None)
            metadata = {}
            if token == "PROP":
                if next(tokens, None) != "(":
                    raise ValueError(f"ADE 运行对象 PROP 无效：{name}")
                properties = _list(tokens)
                if len(properties) % 2 or not all(isinstance(field, str) for field in properties):
                    raise ValueError(f"ADE 运行对象参数无效：{name}")
                metadata = dict(zip(properties[::2], properties[1::2]))
                token = next(tokens, None)
            yield name, fields, metadata
        if token != "END":
            raise ValueError("ADE 索引缺少完整的记录列表。")


def read_manifest(path):
    runs = {}
    for name, fields, metadata in _records(path, "runObject"):
        if (len(fields) != 3 or not isinstance(fields[0], list) or not isinstance(fields[1], str)
                or not isinstance(fields[2], list)):
            raise ValueError(f"ADE 运行对象字段无效：{name}")
        if name in runs or not all(isinstance(value, str) for value in fields[0] + fields[2]):
            raise ValueError(f"ADE 运行对象名称或字段无效：{name}")
        runs[name] = Run(tuple(fields[0]), fields[1], tuple(fields[2]), metadata)
    if not runs:
        raise ValueError("ADE 索引没有仿真运行记录。")
    return runs


def _catalog_files(path):
    directory = path.resolve().parent
    by_name = {}
    for name, fields, _ in _records(path, "analysisInst"):
        if len(fields) < 3 or not isinstance(fields[1], str) or not isinstance(fields[2], str):
            raise ValueError(f"Spectre logFile 分析记录字段无效：{name}")
        if fields[2].upper() not in ("PSF", "PSFXL"):
            continue
        source = (directory / fields[1]).resolve()
        if not source.is_relative_to(directory):
            raise ValueError("Spectre logFile 的分析路径超出结果目录。")
        if source.suffix.casefold() in _RESULT_SUFFIXES and source.is_file():
            by_name[source] = name
    return by_name


def load_catalog(path):
    from file_input import load_plots

    results = []
    failures = []
    for source, name in _catalog_files(Path(path)).items():
        try:
            results.extend((title or name, data) for title, data in load_plots(source))
        except (ValueError, OSError) as error:
            failures.append(str(error))
    if not results:
        raise ValueError(failures[0] if failures else "Spectre logFile 没有可读取的本地分析结果。")
    return results


def _conditions(runs, name):
    chain = []
    visited = set()
    cursor = name
    while cursor:
        if cursor in visited or cursor not in runs:
            raise ValueError(f"ADE runObjFile 运行对象的父级不存在或成环：{name}")
        visited.add(cursor)
        chain.append(runs[cursor])
        cursor = runs[cursor].parent
    settings = {}
    for parent, child in zip(reversed(chain[1:]), reversed(chain[:-1])):
        for key in parent.sweeping:
            if key in child.properties:
                settings[key] = child.properties[key]
    return settings


def _result_files(directory, record):
    locations = [directory / log for log in record.logs if log and Path(log).name.casefold() == "logfile"]
    base = record.properties.get("dataDir")
    if base:
        result = directory / base
        locations.extend((result / "psf" / "logFile", result / "logFile"))
    catalogs = list(dict.fromkeys(log.resolve() for log in locations if log.is_file()))
    if catalogs:
        return list(dict.fromkeys(source for log in catalogs for source in _catalog_files(log)))
    directories = dict.fromkeys(log.parent.resolve() for log in locations if log.parent.is_dir())
    found = []
    for folder in directories:
        for path in sorted(folder.iterdir()):
            if path.is_file() and not path.name.startswith(".") and path.suffix.casefold() in _RESULT_SUFFIXES:
                found.append(path)
    return found


def load_ade(path):
    from file_input import load_plots

    path = Path(path).resolve()
    runs = read_manifest(path)
    children = {record.parent for record in runs.values() if record.parent}
    plots = []
    for name, record in runs.items():
        settings = _conditions(runs, name)
        if name in children or (not record.parent and not any(record.logs)):
            continue
        numeric = {}
        for key, value in settings.items():
            try:
                number = engineering_number(value)
            except ValueError:
                continue
            if math.isfinite(number):
                numeric[key] = number
        imported = []
        failures = []
        for result in _result_files(path.parent, record):
            try:
                result_plots = load_plots(result)
            except (OSError, ValueError) as error:
                failures.append(f"{result.name}: {error}")
                continue
            for analysis, data in result_plots:
                collision = numeric.keys() & data.sweep_parameters.keys()
                if any(numeric[key] != data.sweep_parameters[key] for key in collision):
                    raise ValueError(f"ADE 运行对象和结果文件的扫描条件冲突：{name}")
                data.sweep_parameters = {**numeric, **data.sweep_parameters}
                data.result_properties = settings.copy()
                caption = (analysis or result.name).replace(" · ", " / ")
                imported.append((f"{caption} · {name}", data))
        if not imported:
            reason = failures[0] if failures else "找不到受支持的本地 PSF 结果文件"
            raise ValueError(f"ADE 运行 {name} 无法读取：{reason}")
        plots.extend(imported)
    if not plots:
        raise ValueError("ADE runObjFile 没有包含可打开的运行结果。")
    return plots
