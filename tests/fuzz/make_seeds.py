#!/usr/bin/env python3
"""make_seeds.py - write the start inputs of the fuzzers as binary files.

Usage: make_seeds.py [--sequences] SEEDS_FILE OUTPUT_FOLDER
Each line of SEEDS_FILE has a name, the first bytes in hexadecimal ("-" for
none), and an optional text that follows these bytes. "#" starts a comment.
With --sequences, the index of a time step is between the name and the first
bytes. The lines with one name make one input: see tests/fuzz/fuzz_sequence.c.
"""

import pathlib
import sys


def datagram(head: str, text: str) -> bytes:
    return (b"" if head == "-" else bytes.fromhex(head)) + text.strip().encode("ascii")


def main() -> int:
    arguments = sys.argv[1:]
    sequences = arguments[0] == "--sequences"
    source, folder = (pathlib.Path(name) for name in arguments[-2:])
    folder.mkdir(parents=True, exist_ok=True)
    inputs: dict[str, bytes] = {}
    for line in source.read_text(encoding="ascii").splitlines():
        if not line or line.startswith("#"):
            continue
        if sequences:
            name, step, head, text = (line + "  ").split(" ", 3)
            data = datagram(head, text)
            start = (int(step) << 12 | len(data)).to_bytes(2, "big")
            inputs[name] = inputs.get(name, b"") + start + data
        else:
            name, head, text = (line + "  ").split(" ", 2)
            inputs[name] = datagram(head, text)
    for name, data in inputs.items():
        (folder / name).write_bytes(data)
    return 0


if __name__ == "__main__":
    sys.exit(main())
