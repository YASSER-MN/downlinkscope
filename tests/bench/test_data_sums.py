#!/usr/bin/env python3
"""test_data_sums.py - tests of bench/data_sums.py and of data/README.md, in a small repository. Started by test_bench.py."""

import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "bench"))
sys.dont_write_bytecode = True

import campaign  # noqa: E402


class DataSums(unittest.TestCase):
    def setUp(self):
        self.root = pathlib.Path(self.enterContext(tempfile.TemporaryDirectory()))
        (self.root / "bench").mkdir()
        shutil.copy(ROOT / "bench/data_sums.py", self.root / "bench")
        shutil.copy(ROOT / "bench/run.sh", self.root / "bench")
        for name, text in (("data/e1/runs/a.tool.csv", "a"), ("data/e1/runs.csv", "r"), ("data/e1/points.csv", "p"),
                           ("data/prediction-e1.csv", "q"), ("data/validation/b.pcap", "b"), (".gitignore", "*.pcap\n!/data/validation/*.pcap\n")):  # fmt: skip
            self.write(name, text)
        self.run_command("git", "init", "--quiet")
        self.sums = self.root / "data/SHA256SUMS"
        self.program()

    def write(self, name, text):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="ascii")

    def run_command(self, *command, code=0):
        env = {"PATH": os.environ["PATH"], "GIT_CONFIG_GLOBAL": "/dev/null"}
        result = subprocess.run(command, check=False, capture_output=True, text=True, cwd=self.root, env=env)
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        return result.stdout + result.stderr

    def program(self, *arguments, code=0):
        return self.run_command(sys.executable, "-B", "bench/data_sums.py", *arguments, code=code)

    def test_file(self):
        """Sorted, in the form of sha256sum, so that a reader needs only this standard program."""
        lines = self.sums.read_text(encoding="ascii").splitlines()
        self.assertEqual([line.split("  ")[1] for line in lines],
                         ["data/e1/points.csv", "data/e1/runs.csv", "data/e1/runs/a.tool.csv", "data/prediction-e1.csv", "data/validation/b.pcap"])  # fmt: skip
        # SHA-256 of the letter "a": a value that is known everywhere.
        self.assertIn("ca978112ca1bbdcafac231b39a23dc4da786eff8147c4e72b9807785afee48bb  data/e1/runs/a.tool.csv", lines)
        self.run_command("sha256sum", "--check", "--strict", "data/SHA256SUMS")
        self.assertIn("5 files", self.program("--check"))

    def test_check_finds_each_change(self):
        for name, text, word in (("data/e1/runs/a.tool.csv", "x", "changed"), ("data/e1/points.csv", "x", "changed"), ("data/e2/new.csv", "x", "new")):
            before = (self.root / name).read_text(encoding="ascii") if (self.root / name).exists() else None
            self.write(name, text)
            self.assertIn(f"{word}: {name}", self.program("--check", code=1))
            self.write(name, before) if before else (self.root / name).unlink()
        (self.root / "data/validation/b.pcap").unlink()
        self.assertIn("gone: data/validation/b.pcap", self.program("--check", code=1))

    def test_ignored_file(self):
        """It is not in the repository, so another reader does not have it."""
        self.write("data/e1/big.pcap", "x")
        self.program("--check")

    def test_archive(self):
        """The files of an archive, without git: the same check."""
        shutil.rmtree(self.root / ".git")
        self.assertIn("5 files", self.program("--check"))
        self.write("data/e2/new.csv", "x")
        self.assertIn("new: data/e2/new.csv", self.program("--check", code=1))

    def test_new_results(self):
        """After a night: new runs, a longer runs.csv and new tables."""
        for name in ("data/e1/runs/b.tool.csv", "data/e1/runs.csv", "data/e1/points.csv", "data/prediction-e1.csv", "data/e4/runs/c.json"):
            self.write(name, "new")
        output = self.program()
        for text in ("new: data/e1/runs/b.tool.csv", "changed: data/e1/runs.csv", "changed: data/e1/points.csv", "new: data/e4/runs/c.json"):
            self.assertIn(text, output)
        self.program("--check")

    def test_longer_tables(self):
        """A long test adds its lines to fuzz.csv, and a campaign to the others."""
        for name in ("fuzz", "refused", "clock", "speed"):
            self.write(f"data/{name}.csv", "one\n")
            self.program()
            self.write(f"data/{name}.csv", "one\ntwo\n")
            self.assertIn(f"changed: data/{name}.csv", self.program())
            self.program("--check")

    def test_new_predictions(self):
        """Of the two sets. Another file of the folder of the second set is a raw result, as everywhere."""
        for name in ("data/p-315/prediction-e5.csv", "data/p-315/other.csv"):
            self.write(name, "one")
        self.program()
        for name in ("data/prediction-e1.csv", "data/p-315/prediction-e5.csv"):
            self.write(name, "two")
        self.assertIn("changed: data/p-315/prediction-e5.csv", self.program())
        self.program("--check")
        self.write("data/p-315/other.csv", "two")
        self.assertIn("changed: data/p-315/other.csv", self.program(code=1))

    def test_raw_result_that_changes(self):
        """The file of the checksums does not hide it: the program writes nothing."""
        before = self.sums.read_bytes()
        for name in ("data/e1/runs/a.tool.csv", "data/validation/b.pcap"):
            content = (self.root / name).read_bytes()
            self.write(name, "other")
            self.assertIn(f"changed: {name}", self.program(code=1))
            (self.root / name).unlink()
            self.assertIn(f"gone: {name}", self.program(code=1))
            (self.root / name).write_bytes(content)
        self.assertEqual(self.sums.read_bytes(), before)

    def test_store(self):
        """run.sh store writes the checksums of the new runs."""
        for name in ("runs.csv", "d0-a/a.json", "d0-a/a.tool.csv", "d0-a/a.gateway.csv"):
            self.write(f"results/e99/{name}", name)
        self.run_command("bash", "bench/run.sh", "store", "results/e99")
        self.assertIn("  data/e99/runs/a.gateway.csv", self.sums.read_text(encoding="ascii"))
        self.program("--check")

    def test_errors(self):
        self.program("--other", code=2)
        self.sums.write_text("not a checksum\n", encoding="ascii")
        self.assertIn("wrong line", self.program("--check", code=1))
        self.sums.unlink()
        self.assertIn("make data-sums", self.program("--check", code=1))


class DataReadme(unittest.TestCase):
    TEXT = (ROOT / "data/README.md").read_text(encoding="utf-8")

    def test_each_folder(self):
        for path in (ROOT / "data").iterdir():
            if path.is_dir():
                self.assertRegex(self.TEXT, rf"\| `{re.escape(path.name)}/`")

    def test_each_column(self):
        """The columns of runs.csv, in the same order. "a, b" in one cell is two columns, and "p_*_ms" five."""
        table = self.TEXT.split("## The columns of `runs.csv`")[1].split("\n## ")[0]
        found = []
        for line in table.splitlines():
            for name in re.findall(r"`([^`]+)`", line.split("|")[1]) if line.startswith("| `") else []:
                found += [name.replace("*", part) for part in ("min", "5", "50", "95", "max")] if "*" in name else [name]
        self.assertEqual(found, campaign.FIELDS)


if __name__ == "__main__":
    unittest.main()
