"""Locate integer fields in bplist00 object tables without rebuilding the container."""

import re
from collections import Counter
from dataclasses import dataclass
from struct import unpack

MAX_OBJECTS = 100_000
MAX_REFS = 100_000
MAX_DEPTH = 96
INTEGER = re.compile(r"-?(?:0|[1-9][0-9]{0,38})")


@dataclass(frozen=True)
class Record:
    kind: str
    start: int
    end: int
    value: object = None
    refs: tuple = ()


def parse_record(data, start, stop, ref_width, ref_budget):
    marker = data[start]
    family, count = divmod(marker, 16)
    pos = start + 1

    def take(size):
        nonlocal pos
        if size > stop - pos:
            raise ValueError("plist object exceeds its byte range")
        result = data[pos:pos + size]
        pos += size
        return result

    if family in (4, 5, 6, 10, 13) and count == 15:
        length_marker = take(1)[0]
        if length_marker not in range(0x10, 0x14):
            raise ValueError("invalid plist length")
        count = int.from_bytes(take(1 << (length_marker & 15)), "big")
    if family == 1 and count <= 4:
        width = 1 << count
        value = int.from_bytes(take(width), "big", signed=width >= 8)
        return Record("integer", start + 1, pos, value)
    if family in (5, 6):
        encoding = "ascii" if family == 5 else "utf-16-be"
        value = take(count if family == 5 else count * 2).decode(encoding)
        return Record("string", start, pos, value)
    if family in (10, 13):
        slots = count * (2 if family == 13 else 1)
        if slots > ref_budget:
            raise ValueError("too many plist references")
        raw = take(slots * ref_width)
        refs = tuple(int.from_bytes(raw[i:i + ref_width], "big")
                     for i in range(0, len(raw), ref_width))
        return Record("dict" if family == 13 else "array", start, pos, refs=refs)
    if family == 4:
        take(count)
    elif marker in (0x22, 0x23, 0x33):
        take(4 if marker == 0x22 else 8)
    elif family == 8 and count < 8:
        take(count + 1)
    elif marker not in (0x00, 0x08, 0x09):
        raise ValueError("unsupported plist object marker")
    return Record("scalar", start, pos)


class BinaryPlist:
    def __init__(self, data):
        if len(data) < 41 or not data.startswith(b"bplist00"):
            raise ValueError("expected a binary property list, version 00")
        offset_width, ref_width, count, self.root, table = unpack(">6xBBQQQ", data[-32:])
        if offset_width not in (1, 2, 4, 8) or ref_width not in (1, 2, 4, 8):
            raise ValueError("invalid plist table width")
        if not 1 <= count <= MAX_OBJECTS or self.root >= count:
            raise ValueError("invalid plist root or object count")
        if table < 9 or table + count * offset_width != len(data) - 32:
            raise ValueError("invalid plist offset table")
        offsets = [int.from_bytes(data[i:i + offset_width], "big")
                   for i in range(table, len(data) - 32, offset_width)]
        ordered = sorted(offsets)
        if ordered[0] < 8 or ordered[-1] >= table or len(set(ordered)) != count:
            raise ValueError("invalid or duplicate plist object offsets")
        stops = dict(zip(ordered, ordered[1:] + [table]))
        self.objects = []
        self.incoming = Counter()
        remaining = MAX_REFS
        for pos in offsets:
            obj = parse_record(data, pos, stops[pos], ref_width, remaining)
            if any(ref >= count for ref in obj.refs):
                raise ValueError("invalid plist reference")
            remaining -= len(obj.refs)
            self.incoming.update(obj.refs)
            self.objects.append(obj)
        self.members = {}
        for i, obj in enumerate(self.objects):
            if obj.kind == "dict":
                half = len(obj.refs) // 2
                fields = {}
                for key, ref in zip(obj.refs[:half], obj.refs[half:]):
                    field = self.objects[key]
                    if field.kind != "string" or field.value in fields:
                        raise ValueError("invalid or duplicate plist dictionary key")
                    fields[field.value] = ref
                self.members[i] = fields
        self.validate_graph()

    def validate_graph(self):
        heights = {}
        visiting = set()

        def height(ref, depth):
            if depth > MAX_DEPTH or ref in visiting:
                raise ValueError("cyclic or deeply nested plist")
            if ref not in heights:
                visiting.add(ref)
                heights[ref] = 1 + max((height(r, depth + 1) for r in self.objects[ref].refs), default=0)
                visiting.remove(ref)
            if depth + heights[ref] - 1 > MAX_DEPTH:
                raise ValueError("deeply nested plist")
            return heights[ref]

        height(self.root, 0)
        if len(heights) != len(self.objects):
            raise ValueError("unreachable plist object")

    def integer(self, path):
        ref = self.root
        for key in path:
            obj = self.objects[ref]
            if obj.kind == "dict" and key in self.members[ref]:
                ref = self.members[ref][key]
            elif obj.kind == "array" and re.fullmatch(r"0|[1-9][0-9]{0,5}", key) and int(key) < len(obj.refs):
                ref = obj.refs[int(key)]
            else:
                raise ValueError("plist field does not exist")
            if self.incoming[ref] != 1:
                raise ValueError("selected path uses a shared plist object")
        obj = self.objects[ref]
        if obj.kind != "integer":
            raise ValueError("only plist integers can be edited")
        return obj


def edit_integer(data, path, replacement):
    token = replacement.strip(" \t\r\n")
    if not INTEGER.fullmatch(token):
        raise ValueError("expected an integer representable in the plist field")
    obj = BinaryPlist(data).integer(path)
    width = obj.end - obj.start
    try:
        encoded = int(token).to_bytes(width, "big", signed=width >= 8)
    except OverflowError as exc:
        raise ValueError("replacement exceeds the original plist integer width") from exc
    result = data[:obj.start] + encoded + data[obj.end:]
    verified = BinaryPlist(result).integer(path)
    if (verified.start, verified.end, verified.value) != (obj.start, obj.end, int(token)):
        raise ValueError("plist export verification failed")
    return result
