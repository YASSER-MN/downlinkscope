#!/usr/bin/env python3
"""test_server_load.py - tests of 'run.sh server-load' and of its program of the background, without the bench.

run.sh works in a copy of its folder. Its function validate_run is replaced: it writes which program of the background
works at this moment. test_bench.py starts these tests too.
Usage: test_server_load.py (from the root of the repository)
"""

import csv
import os
import pathlib
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
PROGRAM = ROOT / "bench/background.py"
ORDER = ["quiet", "processor", "disk", "disk", "processor", "quiet", "quiet", "processor", "disk"]
NAMES = [f"{number}-{kind}" for number, kind in enumerate(ORDER, 1)]

# In the place of the last line of run.sh. FAIL_AT: the run with this name stops the script.
FALSE_RUN = """
require_build() { :; }
validate_run() {
    echo "$2 $3 $4 $5 $6 $(ps -o args= -p "${BACKGROUND_PID:-0}" | sed 's/^[^ ]* //')" >>"${FAKE}/runs"
    [[ -z ${BACKGROUND_PID} ]] || echo "${BACKGROUND_PID}" >>"${FAKE}/pids"
    [[ $6 != "${FAIL_AT:-}" ]] || die "the run failed"
    echo "{\\"date\\": \\"2026-12-26T10:0${6%%-*}:00Z\\"}" >"$1/$6.json"
    touch "$1/$6.tool.csv"
}
main "$@"
"""
SUDO = """#!/bin/bash
echo "$*" >>"${FAKE}/calls"
"""
BENCH = """#!/bin/bash
echo "$1 $3" >>"${FAKE}/server"
echo log >"$2"
"""
STEPS = """import pathlib, sys
print("steps", *sys.argv[1:])
pathlib.Path(sys.argv[sys.argv.index("--csv") + 1]).write_text("time_utc\\n")
"""
VALIDATE = """import pathlib, sys
pathlib.Path(sys.argv[1], "validation.csv").write_text("run\\n")
"""


