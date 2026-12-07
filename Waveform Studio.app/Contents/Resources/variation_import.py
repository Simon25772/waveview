"""Read PrimeSim HSPICE AVA local-variation annotations and saved operating points."""
from pathlib import Path
import re

from text_wave_import import engineering_number


_PERCENT = r"([+\-]?(?:\d+(?:\.\d*)?|\.\d+))%"
_HEADER = re.compile(r"^\s*<<(.+?)>>\s*#\s*Global_Variation\s+" + _PERCENT +
                     r"\s+Local_Variation\s+" + _PERCENT + r"\s+IRV_Variation\s+" + _PERCENT, re.I)
_CONTRIBUTOR = re.compile(r"^\s*(.+?)\s+" + _PERCENT + r"\s+[-+]?\d+\s*$")
_NODE = re.compile(r"^\s*\+?\s*([^\s=]+)\s*=\s*([^\s]+)\s*$")


def read_ava_annotation(path):
    from waveview import Dataset, Signal

    groups = []
    title = None
    contributors = {}
    with open(path, encoding="utf-8-sig", errors="replace") as stream:
        for line in stream:
            if match := _HEADER.match(line):
                title = match[1]
                contributors = dict(zip(("Global variation", "Local variation", "IRV variation"), map(float, match.groups()[1:])))
                groups.append((title, contributors))
            elif title and (match := _CONTRIBUTOR.match(line)):
                label = f"{match[1]} · local contribution"
                if label in contributors:
                    raise ValueError(f"AVA 注释含重复项：{label}")
                contributors[label] = float(match[2])
    if not groups:
        raise ValueError("文件中没有受支持的 HSPICE AVA 变差贡献记录。")
    return [(f"AVA · {title}", Dataset([Signal(name, [1.], [percent]) for name, percent in contributors.items()],
                                       1., 1., "sample")) for title, contributors in groups]


def read_saved_op(path):
    from operating_point import Property
    from waveview import Dataset, Signal

    volts = {}
    saved = False
    nodes = False
    with open(path, encoding="utf-8-sig", errors="replace") as stream:
        for line in stream:
            card = line.strip().casefold()
            if card.startswith("*** begin: saved operating point"):
                saved = True
            elif card.startswith("*** end: saved operating point"):
                break
            elif card.startswith((".nodeset", ".ic")):
                nodes = True
            elif card.startswith("."):
                nodes = False
            elif saved and nodes and (match := _NODE.match(line)):
                volts[match[1]] = Property(engineering_number(match[2]), "V")
    if not volts:
        raise ValueError("HSPICE 文件中没有保存的节点操作点电压。")
    data = Dataset([Signal(f"v({node})", [0.], [point.value]) for node, point in volts.items()], 0., 0., "sample")
    data.operating_points = {node: {"v": point} for node, point in volts.items()}
    return [(f"HSPICE OP · {Path(path).stem}", data)]
