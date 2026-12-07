"""Shared waveform loading entry point for the desktop viewer and Tcl scripts."""
import gzip
from pathlib import Path
import re
import shutil
from tempfile import TemporaryDirectory

from simulation_formats import FILE_TYPES as SIMULATOR_TYPES, handles, read_extra

FILE_TYPES = (
    *SIMULATOR_TYPES,
    ("HSPICE StatEye 概率矩阵（许可转换器）","*.stet*"),
    ("文本波形 / SPICE PWL", ("*.dat", "*.txt", "*.tbl", "*.table", "*.prn", "*.pwl", "*.sp", "*.cir")),
    ("Touchstone", ("*.ts", "*.s*p")),
    ("Gzip 压缩波形", "*.gz"),
    ("Spectre 操作点报告", "*.info"),
    ("Virtuoso ADE / OCEAN 参数扫描索引", ("runObjFile", "logFile")),
    ("HSPICE AVA 注释 / 节点操作点", ("*.annotate", "*.ic*")),
    ("HSPICE W 元件阻抗和 RLGC", ("*.wzo", "*.rlgc", "*.rlc")),
    ("Cadence WSF ASCII", "*.wsf"),
    ("HSIM/HSPICE 数字向量", ("*.vec", "*.vector")),
    ("IBIS I/V、V/T / Liberty 时序", ("*.ibs", "*.lib")),
    ("示波器二进制 Tektronix / Keysight / LeCroy", ("*.wfm", "*.bin", "*.trc")),
    ("仿真诊断报告", ("*.err", "*.errt", "*.errz", "*.err*")),
)


def load_plots(path, ssh_host=None, *, text_options=None, ace_backend=False):
    from formula_sweeps import bind_groups
    return bind_groups(_read_plots(path,ssh_host,text_options=text_options,ace_backend=ace_backend))


def _read_plots(path, ssh_host=None, *, text_options=None, ace_backend=False):
    from waveview import read_csv, read_vcd
    kind = Path(path).suffix.lower()
    if re.fullmatch(r"\.stet\d+",kind):
        from stateye import read_stet
        return read_stet(path,ssh_host)
    if ace_backend:
        from simulation_formats import read_via_waveview

        return read_via_waveview(path, ssh_host=ssh_host)
    if kind == ".gz":
        with TemporaryDirectory(prefix="waveform-gzip-") as directory:
            unpacked = Path(directory) / Path(path).stem
            try:
                with gzip.open(path, "rb") as source, unpacked.open("wb") as target:
                    shutil.copyfileobj(source, target, length=1024 * 1024)
            except (EOFError, gzip.BadGzipFile) as error:
                raise ValueError("波形 Gzip 文件损坏或不完整。") from error
            return load_plots(unpacked, ssh_host, text_options=text_options)
    if text_options is not None:
        from text_wave_import import read_text_wave

        return read_text_wave(path, **text_options)
    if Path(path).name.casefold() == "runobjfile":
        from ade_import import load_ade
        return load_ade(path)
    if Path(path).name.casefold() == "logfile":
        from ade_import import load_catalog
        return load_catalog(path)
    if handles(path):
        return read_extra(path, ssh_host=ssh_host)
    if kind == ".mat":
        from processing_tools import read_mat
        return read_mat(path)
    if kind == ".raw":
        from spice_import import read_raw
        return read_raw(path)
    if kind in (".wfm", ".bin"):
        from scope_import import read_keysight, read_tektronix
        return (read_tektronix if kind == ".wfm" else read_keysight)(path)
    if kind == ".trc":
        from scope_import import read_lecroy
        return read_lecroy(path)
    if kind in (".wzo", ".rlgc", ".rlc"):
        from line_models import read_rlgc, read_wzo
        return (read_wzo if kind == ".wzo" else read_rlgc)(path)
    if kind == ".wsf":
        from wsf_import import read_wsf
        return read_wsf(path)
    if kind in (".vec", ".vector"):
        from vector_import import read_vector
        return read_vector(path)
    if kind == ".ibs":
        from ibis_import import read_ibis
        return read_ibis(path)
    if kind == ".lib":
        from liberty_import import is_liberty, read_liberty

        if is_liberty(path):
            return read_liberty(path)
    if kind == ".info":
        from operating_point import read_op_dataset
        return read_op_dataset(path)
    if kind == ".annotate":
        from variation_import import read_ava_annotation
        return read_ava_annotation(path)
    if re.fullmatch(r"\.ic\d+", kind):
        from variation_import import read_saved_op
        return read_saved_op(path)
    if kind in (".psfascii", ".psfbin", ".psf", ".tran", ".ac", ".dc", ""):
        from psf_import import read_psf
        try:
            return read_psf(path)
        except ValueError as original:
            if kind in (".dc", ".psfascii"):
                from operating_point import read_op_dataset

                try:
                    return read_op_dataset(path)
                except ValueError:
                    pass
            raise original
    if re.fullmatch(r"\.(tr|ac|sw)\d+", kind):
        from hspice_import import read_hspice
        from wsf_import import is_wsf, read_wsf
        if is_wsf(path):
            return read_wsf(path)
        return read_hspice(path)
    if kind == ".ts" or re.fullmatch(r"\.s\d+p", kind):
        from touchstone_import import read_network
        return read_network(path)
    if kind in (".csv", ".vcd"):
        return [("", (read_csv if kind == ".csv" else read_vcd)(path))]
    from text_wave_import import looks_like_text_wave, read_text_wave

    if looks_like_text_wave(path):
        return read_text_wave(path)
    raise ValueError(f"无法识别文件类型 {kind}。")