def is_running(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


class ServerLoad(unittest.TestCase):
    def setUp(self):
        self.root = pathlib.Path(self.enterContext(tempfile.TemporaryDirectory()))
        for folder in ("bin", "build", "bench/.venv/bin"):
            (self.root / folder).mkdir(parents=True)
        script = (ROOT / "bench/run.sh").read_text(encoding="utf-8")
        # With the real copy of netns.sh, the test would change the real network.
        self.assertGreaterEqual(script.count("/usr/local/sbin/dls-netns"), 2)
        self.assertTrue(script.endswith('\nmain "$@"\n'))
        script = script.replace("/usr/local/sbin/dls-netns", f"{self.root}/none").removesuffix('main "$@"\n') + FALSE_RUN
        for name, text in {"bench/run.sh": script, "bin/sudo": SUDO, "bench/bench.sh": BENCH, "bench/steps.py": STEPS,
                           "bench/validate.py": VALIDATE}.items():  # fmt: skip
            (self.root / name).write_text(text, encoding="utf-8")
            (self.root / name).chmod(0o755)
        for name in ("background.py", "data_sums.py"):
            shutil.copy(ROOT / "bench" / name, self.root / "bench")
        os.symlink(sys.executable, self.root / "bench/.venv/bin/python")
        subprocess.run(["git", "init", "--quiet", self.root], check=True, env=self.environment())

    def environment(self, **more):
        return {"PATH": f"{self.root}/bin:/usr/bin:/bin", "FAKE": str(self.root), "GIT_CONFIG_GLOBAL": "/dev/null"} | more

    def command(self, *arguments, code=0, **more):
        result = subprocess.run(["bash", "bench/run.sh", *arguments], check=False, capture_output=True, text=True,
                                cwd=self.root, env=self.environment(**more), timeout=60)  # fmt: skip
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        return result.stdout + result.stderr

    def scenario(self, code=0, **more):
        output = self.command("server-load", code=code, **more)
        (folder,) = (self.root / "results").glob("*-server-load")
        return output, folder

    def lines(self, name):
        return (self.root / name).read_text(encoding="utf-8").splitlines()

    def test_order_and_background(self):
        """Nine runs of 50 uplinks at 0 ms, one each 1.2 s, each one with its program and only with this one."""
        self.scenario()
        programs = {"quiet": "", "processor": "bench/background.py processor",
                    "disk": "bench/background.py disk build/background.tmp"}  # fmt: skip
        self.assertEqual([line.rstrip() for line in self.lines("runs")],
                         [f"0 0 50 1.2 {name} {programs[name.partition('-')[2]]}".rstrip() for name in NAMES])  # fmt: skip
        pids = [int(line) for line in self.lines("pids")]
        self.assertEqual(len(set(pids)), 6)
        self.assertFalse([pid for pid in pids if is_running(pid)])

    def test_results(self):
        """The load before and after each run, and the steps of the server between the start of a run and of the next."""
        output, folder = self.scenario()
        with (folder / "load.csv").open(encoding="ascii", newline="") as handle:
            rows = list(csv.DictReader(handle))
        self.assertEqual([(row["run"], row["background"]) for row in rows], list(zip(NAMES, ORDER, strict=True)))
        for row in rows:
            self.assertGreaterEqual(float(row["load_before"]), 0)
            self.assertGreaterEqual(float(row["load_after"]), 0)
        path = folder.relative_to(self.root)
        first = (folder / "1-quiet.steps.txt").read_text(encoding="utf-8")
        self.assertEqual(first, f"steps {path}/server.log --csv {path}/1-quiet.steps.csv --from 2026-12-26T10:01:00Z"
                                " --to 2026-12-26T10:02:00Z\n")  # fmt: skip
        last = (folder / "9-disk.steps.txt").read_text(encoding="utf-8")
        self.assertEqual(last, f"steps {path}/server.log --csv {path}/9-disk.steps.csv --from 2026-12-26T10:09:00Z\n")
        self.assertRegex(self.lines("server")[0], r"^log 20\d\d-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
        self.assertIn("results in", output)

    def test_error_in_a_run(self):
        """After an error, the program of the background stops too, and the network goes back to 0 ms."""
        output, _ = self.scenario(code=1, FAIL_AT="3-disk")
        self.assertIn("the run failed", output)
        self.assertEqual(len(self.lines("runs")), 3)
        self.assertFalse([line for line in self.lines("pids") if is_running(int(line))])
        self.assertTrue(self.lines("calls")[-1].endswith("set --delay 0 --loss 0"))

    def test_background_that_does_not_start(self):
        (self.root / "bench/background.py").write_text("raise SystemExit('no disk')\n", encoding="utf-8")
        output, _ = self.scenario(code=1)
        self.assertIn("no disk", output)
        self.assertEqual(len(self.lines("runs")), 1)  # the quiet one

    def test_store(self):
        _, folder = self.scenario()
        (self.root / "data").mkdir()
        self.command("store", str(folder.relative_to(self.root)))
        names = {path.name for path in (self.root / "data/server-load").iterdir()}
        parts = ("json", "tool.csv", "steps.csv", "steps.txt")
        self.assertEqual(names, {"validation.csv", "load.csv", *(f"{name}.{part}" for name in NAMES for part in parts)})

    def test_store_a_second_measurement(self):
        """It goes to its own folder: a stored result is never replaced. The same call again writes to the same folder."""
        _, first = self.scenario()
        (self.root / "data").mkdir()
        others = []
        for number in (2, 3):
            others.append(first.with_name(f"{number}-server-load"))
            shutil.copytree(first, others[-1])
            (others[-1] / "load.csv").write_text(f"measurement {number}\n", encoding="ascii")

        def store(folder, code=0):
            output = self.command("store", str(folder.relative_to(self.root)), code=code)
            return output, {path.name: (path / "load.csv").read_bytes() for path in (self.root / "data").iterdir() if path.is_dir()}

        content = [(folder / "load.csv").read_bytes() for folder in (first, others[0])]
        self.assertEqual(store(first)[1], {"server-load": content[0]})
        self.assertEqual(store(first)[1], {"server-load": content[0]})
        both = {"server-load": content[0], "server-load-2": content[1]}
        for folder in (others[0], others[0], first):
            self.assertEqual(store(folder)[1], both)
        output, stored = store(others[1], code=1)
        self.assertIn("two other measurements", output)
        self.assertEqual(stored, both)


class Background(unittest.TestCase):
    """The real program."""

    def start(self, *arguments):
        process = subprocess.Popen([sys.executable, "-B", PROGRAM, *arguments], stdout=subprocess.PIPE, text=True)
        self.addCleanup(process.stdout.close)
        self.addCleanup(process.wait)
        self.addCleanup(process.kill)
        self.assertEqual(process.stdout.readline(), f"background: {arguments[0]}\n")
        return process

    def test_processor(self):
        """It has the lowest priority, and it uses the processor."""
        process = self.start("processor")
        self.assertEqual(os.getpriority(os.PRIO_PROCESS, process.pid), 19)

        def used():
            fields = pathlib.Path(f"/proc/{process.pid}/stat").read_text(encoding="ascii").rpartition(")")[2].split()
            return int(fields[11]) + int(fields[12])  # utime and stime

        before, end = used(), time.monotonic() + 10
        while used() < before + 5 and time.monotonic() < end:
            time.sleep(0.05)
        self.assertGreaterEqual(used(), before + 5)
        process.send_signal(signal.SIGTERM)
        self.assertEqual(process.wait(5), -signal.SIGTERM)

    def test_disk(self):
        """It writes again and again, and the file does not grow."""
        with tempfile.TemporaryDirectory() as folder:
            path = pathlib.Path(folder) / "file"
            process = self.start("disk", path)
            seen, end = set(), time.monotonic() + 10
            while len(seen) < 5 and time.monotonic() < end:
                seen.add(path.read_bytes())
                time.sleep(0.01)
            self.assertGreaterEqual(len(seen), 5)
            self.assertLessEqual(path.stat().st_size, 512)
            process.send_signal(signal.SIGTERM)
            self.assertEqual(process.wait(5), -signal.SIGTERM)

    def test_parent_is_gone(self):
        """If run.sh is killed, nothing can stop the program: then it stops alone."""
        for arguments in ("processor", "disk build/none/../background.test"):
            with self.subTest(arguments=arguments), tempfile.TemporaryDirectory() as folder:
                (pathlib.Path(folder) / "build/none").mkdir(parents=True)
                script = (f'"{sys.executable}" -B "{PROGRAM}" {arguments} >out & '
                          "while [ ! -s out ]; do kill -0 $! || exit 1; sleep 0.01; done; echo $!")  # fmt: skip
                result = subprocess.run(["sh", "-c", script], check=False, capture_output=True, text=True, cwd=folder, timeout=10)
                self.assertEqual(result.returncode, 0, result.stderr)
                pid = int(result.stdout)
                end = time.monotonic() + 10
                while is_running(pid) and time.monotonic() < end:
                    time.sleep(0.02)
                self.assertFalse(is_running(pid))

    def test_wrong_arguments(self):
        for arguments in ([], ["other"], ["disk"], ["processor", "file"]):
            with self.subTest(arguments=arguments):
                result = subprocess.run([sys.executable, "-B", PROGRAM, *arguments], check=False, capture_output=True, timeout=10)
                self.assertEqual(result.returncode, 2)


if __name__ == "__main__":
    unittest.main()
