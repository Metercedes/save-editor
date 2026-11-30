import concurrent.futures
import gzip
import json
import random
import tempfile
import unittest
import zlib
from pathlib import Path

from save_editor import BOM, LIMIT, JsonEdit, apply_edit, export


class SaveEditorTests(unittest.TestCase):
    def test_seeded_round_trips(self):
        rng = random.Random(456)
        for case in range(250):
            key = rng.choice(["a/b", "a~b", "", "Łódź", '"key"'])
            escaped = key.replace("~", "~0").replace("/", "~1")
            gap = rng.choice([" ", "\t", "\n", "\r\n"])
            before = ('{"unknown":900719925474099312345, "unknown":1e-7,' + gap
                      + json.dumps(key) + ':[' + gap).encode()
            after = b', "unchanged"]}'
            prefix = BOM if case % 3 == 0 else b""
            data = prefix + before + b"10" + after
            expected = prefix + before + b"20" + after
            compressed = case % 2 == 0
            original = gzip.compress(data) if compressed else data
            result = apply_edit(original, JsonEdit("/" + escaped + "/0", "20"))
            self.assertEqual(gzip.decompress(result) if compressed else result, expected)

    def test_rejects_damaged_or_ambiguous_inputs(self):
        for raw in (b'{"x":1,"x":2}', b'{"x":1,}', b'{"x":01}', b'{"x":1}!', b'{"x":"\xff"}',
                    b'[' * 100 + b'0' + b']' * 100, gzip.compress(b'{"x":1}')[:-2],
                    gzip.compress(b"x" * (LIMIT + 1)), gzip.compress(b'{"x":1}') * 2):
            with self.subTest(length=len(raw)), self.assertRaises((ValueError, zlib.error)):
                apply_edit(raw, JsonEdit("/x", "2"))

    def test_refuses_missing_paths_and_type_changes(self):
        for pointer, value in (("/z", "1"), ("/x", "false"), ("/x", "1 1"), ("/~2", "0")):
            with self.subTest(pointer=pointer), self.assertRaises(ValueError):
                apply_edit(b'{"x":1}', JsonEdit(pointer, value))

    def test_concurrent_exports_preserve_input_and_existing_output(self):
        with tempfile.TemporaryDirectory() as folder:
            src, dst = Path(folder) / "input", Path(folder) / "output"
            original = b'{ "value": 0 }'
            src.write_bytes(original)
            def write(value):
                try:
                    export(src, dst, JsonEdit("/value", str(value)))
                    return value
                except FileExistsError:
                    return None
            with concurrent.futures.ThreadPoolExecutor(2) as pool:
                written = [v for v in pool.map(write, [1, 2]) if v is not None]
            self.assertEqual(len(written), 1)
            self.assertEqual(json.loads(dst.read_bytes())["value"], written[0])
            self.assertEqual(src.read_bytes(), original)
            with self.assertRaises(FileExistsError):
                export(src, src, JsonEdit("/value", "3"))
            self.assertEqual(src.read_bytes(), original)
