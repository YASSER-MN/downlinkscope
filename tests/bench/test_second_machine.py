#!/usr/bin/env python3
"""test_second_machine.py - tests of bench/second_machine.sh (E6), without Docker, root rights or the bench.

The script works in a copy of its folder. False programs take the place of docker, sudo, make, git and of the scripts that
it calls. Only the standard library is necessary. test_bench.py starts these tests too.
Usage: test_second_machine.py (from the root of the repository)
"""

import os
import pathlib
import signal
import subprocess
import tempfile
import time
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
# Ubuntu 24.04 does not permit it to a normal user.
HAS_NAMESPACE = subprocess.run(["unshare", "--map-root-user", "--net", "true"], check=False, capture_output=True).returncode == 0

# Each false program writes its name and its arguments to the file calls. It fails if the file fail has this line.
FALSE = """#!/bin/bash
call="$(basename "$0") $*"
echo "${call}" >>"${FAKE}/calls"
if grep -q -x -F -- "${call}" "${FAKE}/fail" 2>/dev/null; then
    for i in {1..20}; do echo "line ${i} of ${call}"; done
    exit 1
fi
case "${call}" in
"sudo bench/netns.sh status") echo "topology: $(cat "${FAKE}/topology")" ;;
"ip -4 route show match 10.10.1.0/24") cat "${FAKE}/routes" ;;
"run.sh campaign e6") [[ ! -e ${FAKE}/long ]] || { echo $$ >"${FAKE}/campaign.pid"; exec sleep 60; } ;;
"run.sh smoke") printf "{'RX1': 10, 'RX2': 0}\\n{'RX1': 0, 'RX2': 10}\\n" ;;
esac
"""
PROGRAMS = ("docker", "sudo", "make", "git", "jq", "tcpdump", "ip", "ping", "openssl", "curl", "cc", "pkg-config")


