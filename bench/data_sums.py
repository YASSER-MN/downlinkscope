#!/usr/bin/env python3
"""data_sums.py - the checksums of all the files of data/, in data/SHA256SUMS.

Usage: bench/data_sums.py          write the file again (make data-sums, and run.sh store)
       bench/data_sums.py --check  compare the files with it (make check-data)

A raw result never changes: if one is changed or gone, the first form writes nothing and stops with the
exit code 1. The tables can change, because a program makes them again from the raw results: runs.csv
gets longer with each night, and points.csv, limits.csv, causes.csv, secondary.csv, rhythm.csv, rule.csv and the predictions follow.
fuzz.csv gets longer with each long test, and refused.csv, clock.csv and speed.csv with each campaign.

The files are those that git has, and the new ones that it does not ignore. In an archive without git: all the files.
'sha256sum --check data/SHA256SUMS' does a part of the check without this program: it does not see a new file.
"""

import argparse
import hashlib
import pathlib
import re
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
SUMS = "data/SHA256SUMS"
TABLE = re.compile(r"data/((fuzz|refused|clock|speed|rule)\.csv|(p-\d+/)?prediction-[^/]*\.csv|[^/]+/(runs|points|limits|causes|secondary|rhythm)\.csv|([^/]+/)?README\.md)")
LINE = re.compile(r"([0-9a-f]{64})  (data/.+)")


def names() -> list[str]:
    if not (ROOT / ".git").exists():
        return [path.relative_to(ROOT).as_posix() for path in (ROOT / "data").rglob("*")]
    command = ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard", "--", "data"]
    return subprocess.run(command, check=True, capture_output=True, text=True, cwd=ROOT).stdout.split("\0")


def current() -> dict[str, str]:
    """{name: checksum} of the files that exist now."""
    # A file that git knows, and that is not on the disk, is a file that is gone.
    paths = {name: ROOT / name for name in names() if name and name != SUMS}
    return {name: hashlib.sha256(path.read_bytes()).hexdigest() for name, path in sorted(paths.items()) if path.is_file()}


def stored() -> dict[str, str]:
    found = {}
    for number, line in enumerate((ROOT / SUMS).read_text(encoding="utf-8").splitlines(), 1):
        match = LINE.fullmatch(line)
        if match is None:
            raise ValueError(f"{SUMS}: wrong line {number}")
        found[match[2]] = match[1]
    return found


def differences(old: dict[str, str], new: dict[str, str]) -> list[tuple[str, str]]:
    """(kind, name). kind: new, changed or gone."""
    found = [("gone", name) for name in old.keys() - new.keys()] + [("new", name) for name in new.keys() - old.keys()]
    found += [("changed", name) for name in old.keys() & new.keys() if old[name] != new[name]]
    return sorted(found, key=lambda pair: pair[1])


def main() -> int:
    parser = argparse.ArgumentParser(description="The checksums of data/")
    parser.add_argument("--check", action="store_true", help="only compare")
    args = parser.parse_args()
    try:
        if args.check and not (ROOT / SUMS).exists():
            raise ValueError(f"no {SUMS}: run 'make data-sums'")
        old = stored() if (ROOT / SUMS).exists() else {}
        new = current()
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        print(f"data_sums.py: error: {exc}", file=sys.stderr)
        return 1
    found = differences(old, new)
    for kind, name in found if old else []:
        print(f"{kind}: {name}")
    if args.check:
        if found:
            print("data_sums.py: error: data/ is not equal to its checksums. After a new result: 'make data-sums'", file=sys.stderr)
            return 1
        print(f"data: {len(new)} files, equal to their checksums")
        return 0
    if any(kind != "new" and not TABLE.fullmatch(name) for kind, name in found):
        print("data_sums.py: error: a raw result is changed or gone, and this must not happen. Nothing is written", file=sys.stderr)
        return 1
    (ROOT / SUMS).write_text("".join(f"{value}  {name}\n" for name, value in new.items()), encoding="utf-8")
    print(f"{SUMS}: {len(new)} files")
    return 0


if __name__ == "__main__":
    sys.exit(main())
