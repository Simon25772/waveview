"""Compact waveform sample sequences, backed by private immutable snapshots."""
from array import array
from collections.abc import Sequence
import mmap
import os
import shutil
import struct
import sys
import tempfile


LARGE_FILE = 8 * 1024 * 1024


def snapshot(source):
    """Map our own copy so truncate/replace/write on the original cannot alter data."""
    before = os.fstat(source.fileno())
    with tempfile.TemporaryFile() as private:
        shutil.copyfileobj(source, private, length=1024 * 1024)
        after = os.fstat(source.fileno())
        if ((before.st_size, before.st_mtime_ns, before.st_ctime_ns) !=
            (after.st_size, after.st_mtime_ns, after.st_ctime_ns) or private.tell() != before.st_size):
            raise ValueError("读取期间波形文件发生更改，请重新打开。")
        private.flush()
        return mmap.mmap(private.fileno(), 0, access=mmap.ACCESS_READ)


class FloatColumn(Sequence):
    """Immutable float view over little-endian binary records, including reversed views."""
    def __init__(self, backing, offset, stride, count, code):
        self.backing = backing
        self.offset = offset
        self.stride = stride
        self.count = count
        self.code = code
        self.record = struct.Struct("<" + code)

    def __len__(self):
        return self.count

    def __getitem__(self, key):
        if isinstance(key, slice):
            return list(self.window(*key.indices(self.count)))
        if key < 0:
            key += self.count
        if not 0 <= key < self.count:
            raise IndexError(key)
        return self.record.unpack_from(self.backing, self.offset + key*self.stride)[0]

    def window(self, start, stop, step=1):
        return FloatColumn(self.backing, self.offset + start*self.stride, self.stride*step,
                           len(range(start, stop, step)), self.code)

    def __iter__(self):
        if not self.count:
            return iter(())
        first = self.offset
        last = first + (self.count-1)*self.stride
        size = self.record.size
        if sys.byteorder == "little" and self.stride % size == 0:
            view = memoryview(self.backing)[min(first,last):max(first,last)+size].cast(self.code)
            return iter(view[::self.stride//size])
        unpack = self.record.unpack_from
        return (unpack(self.backing, pos)[0] for pos in range(first, last+self.stride, self.stride))

    def __eq__(self, other):
        if self is other:
            return True
        if not isinstance(other, Sequence):
            return NotImplemented
        return len(self) == len(other) and all(a == b for a, b in zip(self, other))


class LogicBytes(Sequence):
    """One byte per 0/1/x/z event with the same string lookup as a normal trace."""
    def __init__(self, data=None):
        self.data = bytearray() if data is None else data

    def __len__(self):
        return len(self.data)

    def __getitem__(self, key):
        if isinstance(key, slice):
            return list(map(chr, self.data[key]))
        return chr(self.data[key])

    def __iter__(self):
        return map(chr, self.data)

    def append(self, value):
        self.data.append(ord(value))

    def __eq__(self, other):
        if not isinstance(other, Sequence):
            return NotImplemented
        return len(self) == len(other) and all(a == b for a,b in zip(self, other))


def double_chunks(values, block_size=65536):
    """Emit portable float64 chunks without allocating a second whole column."""
    from itertools import islice
    iterator = iter(values)
    while True:
        chunk = array("d", islice(iterator, block_size))
        if not chunk:
            break
        if sys.byteorder != "little":
            chunk.byteswap()
        yield chunk.tobytes()


class BusLabels(Sequence):
    """ASCII bus values with offsets, preserving widths and X/Z characters."""
    def __init__(self, data=None, offsets=None):
        self.data = bytearray() if data is None else data
        self.offsets = array("Q", [0]) if offsets is None else offsets

    def __len__(self):
        return len(self.offsets)-1

    def __getitem__(self, index):
        if isinstance(index, slice):
            return [self[i] for i in range(*index.indices(len(self)))]
        if index < 0:
            index += len(self)
        if not 0 <= index < len(self):
            raise IndexError(index)
        return bytes(self.data[self.offsets[index]:self.offsets[index+1]-1]).decode("ascii")

    def append(self, value):
        self.data.extend(value.encode("ascii"))
        self.data.append(10)
        self.offsets.append(len(self.data))

    def __eq__(self, other):
        if not isinstance(other, Sequence):
            return NotImplemented
        return len(self) == len(other) and all(a == b for a,b in zip(self, other))
