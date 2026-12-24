#!/usr/bin/env python3
"""make_seeds.py - write the start inputs of the fuzzer as binary files.

Usage: make_seeds.py SEEDS_FILE OUTPUT_FOLDER
Each line of SEEDS_FILE has a name, the first bytes in hexadecimal ("-" for
none), and an optional text that follows these bytes. "#" starts a comment.
"""

import pathlib
import sys


def main() -> int:
    source, folder = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2])
    folder.mkdir(parents=True, exist_ok=True)
    for line in source.read_text(encoding="ascii").splitlines():
        if not line or line.startswith("#"):
            continue
        name, head, text = (line + "  ").split(" ", 2)
        data = b"" if head == "-" else bytes.fromhex(head)
        (folder / name).write_bytes(data + text.strip().encode("ascii"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
