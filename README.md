# Offline save editor

Change one existing field in a UTF-8 JSON save or a single-member gzip save. The editor locates the field by JSON Pointer and replaces its value without reserialising its neighbours. Whitespace, duplicate keys elsewhere in the file and integers beyond JavaScript's safe range survive the edit.

Use Python 3.11 or later on a filesystem that supports hard links. The standard library supplies the parser primitives, gzip decoder and file operations. For an input containing `{ "player": { "level": 3 }, "build": 1.00 }`, run:

```sh
python3 save_editor.py original.json edited.json /player/level 4
```

The result is `{ "player": { "level": 4 }, "build": 1.00 }`. Strings use JSON quoting, for example `'"winter"'`. A path through a duplicate key is ambiguous and the editor rejects it.

The reader checks gzip framing and CRC and limits both input and expanded data to 2 MiB. A document can have up to 96 nested levels and 100,000 values. After editing, the writer decodes the export and checks the selected span and the surrounding text. It writes a temporary file beside the destination and publishes it under a new name. The input remains available for recovery.

Run `python3 -m unittest -v` for deterministic generated round trips, malformed inputs and concurrent exports. Support is defined by the file format. Game-specific schemas, encryption, signatures and compatibility with a particular game version are outside the tested scope. Recompression changes the gzip wrapper. This repository contains an independent implementation and grants no additional redistribution licence.