class SecondMachine(unittest.TestCase):
    def setUp(self):
        self.root = pathlib.Path(self.enterContext(tempfile.TemporaryDirectory()))
        for folder in ("bin", "sbin", "bench/.venv/bin", "bench/campaigns"):
            (self.root / folder).mkdir(parents=True)
        script = (ROOT / "bench/second_machine.sh").read_text(encoding="utf-8")
        # The false programs change nothing, so the tests can also run as root.
        self.assertEqual(script.count("${EUID}"), 1)
        (self.root / "bench/second_machine.sh").write_text(script.replace("${EUID}", "1000"), encoding="utf-8")
        for name in PROGRAMS:
            self.program(f"bin/{name}")
        self.program("sbin/tc")
        for name in ("bench.sh", "run.sh", ".venv/bin/python"):
            self.program(f"bench/{name}")
        (self.root / "bench/campaigns/e6.csv").write_text("run\na\nb\n", encoding="ascii")
        (self.root / "topology").write_text("up\n", encoding="ascii")
        (self.root / "routes").write_text("default via 192.168.1.1 dev eth0\n", encoding="ascii")

    def program(self, name):
        path = self.root / name
        path.write_text(FALSE, encoding="ascii")
        path.chmod(0o755)

    def measure(self, code, *failures, path="{root}/bin:{root}/sbin:/usr/bin:/bin"):
        """The output of 'second_machine.sh measure', if the calls of failures fail."""
        (self.root / "calls").write_text("", encoding="ascii")
        (self.root / "fail").write_text("".join(f"{line}\n" for line in failures), encoding="ascii")
        environment = {"PATH": path.format(root=self.root), "FAKE": str(self.root)}
        # The time limit: nothing of the script may keep its output open after its end.
        result = subprocess.run(["bash", self.root / "bench/second_machine.sh", "measure"], check=False, capture_output=True,
                                text=True, env=environment, stdin=subprocess.DEVNULL, timeout=20)  # fmt: skip
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        return result.stdout + result.stderr

    def calls(self):
        return (self.root / "calls").read_text(encoding="ascii").splitlines()

    def test_all_steps(self):
        """The order of bench/README.md: network, server, key, devices, short measurement, campaign."""
        self.assertIn("0 of 2 runs", self.measure(0))
        expected = [
            "sudo bench/netns.sh set --delay 100", "sudo bench/netns.sh verify", "sudo bench/netns.sh set --delay 0", "bench.sh up",
            "bench.sh apikey", "python bench/provision.py --devices 8", "run.sh smoke", "run.sh campaign e6",
        ]  # fmt: skip
        self.assertEqual([call for call in self.calls() if call in expected], expected)

    def test_no_docker(self):
        output = self.measure(1, "docker info")
        self.assertIn("Docker does not answer", output)
        self.assertFalse([call for call in self.calls() if call.startswith(("sudo", "make"))])

    def test_network_share(self):
        """27 December 2026: the home folder on the server of the school is a share, and root cannot write there. The script says
        it before the build and before a change of the network."""
        output = self.measure(1, "sudo touch results/second-machine/.root")
        self.assertIn("network share", output)
        self.assertFalse([call for call in self.calls() if call.startswith(("make", "sudo bench", "bench.sh"))])

    def test_no_compose_plugin(self):
        """The package docker.io of Ubuntu does not have it."""
        self.assertIn("Compose", self.measure(1, "docker compose version"))

    def test_missing_program(self):
        """bench.sh waits for the server with curl: without it, the server seems to be silent."""
        (self.root / "only").mkdir()
        for name in ("bash", "dirname", "mkdir", "basename", "grep", "cat"):
            os.symlink(f"/usr/bin/{name}", self.root / "only" / name)
        (self.root / "bin/curl").unlink()
        output = self.measure(1, path="{root}/bin:{root}/sbin:{root}/only")
        self.assertRegex(output, r"these programs are missing: .*\bcurl\b")

    def test_not_a_clone(self):
        """The runs keep the commit, so an archive cannot measure."""
        self.assertIn("clone", self.measure(1, "git status --porcelain -- bench src include third_party Makefile"))

    def test_step_that_stops(self):
        """The last 15 lines, the name of the complete file, and no other step."""
        output = self.measure(1, "make all bench-lib")
        self.assertNotIn("line 5 of make", output)
        for text in ("line 6 of make", "line 20 of make", "step 'build'", "results/second-machine/build.log"):
            self.assertIn(text, output)
        self.assertNotIn("run.sh campaign e6", self.calls())
        self.assertIn("line 1 of make", (self.root / "results/second-machine/build.log").read_text(encoding="ascii"))

    def test_each_part_of_a_step(self):
        """A step has several commands. The first one that fails stops it, also if the last one is good."""
        for step, command in (
            ("network of the bench, round trip of 200 ms", "sudo bench/netns.sh verify"),
            ("server, key and devices", "bench.sh apikey"),
            ("server, key and devices", "python bench/provision.py --devices 8"),
            ("short measurement at 0 and 380 ms", "run.sh smoke"),
        ):
            with self.subTest(command=command):
                output = self.measure(1, command)
                self.assertIn(f"step '{step}'", output)
                self.assertIn(f"line 20 of {command}", output)
                self.assertNotIn("run.sh campaign e6", self.calls())

    def test_network_of_the_other_computer(self):
        """A VPN or the network of a school can contain the addresses of the bench. The bench would hide a part of it."""
        up = "sudo bench/netns.sh up --delay 100"
        (self.root / "topology").write_text("down\n", encoding="ascii")
        self.measure(0)
        self.assertIn(up, self.calls())
        (self.root / "routes").write_text("default via 192.168.1.1 dev eth0\n10.10.0.0/16 via 10.8.0.1 dev tun0\n", encoding="ascii")
        output = self.measure(1)
        self.assertIn("10.10.0.0/16 via 10.8.0.1 dev tun0", output)
        self.assertNotIn(up, self.calls())
        # The bench itself has such routes: a second start of the script goes on.
        (self.root / "topology").write_text("up\n", encoding="ascii")
        self.measure(0)

    @unittest.skipUnless(HAS_NAMESPACE, "this computer permits no private network namespace to a normal user")
    def test_routes_of_the_real_program(self):
        """'match' gives the larger networks that contain the bench, and not the others."""
        commands = "ip link set lo up; ip route add 10.10.0.0/16 dev lo; ip route add 10.20.0.0/16 dev lo; ip -4 route show match 10.10.1.0/24"
        result = subprocess.run(["unshare", "--map-root-user", "--net", "sh", "-c", commands], check=True, capture_output=True, text=True,
                                env={"PATH": "/usr/sbin:/usr/bin:/sbin:/bin"})  # fmt: skip
        self.assertEqual([line.split()[0] for line in result.stdout.splitlines()], ["10.10.0.0/16"])

    def test_the_bench_stays(self):
        """The network and the server continue after the script, on the computer of another person: it says how to stop them."""
        (self.root / "results/e6").mkdir(parents=True)
        (self.root / "results/e6/runs.csv").write_text("run\na\nb\n", encoding="ascii")
        (self.root / "data/e6").mkdir(parents=True)
        (self.root / "bench/second_machine.py").write_text("", encoding="ascii")
        for output in (self.measure(0), self.measure(1, "run.sh campaign e6")):
            self.assertIn("bench/bench.sh down", output)
            self.assertIn("sudo bench/netns.sh down", output)

    def test_sigterm(self):
        """The campaign does not continue without the script."""
        (self.root / "long").touch()
        for name in ("calls", "fail"):
            (self.root / name).write_text("", encoding="ascii")
        environment = {"PATH": f"{self.root}/bin:{self.root}/sbin:/usr/bin:/bin", "FAKE": str(self.root)}
        script = subprocess.Popen(["bash", self.root / "bench/second_machine.sh", "measure"], stdout=subprocess.DEVNULL,
                                  stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL, env=environment)  # fmt: skip
        self.addCleanup(script.wait)
        self.addCleanup(script.kill)
        path, end = self.root / "campaign.pid", time.monotonic() + 15
        while not (path.exists() and path.read_text(encoding="ascii")) and time.monotonic() < end:
            time.sleep(0.05)
        campaign = pathlib.Path("/proc", path.read_text(encoding="ascii").strip())
        self.assertTrue(campaign.exists())
        script.terminate()
        self.assertNotEqual(script.wait(10), 0)
        end = time.monotonic() + 5
        while campaign.exists() and time.monotonic() < end:
            time.sleep(0.05)
        if campaign.exists():
            os.kill(int(campaign.name), signal.SIGKILL)
            self.fail("the campaign continues")

    def test_second_start_of_the_server(self):
        """After a failed start: down, then up again. The second failure stops the step."""
        self.assertIn("step 'server, key and devices'", self.measure(1, "bench.sh up"))
        self.assertEqual([call for call in self.calls() if call.startswith("bench.sh")], ["bench.sh up", "bench.sh down", "bench.sh up"])


if __name__ == "__main__":
    unittest.main()
