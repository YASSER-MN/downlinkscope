#!/usr/bin/env python3
"""test_coverage.py - tests of tests/coverage.py, with small texts in the format of gcov.

Only the standard library is necessary. test_bench.py starts these tests too.
Usage: test_coverage.py (from the root of the repository)
"""

import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
sys.dont_write_bytecode = True

import coverage  # noqa: E402


def document(*files):
    return {"files": [{"file": name, "lines": lines} for name, lines in files]}


def line(number, count, *branches):
    return {"line_number": number, "count": count, "branches": [{"count": taken} for taken in branches]}


class Coverage(unittest.TestCase):
    def test_table(self):
        measured = coverage.merge([document(("src/a.c", [line(3, 5, 5, 0), line(4, 0), line(9, 1)]))])
        self.assertEqual(coverage.table(measured), [("src/a.c", 2, 3, 1, 2), ("total", 2, 3, 1, 2)])
        self.assertEqual(coverage.not_reached(measured), [("src/a.c", 4)])

    def test_header_of_two_files(self):
        """A line of a header counts one time. It is reached if one of the objects reaches it."""
        first = document(("include/dls/x.h", [line(7, 0, 0, 0)]), ("src/a.c", [line(1, 1)]))
        second = document(("include/dls/x.h", [line(7, 2, 2, 0)]))
        measured = coverage.merge([first, second])
        self.assertEqual(coverage.table(measured)[0], ("include/dls/x.h", 1, 1, 1, 2))
        self.assertEqual(coverage.not_reached(measured), [])

    def test_only_the_code_of_the_project(self):
        measured = coverage.merge([document(("/usr/include/stdio.h", [line(1, 0)]), ("third_party/cjson/cJSON.c", [line(1, 0)]))])
        self.assertEqual(coverage.table(measured), [("total", 0, 0, 0, 0)])

    def test_text(self):
        """A file without a branch has no rate of the branches."""
        self.assertEqual(coverage.text(("src/a.c", 2, 3, 0, 0)).split(), ["src/a.c", "2", "3", "66.7", "0", "0", "-"])


if __name__ == "__main__":
    unittest.main()
