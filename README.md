# Offline save editor

Edit one field in an existing JSON or binary property list and write the result to a new file. The editor accepts plain bytes, a single gzip member or a single zlib stream. It identifies the format from the input bytes and preserves the original file.

| Payload | Editable fields | What survives the edit |
|---|---|---|
| UTF-8 JSON, with or without a byte order mark | An existing scalar of the same JSON type | Every byte outside the selected value, including whitespace and number spellings |
| Apple binary property list (`bplist00`) | An unshared integer that fits its existing width | Every byte outside that integer, including the object references and offset table |

Use Python 3.11 or later on a filesystem that supports hard links. The editor uses the standard library.

```sh
python3 save_editor.py original.json edited.json /player/level 4
```

For an input of `{ "player": { "level": 3 }, "build": 1.00 }`, the output is `{ "player": { "level": 4 }, "build": 1.00 }`. Use JSON quoting for string replacements, for example `'"winter"'`. Paths use JSON Pointer. A path through a duplicate JSON key is ambiguous and is rejected.

To try a binary edit with a synthetic file in an empty directory:

```sh
python3 -c 'import plistlib; open("sample.plist", "xb").write(plistlib.dumps({"player": {"level": 3}}, fmt=plistlib.FMT_BINARY))'
python3 save_editor.py sample.plist edited.plist /player/level 4
python3 -c 'import plistlib; print(plistlib.load(open("edited.plist", "rb")))'
```

The binary reader bounds each object's byte range, validates references and rejects cycles, unreachable records and duplicate dictionary keys. A scalar or container referenced by another path cannot be edited through either path. The reader supports dictionaries, arrays and common scalar records. Unsupported markers and versions cause an error. The same-width rule keeps the layout intact. The layout is documented in [Apple’s binary plist implementation](https://github.com/apple-oss-distributions/CF/blob/main/CFBinaryPList.c).

Input, expanded data and output are each limited to 2 MiB. The parser accepts up to 96 levels, 100,000 values and, for plists, 100,000 references. Compressed inputs must pass the gzip CRC or zlib Adler-32 check. Recompression can change the wrapper bytes. The editor reopens the encoded payload in memory and verifies the change, checks the bytes written to a temporary file, then claims the chosen output name atomically. An existing destination causes the export to fail.

Run `python3 -m unittest -v` for generated JSON and binary round trips, 4,000 deterministic mutations of a synthetic plist, format limits and concurrent exports. Binary results are cross-checked with Python's standard-library plist reader. Tests use synthetic inputs. Game compatibility, encrypted files and signed saves are outside the tested scope. No additional redistribution licence is granted.
