#!/usr/bin/env python3
"""test_netns.py - tests of bench/netns.sh without the bench: the check of the addresses, and the rights of the capture.

The functions of the script work here without its last line. test_bench.py starts these tests too.
Usage: test_netns.py (from the root of the repository)
"""

import pathlib
import subprocess
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
# Ubuntu 24.04 does not permit it to a normal user.
HAS_NAMESPACE = subprocess.run(["unshare", "--map-root-user", "--net", "true"], check=False, capture_output=True).returncode == 0
PATH = "/usr/sbin:/usr/bin:/sbin:/bin"

# 'ip netns exec NAME COMMAND' starts the command here. The other programs write their arguments, and setpriv then starts its command.
IP = """#!/bin/bash
[[ $2 != list ]] || { echo "dls-gw (id: 0)"; exit; }
exec "${@:4}"
"""
SETPRIV = """#!/bin/bash
while [[ $1 == --* ]]; do echo "$1" >>"${FAKE}/setpriv.args"; shift; done
exec "$@"
"""
TCPDUMP = """#!/bin/bash
echo "$*" >"${FAKE}/tcpdump.args"
"""


class NetworkScript(unittest.TestCase):
    def setUp(self):
        self.root = pathlib.Path(self.enterContext(tempfile.TemporaryDirectory()))
        script = (ROOT / "bench/netns.sh").read_text(encoding="utf-8")
        self.assertTrue(script.endswith('\nmain "$@"\n'))
        self.functions = script.removesuffix('main "$@"\n')
        self.environment = {"PATH": f"{self.root}:{PATH}", "FAKE": str(self.root)}

    def bash(self, commands, *before, **environment):
        return subprocess.run([*before, "bash", "-c", self.functions + commands], check=False, capture_output=True, text=True,
                              env=self.environment | environment, timeout=20)  # fmt: skip

    @unittest.skipUnless(HAS_NAMESPACE, "this computer permits no private network namespace to a normal user")
    def test_addresses_of_the_host(self):
        """A larger network, for example of a VPN, contains the bench. A smaller one is a part of it."""
        for route, is_free in (("10.10.0.0/16", False), ("10.10.1.128/25", False), ("10.10.2.0/24", False), ("10.20.0.0/16", True), ("default", True)):
            with self.subTest(route=route):
                result = self.bash(f"ip link set lo up; ip route add {route} dev lo; check_no_conflict", "unshare", "--map-root-user", "--net")
                self.assertEqual(result.returncode, 0 if is_free else 1, result.stderr)
                self.assertEqual(route in result.stderr, not is_free, result.stderr)

    def test_many_namespaces(self):
        """The bench is the first one of a long list: the check does not stop the program ip before its end."""
        (self.root / "ip").write_text("#!/bin/bash\necho 'dls-gw (id: 0)'\nseq -f 'other-network-namespace-%.0f' 30000\n", encoding="ascii")
        (self.root / "ip").chmod(0o755)
        self.assertEqual(self.bash("topology_exists").returncode, 0)
        self.functions = self.functions.replace("dls-gw", "dls-g")  # the begin of a name is not the name
        self.assertEqual(self.bash("topology_exists").returncode, 1)

    def capture(self, **user):
        """The arguments of tcpdump, and the options of setpriv."""
        for name, text in (("ip", IP), ("setpriv", SETPRIV), ("tcpdump", TCPDUMP)):
            (self.root / name).write_text(text, encoding="ascii")
            (self.root / name).chmod(0o755)
        (self.root / "setpriv.args").write_text("", encoding="ascii")
        self.assertEqual(self.functions.count("${EUID}"), 1)
        self.functions = self.functions.replace("${EUID}", "0")
        result = self.bash("cmd_capture '/some where/a.pcap' 5", **user)
        self.assertEqual(result.returncode, 0, result.stderr)
        return tuple((self.root / name).read_text(encoding="ascii").splitlines() for name in ("tcpdump.args", "setpriv.args"))

    def test_capture_of_a_user(self):
        """tcpdump has the rights of the user and the right to capture, so it writes no file of another user."""
        program, rights = self.capture(SUDO_UID="1000", SUDO_GID="1000", SUDO_USER="student")
        self.assertEqual(program, ["-i gw0 -n -U -w /some where/a.pcap udp port 1700"])
        self.assertIn("--reuid=1000", rights)
        self.assertIn("--bounding-set=-all,+net_raw", rights)

    def test_capture_of_root(self):
        program, rights = self.capture()
        self.assertEqual(program, ["-i gw0 -n -U -w /some where/a.pcap -Z root udp port 1700"])
        self.assertEqual(rights, [])


if __name__ == "__main__":
    unittest.main()
