"""Numeric instance properties from Spectre PSF ASCII operating-point info reports."""

from dataclasses import dataclass

from psf_import import _TOKEN, _lines, _name


_NUMBER_TYPES = {"FLOAT", "INT", "LONG", "BYTE", "DOUBLE"}


@dataclass(frozen=True)
class Property:
    value: float
    unit: str = ""


class _Tokens:
    def __init__(self, lines):
        self.words = [token for line in lines for token in _TOKEN.findall(line)]
        self.index = 0

    def peek(self):
        return self.words[self.index] if self.index < len(self.words) else ""

    def pop(self):
        value = self.peek()
        if not value:
            raise ValueError("PSF ASCII 操作点记录意外结束。")
        self.index += 1
        return value

    def expect(self, token):
        if self.pop() != token:
            raise ValueError(f"PSF ASCII 操作点需要 {token}。")

    def properties(self):
        if self.peek() != "PROP":
            return {}
        self.pop()
        self.expect("(")
        output = {}
        depth = 1
        while depth:
            token = self.pop()
            if token == "(":
                depth += 1
            elif token == ")":
                depth -= 1
            elif depth == 1 and token.startswith('"') and self.peek().startswith('"'):
                output[_name(token)] = _name(self.pop())
        return output

    def numeric_type(self):
        kind = self.pop()
        if kind not in _NUMBER_TYPES:
            raise ValueError(f"PSF 操作点属性类型 {kind} 未获支持。")
        while self.peek() in _NUMBER_TYPES:
            self.pop()
        return self.properties().get("units", "")


def _declared_types(lines):
    stream = _Tokens(lines)
    declarations = {}
    while stream.peek():
        name = _name(stream.pop())
        if name in declarations:
            raise ValueError(f"PSF 操作点类型重名：{name}")
        if stream.peek() == "STRUCT":
            stream.pop()
            stream.expect("(")
            fields = {}
            while stream.peek() != ")":
                label = _name(stream.pop())
                if label in fields:
                    raise ValueError(f"PSF 操作点属性重名：{label}")
                fields[label] = stream.numeric_type()
            stream.expect(")")
            stream.properties()
            if not fields:
                raise ValueError("PSF 操作点属性结构为空。")
            declarations[name] = fields
        else:
            declarations[name] = {name: stream.numeric_type()}
    return declarations


def read_operating_points(path):
    """Return (analysis name, {instance: {parameter: Property}}) from numeric PSF ASCII."""
    sections = {}
    mode = None
    ended = False
    with open(path, "rb") as stream:
        for _, line in _lines(stream):
            if line in ("SWEEP", "TRACE"):
                raise ValueError("带扫描轴的 PSF 文件属于波形数据。")
            if line == "END":
                ended = True
                break
            if line in ("HEADER", "TYPE", "VALUE"):
                mode = line
                sections[mode] = []
            elif mode is None:
                raise ValueError("文件不是 PSF ASCII 操作点数据。")
            else:
                sections[mode].append(line)
    if not ended or set(sections) != {"HEADER", "TYPE", "VALUE"}:
        raise ValueError("PSF ASCII 操作点数据缺少完整的 HEADER、TYPE 或 VALUE。")
    header = [word for line in sections["HEADER"] for word in _TOKEN.findall(line)]
    title = "Spectre OP"
    for index, word in enumerate(header[:-1]):
        if word == '"analysis name"':
            title = "Spectre OP · " + _name(header[index + 1])
            break
    types = _declared_types(sections["TYPE"])
    tokens = _Tokens(sections["VALUE"])
    values = {}
    while tokens.peek():
        instance, name = _name(tokens.pop()), _name(tokens.pop())
        if instance in values or name not in types:
            raise ValueError(f"操作点实例或类型不明确：{instance}")
        grouped = tokens.peek() == "("
        if grouped:
            tokens.pop()
        values[instance] = {key: Property(float(tokens.pop()), unit) for key, unit in types[name].items()}
        if grouped:
            tokens.expect(")")
        tokens.properties()
    if not values:
        raise ValueError("操作点报告没有数据。")
    return title, values


def read_op_dataset(path):
    from waveview import Dataset, Signal

    title, op = read_operating_points(path)
    signals = [Signal(f"{instance}.{name}", [0], [item.value]) for instance, properties in op.items()
               for name, item in properties.items()]
    dataset = Dataset(signals, 0, 0, "sample")
    dataset.operating_points = op
    return [(title, dataset)]
