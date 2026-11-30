"""Edit a scalar in a local UTF-8 JSON or gzip save without reserialising other fields."""

import argparse
import gzip
import json
import os
import re
import tempfile
import zlib
from dataclasses import dataclass
from pathlib import Path

LIMIT = 2 * 1024 * 1024
MAX_NODES = 100_000
NUMBER = re.compile(r"-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?")
WHITESPACE = re.compile(r"[ \t\r\n]*")
BOM = b"\xef\xbb\xbf"


def segments(pointer):
    if not pointer:
        return ()
    if not pointer.startswith("/") or re.search(r"~(?![01])", pointer):
        raise ValueError("invalid JSON Pointer")
    return tuple(part.replace("~1", "/").replace("~0", "~") for part in pointer[1:].split("/"))


@dataclass(frozen=True)
class JsonEdit:
    pointer: str
    value: str


class Document:
    def __init__(self, text, pointer):
        self.text = text
        self.path = segments(pointer)
        self.nodes = 0
        self.span = None
        self.decoder = json.JSONDecoder()
        end = self.value(self.skip(0), 0, True)
        if self.skip(end) != len(text):
            raise ValueError("trailing JSON data")

    def skip(self, pos):
        return WHITESPACE.match(self.text, pos).end()

    def value(self, pos, depth, selected):
        self.nodes += 1
        if depth > 96 or self.nodes > MAX_NODES:
            raise ValueError("JSON structure exceeds the parser limit")
        char = self.text[pos:pos + 1]
        if char in ("{", "["):
            kind = "object" if char == "{" else "array"
            end = self.container(pos, depth, selected, kind)
        elif char == '"':
            _, end = self.decoder.raw_decode(self.text, pos)
            kind = "string"
        elif match := NUMBER.match(self.text, pos):
            end, kind = match.end(), "number"
        else:
            literal = next((word for word in ("true", "false", "null")
                            if self.text.startswith(word, pos)), None)
            if literal is None:
                raise ValueError(f"expected a JSON value at character {pos}")
            end, kind = pos + len(literal), "null" if literal == "null" else "boolean"
        if selected and depth == len(self.path):
            self.span = pos, end, kind
        return end

    def container(self, start, depth, selected, kind):
        obj = kind == "object"
        close = "}" if obj else "]"
        pos = self.skip(start + 1)
        if self.text.startswith(close, pos):
            return pos + 1
        matched = False
        index = 0
        while True:
            if obj:
                if not self.text.startswith('"', pos):
                    raise ValueError(f"expected an object key at character {pos}")
                key, pos = self.decoder.raw_decode(self.text, pos)
                pos = self.skip(pos)
                if not self.text.startswith(":", pos):
                    raise ValueError("missing colon after object key")
                pos = self.skip(pos + 1)
            else:
                key = str(index)
            child = selected and depth < len(self.path) and key == self.path[depth]
            if child and matched:
                raise ValueError("duplicate key makes the selected path ambiguous")
            matched |= child
            pos = self.skip(self.value(pos, depth + 1, child))
            if self.text.startswith(close, pos):
                return pos + 1
            if not self.text.startswith(",", pos):
                raise ValueError(f"expected a comma or {close} at character {pos}")
            index += 1
            pos = self.skip(pos + 1)


def unpack(data):
    if len(data) > LIMIT:
        raise ValueError("input exceeds 2 MiB")
    compressed = data.startswith(b"\x1f\x8b")
    if compressed:
        stream = zlib.decompressobj(31)
        data = stream.decompress(data, LIMIT + 1)
        if len(data) > LIMIT or not stream.eof or stream.unused_data:
            raise ValueError("expected one complete gzip member within 2 MiB")
    prefix = BOM if data.startswith(BOM) else b""
    return data[len(prefix):].decode("utf-8"), compressed, prefix


def apply_edit(data, edit):
    text, compressed, prefix = unpack(data)
    document = Document(text, edit.pointer)
    if document.span is None:
        raise ValueError("field does not exist")
    start, end, kind = document.span
    if len(edit.value.encode("utf-8")) > LIMIT:
        raise ValueError("replacement exceeds 2 MiB")
    replacement = Document(edit.value, "").span
    left, right, new_kind = replacement
    if kind in ("array", "object") or kind != new_kind:
        raise ValueError("replacement must have the same scalar type")
    lexeme = edit.value[left:right]
    expected = text[:start] + lexeme + text[end:]
    payload = prefix + expected.encode("utf-8")
    if len(payload) > LIMIT:
        raise ValueError("edited payload exceeds 2 MiB")
    result = gzip.compress(payload, mtime=0) if compressed else payload
    decoded, framing, mark = unpack(result)
    checked = Document(decoded, edit.pointer).span
    if (decoded, framing, mark) != (expected, compressed, prefix) or checked != (start, start + len(lexeme), kind):
        raise ValueError("export verification failed")
    return result


def export(source, destination, edit):
    with source.open("rb") as handle:
        result = apply_edit(handle.read(LIMIT + 1), edit)
    with tempfile.NamedTemporaryFile(dir=destination.parent) as temp:
        temp.write(result)
        temp.flush()
        os.fsync(temp.fileno())
        temp.seek(0)
        if temp.read() != result:
            raise OSError("written file failed verification")
        # A hard link publishes the fully written file and fails if the name already exists.
        os.link(temp.name, destination)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)
    parser.add_argument("pointer", help="RFC 6901 path to an existing scalar")
    parser.add_argument("value", help="replacement in JSON syntax")
    args = parser.parse_args()
    try:
        export(args.source, args.destination, JsonEdit(args.pointer, args.value))
    except (OSError, ValueError, zlib.error) as exc:
        parser.exit(1, f"save-editor: {exc}\n")


if __name__ == "__main__":
    main()
