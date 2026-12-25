#!/usr/bin/env python3
"""coverage.py - which lines and branches of the C code the tests reach.

Usage: coverage.py FOLDER (from the root of the repository; "make coverage" calls it)

FOLDER contains the objects of a build with --coverage, after the tests. gcov gives the counts
of each object. The table shows only the code of the project (src/ and include/dls/). Then each
line that no test reaches, with its text. A line of a header is in several objects: it counts one
time. A branch is one of the two results of a condition, so "a && b" has four.
There is no limit: a low number is not an error, but a question for the reader.
"""

import json
import pathlib
import subprocess
import sys

PROJECT = ("src/", "include/dls/")


def documents(folder):
    """The JSON text of gcov for each object, also for one that no test starts."""
    for notes in sorted(pathlib.Path(folder).glob("*.gcno")):
        command = ["gcov", "--json-format", "--stdout", "--branch-probabilities", str(notes)]
        yield json.loads(subprocess.run(command, check=True, capture_output=True, text=True).stdout)


def merge(texts):
    """{file: {line: [count, [count of each branch]]}}, with the sum of all the objects."""
    measured = {}
    for text in texts:
        for part in text["files"]:
            if not part["file"].startswith(PROJECT):
                continue
            lines = measured.setdefault(part["file"], {})
            for line in part["lines"]:
                taken = [branch["count"] for branch in line["branches"]]
                old_count, old_taken = lines.get(line["line_number"], (0, [0] * len(taken)))
                lines[line["line_number"]] = [
                    old_count + line["count"],
                    [a + b for a, b in zip(old_taken, taken, strict=True)],
                ]
    return measured


def table(measured):
    """(file, lines reached, lines, branches reached, branches) for each file, then the total."""
    rows = []
    for name, lines in sorted(measured.items()):
        branches = [count for _, taken in lines.values() for count in taken]
        reached = sum(count > 0 for count, _ in lines.values())
        rows.append((name, reached, len(lines), sum(count > 0 for count in branches), len(branches)))
    return [*rows, ("total", *(sum(row[column] for row in rows) for column in range(1, 5)))]


def not_reached(measured):
    return [(name, number) for name, lines in sorted(measured.items()) for number, (count, _) in sorted(lines.items()) if count == 0]


def rate(part, whole):
    return f"{100 * part / whole:.1f}" if whole else "-"


def text(row):
    name, reached, lines, taken, branches = row
    return f"{name:<24}{reached:>7}{lines:>7}{rate(reached, lines):>8}{taken:>10}{branches:>7}{rate(taken, branches):>8}"


def main():
    measured = merge(documents(sys.argv[1]))
    if not measured:
        sys.exit("coverage.py: no measured file in " + sys.argv[1])
    print(f"{'file':<24}{'lines':>7}{'of':>7}{'%':>8}{'branches':>10}{'of':>7}{'%':>8}")
    for row in table(measured):
        print(text(row))
    missing = not_reached(measured)
    print(f"\nLines that no test reaches: {len(missing)}")
    for name, number in missing:
        source = pathlib.Path(name).read_text(encoding="utf-8").splitlines()[number - 1]
        print(f"{name}:{number}: {source.strip()}")


if __name__ == "__main__":
    main()
