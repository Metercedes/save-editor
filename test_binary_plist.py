import gzip
import plistlib
import random
import struct
import unittest
import zlib

from save_editor import JsonEdit, apply_edit


def binary(value):
    return plistlib.dumps(value, fmt=plistlib.FMT_BINARY, sort_keys=False)


class BinarySaveTests(unittest.TestCase):
    def test_one_field_changes_in_nested_plists(self):
        for wrap, read in ((bytes, bytes), (gzip.compress, gzip.decompress), (zlib.compress, zlib.decompress)):
            template = {"other": b"\x00\xff", "a/b": [5001, {"~rank": 300}], "title": "Łódź"}
            before = binary(template)
            result = read(apply_edit(wrap(before), JsonEdit("/a~1b/1/~0rank", "301")))
            template["a/b"][1]["~rank"] = 301
            self.assertEqual(plistlib.loads(result), template)
            self.assertEqual(len(result), len(before))
            self.assertEqual(sum(a != b for a, b in zip(before, result)), 1)

    def test_unsigned_and_signed_widths(self):
        for old, new in ((255, 0), (65535, 50000), (-1, -24), (2**63, 18)):
            result = apply_edit(binary(old), JsonEdit("", str(new)))
            self.assertEqual(plistlib.loads(result), new)
        for old, new in ((255, "256"), (4, "-1"), (1, "1.0"), (True, "0"), ("x", "2")):
            with self.assertRaises(ValueError):
                apply_edit(binary(old), JsonEdit("", new))

    def test_shared_values_cannot_modify_another_path(self):
        shared = {"rank": 15}
        for value, path in (({"a": 22, "b": 22}, "/a"), ([shared, shared], "/1/rank")):
            with self.assertRaisesRegex(ValueError, "shared"):
                apply_edit(binary(value), JsonEdit(path, "23"))

    def test_damaged_tables_and_references(self):
        base = binary([20, 21])
        ow, rw, count, root, table = struct.unpack(">6xBBQQQ", base[-32:])
        root_pos = int.from_bytes(base[table + root * ow:table + (root + 1) * ow], "big")
        for byte_index, byte_value in ((root_pos + 1, root), (root_pos + 1, count + 1),
                                       (table, 0), (len(base) - 26, 0), (root_pos, 0xdf)):
            damaged = bytearray(base)
            damaged[byte_index] = byte_value
            with self.subTest(index=byte_index), self.assertRaises(ValueError):
                apply_edit(bytes(damaged), JsonEdit("/0", "5"))

    def test_generated_fields_against_standard_library(self):
        rng = random.Random(1901)
        for i in range(300):
            old, new = rng.sample(range(300, 65536), 2)
            unknown = rng.randbytes(rng.randrange(20, 75))
            key = "π" + str(i) * 16
            original = binary({key: [old, unknown], "memo": "unchanged"})
            result = apply_edit(original, JsonEdit("/" + key + "/0", str(new)))
            self.assertEqual(plistlib.loads(result), {key: [new, unknown], "memo": "unchanged"})
            self.assertEqual(len(result), len(original))
            self.assertLessEqual(sum(a != b for a, b in zip(original, result)), 2)

    def test_seeded_mutations_preserve_neighbouring_bytes(self):
        rng = random.Random(40467)
        # Use a fixed key order so each interpreter mutates the same input.
        fixture = plistlib.dumps({"rank": 300, "label": "field", "data": b"synthetic"},
                                 fmt=plistlib.FMT_BINARY, sort_keys=True)
        accepted = 0
        for _ in range(4000):
            candidate = bytearray(fixture)
            candidate[rng.randrange(8, len(candidate))] ^= 1 << rng.randrange(8)
            try:
                result = apply_edit(bytes(candidate), JsonEdit("/rank", "301"))
            except ValueError:
                continue
            accepted += 1
            self.assertEqual(len(result), len(candidate))
            self.assertLessEqual(sum(a != b for a, b in zip(result, candidate)), 2)
            self.assertEqual(plistlib.loads(result)["rank"], 301)
        self.assertGreater(accepted, 0)
        self.assertLess(accepted, 4000)

    def test_zlib_json_and_transport_integrity(self):
        raw = b'{ "x" : 1, "other": 2.0000 }'
        stream = zlib.compress(raw)
        self.assertEqual(zlib.decompress(apply_edit(stream, JsonEdit("/x", "8"))),
                         raw.replace(b": 1", b": 8"))
        for damaged in (stream[:-1], stream + b"more", stream * 2, stream[:-1] + bytes([stream[-1] ^ 1]),
                        zlib.compress(b" " * (2 * 1024 * 1024 + 1))):
            with self.assertRaises((ValueError, zlib.error)):
                apply_edit(damaged, JsonEdit("/x", "2"))
        self.assertEqual(apply_edit(b"80", JsonEdit("", "81")), b"81")
