#!/usr/bin/env python3
"""test_diagnose.py - tests of bench/diagnose.py: no Internet, no root rights.

A small DNS server and a small Semtech server work on 127.0.0.1, each one in a thread. A function
takes the place of ping. Only the standard library is necessary. test_bench.py starts these tests too.
Usage: test_diagnose.py (from the root of the repository)
"""

import contextlib
import io
import pathlib
import socket
import struct
import sys
import threading
import time
import unittest
import unittest.mock

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "bench"))
sys.dont_write_bytecode = True

import diagnose  # noqa: E402
from small_dns import TYPE_A, TYPE_CNAME, answer, encoded, record  # noqa: E402

LOCAL = "127.0.0.1"
NAME = "chirpstack.example.org"
HOME = socket.inet_aton(LOCAL)


class Diagnosis(unittest.TestCase):
    def setUp(self):
        self.enterContext(unittest.mock.patch.object(diagnose, "TIMEOUT_S", 0.15))
        self.pinged = []
        self.ping = diagnose.Ping(0.4, "3 of 3 answers")

        def ping(address):
            self.pinged.append(address)
            return self.ping

        self.real_ping = diagnose.ping
        self.enterContext(unittest.mock.patch.object(diagnose, "ping", ping))

    def server(self, reply):
        """A UDP server in a thread. reply: from the request to the list of the answers. Its port, and the requests."""
        sock = self.enterContext(socket.socket(socket.AF_INET, socket.SOCK_DGRAM))
        sock.bind((LOCAL, 0))
        sock.settimeout(10)  # the thread ends, also after an error
        requests = []

        def serve():
            with contextlib.suppress(OSError):  # the end of the test closes the socket
                while True:
                    request, client = sock.recvfrom(2048)
                    requests.append(request)
                    for data in reply(request):
                        sock.sendto(data, client)

        threading.Thread(target=serve, daemon=True).start()
        return sock.getsockname()[1], requests

    def semtech(self, delay=0.0):
        def reply(request):
            time.sleep(delay)
            return [b"\x02" + request[1:3] + b"\x04"]

        return self.server(reply)[0]

    def closed_port(self):
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.bind((LOCAL, 0))
            return sock.getsockname()[1]

    def diagnose(self, *options):
        """The exit code and the lines of the output."""
        output = io.StringIO()
        with unittest.mock.patch.object(sys, "argv", ["diagnose.py", *map(str, options)]), contextlib.redirect_stdout(output):
            code = diagnose.main()
        return code, output.getvalue().splitlines()

    def name(self, reply, *options):
        """The diagnosis of NAME with this DNS server. The Semtech server is good."""
        port, self.queries = self.server(reply)
        return self.diagnose(NAME, "--dns", f"{LOCAL}:{port}", "--port", self.semtech(), *options)

    def expect_name_failure(self, reply, text):
        code, lines = self.name(reply)
        self.assertEqual(code, 3, lines)
        self.assertTrue(lines[0].startswith("1. Name: FAIL"), lines)
        self.assertIn(text, lines[-1])
        self.assertEqual((len(lines), self.pinged), (2, []))  # it stops at the first step that fails


class Name(Diagnosis):
    def test_probe_dns_query(self):
        """The bytes: one question, recursion, type A, class IN."""
        self.assertEqual(self.name(lambda query: [answer(query, [record(TYPE_A, HOME)])])[0], 0)
        (query,) = self.queries
        self.assertEqual(query[2:], bytes.fromhex("0100 0001 0000 0000 0000") + encoded(NAME) + bytes.fromhex("0001 0001"))

    def test_probe_dns_no_answer(self):
        """Two attempts, then a closed port."""
        self.expect_name_failure(lambda query: [], "does not answer")
        self.assertEqual(len(self.queries), 2)
        code, lines = self.diagnose(NAME, "--dns", f"{LOCAL}:{self.closed_port()}")
        self.assertEqual(code, 3)
        self.assertIn("nothing listens", lines[-1])

    def test_probe_dns_second_attempt(self):
        """A lost packet is not a broken server."""
        self.assertEqual(self.name(lambda query: [answer(query, [record(TYPE_A, HOME)])] if len(self.queries) == 2 else [])[0], 0)

    def test_probe_dns_nxdomain(self):
        self.expect_name_failure(lambda query: [answer(query, [], 3)], "does not exist")

    def test_probe_dns_refused(self):
        for rcode, text in ((5, "REFUSED"), (2, "SERVFAIL"), (4, "code 4")):
            self.expect_name_failure(lambda query, rcode=rcode: [answer(query, [], rcode)], text)

    def test_probe_dns_no_address(self):
        """The name exists, but the answer is empty, or it has only another type."""
        for records in ([], [record(28, bytes(16))]):
            self.expect_name_failure(lambda query, records=records: [answer(query, records)], "no IPv4 address")

    def test_probe_dns_pointer_loop(self):
        """A pointer to itself, one to a later byte, two that alternate, and a name of more than 255 bytes."""
        end = 12 + len(encoded(NAME)) + 4  # of the question: the first record starts here
        loop = struct.pack(">H", 0xC000 | end)
        later = struct.pack(">H", 0xC000 | end + 20)
        label = b"\x01a" + loop  # it goes back to its own label
        for owner in (loop, later, label):
            self.expect_name_failure(lambda query, owner=owner: [answer(query, [record(TYPE_A, HOME, owner)])], "wrong")
        long = b"\x3f" + b"a" * 63
        self.expect_name_failure(lambda query: [answer(query, [record(TYPE_A, HOME, long * 4 + b"\0")])], "wrong")

    def test_probe_dns_cut_answer(self):
        """Each shorter answer is an error, never an exception and never an address."""
        query = diagnose.dns_query(NAME, 0x1234)
        whole = answer(query, [record(TYPE_CNAME, encoded("other.example.org")), record(TYPE_A, HOME, encoded("other.example.org"))])
        self.assertEqual(diagnose.read_answer(whole, query), LOCAL)
        for size in range(len(whole)):
            with self.subTest(size=size), self.assertRaises(diagnose.DnsError):
                diagnose.read_answer(whole[:size], query)
        self.expect_name_failure(lambda query: [answer(query, [record(TYPE_A, HOME)])[:-1]], "wrong")

    def test_probe_dns_wrong_size_of_the_address(self):
        self.expect_name_failure(lambda query: [answer(query, [record(TYPE_A, HOME + b"\0")])], "wrong")

    def test_probe_dns_truncated(self):
        """The server says itself that its answer is cut (bit TC), and it has no address."""
        self.expect_name_failure(lambda query: [query[:2] + b"\x83\x80" + answer(query, [])[4:]], "cut")

    def test_probe_dns_random_bytes(self):
        """Changes of one byte: an address or an error of the DNS, never another exception."""
        query = diagnose.dns_query(NAME, 0x1234)
        whole = answer(query, [record(TYPE_CNAME, encoded("b.example.org")), record(TYPE_A, HOME, encoded("b.example.org"))])
        for at in range(len(whole)):
            for value in (0, 1, 0x3F, 0x40, 0xC0, 0xFF, whole[at] ^ 1):
                with contextlib.suppress(diagnose.DnsError):
                    socket.inet_aton(diagnose.read_answer(whole[:at] + bytes([value]) + whole[at + 1 :], query))

    def test_probe_dns_other_answers(self):
        """An answer with another identifier or another question does not count. The good one comes later."""
        def reply(query):
            other = bytes([query[0] ^ 1]) + query[1:]
            question = query[:12] + encoded("wrong.example.org") + query[-4:]
            return [answer(data, [record(TYPE_A, bytes([9, 9, 9, 9]))]) for data in (other, question)] + [
                answer(query, [record(TYPE_A, HOME)])]  # fmt: skip

        self.assertEqual(self.name(reply)[0], 0)
        self.assertEqual(self.pinged, [LOCAL])
        self.pinged.clear()
        self.expect_name_failure(lambda query: reply(query)[:2], "wrong")

    def test_probe_dns_cname(self):
        """The records can have any order, and the owner can be in capital letters. The address of a name that nobody
        asked for does not count."""
        chain = [
            record(TYPE_A, bytes([9, 9, 9, 9]), encoded("other.example.org")),
            record(TYPE_A, HOME, encoded("C.example.org")),
            record(TYPE_CNAME, encoded("c.example.org"), encoded("b.example.org")),
            record(TYPE_CNAME, encoded("b.example.org")),
        ]
        self.assertEqual(self.name(lambda query: [answer(query, chain)])[0], 0)
        self.assertEqual(self.pinged, [LOCAL])
        circle = [record(TYPE_CNAME, encoded("b.example.org")), record(TYPE_CNAME, encoded(NAME), encoded("b.example.org"))]
        for records, text in ((chain[3:], "no IPv4 address"), (chain[:1], "no IPv4 address"), (circle, "wrong")):
            self.pinged.clear()
            self.expect_name_failure(lambda query, records=records: [answer(query, records)], text)

    def test_names_that_are_not_possible(self):
        for name in ("a..b", "a" * 64 + ".org", ".".join(["a" * 60] * 5), "", "-c", "::1", "10.10.2.256.7"):
            with self.subTest(name=name), contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as error:
                self.diagnose("--dns", f"{LOCAL}:1", "--", name)
            self.assertEqual(error.exception.code, 2)

    def test_resolv_conf(self):
        for text, expected in (
            ("# nameserver 1.1.1.1\nsearch x\nnameserver 10.255.255.254\nnameserver 8.8.8.8\n", "10.255.255.254"),
            ("options x\nnameserver\t9.9.9.9 # a\n", "9.9.9.9"), ("search x\nnameserver\n", None), ("", None),
        ):  # fmt: skip
            with self.subTest(text=text):
                self.assertEqual(diagnose.first_nameserver(text), expected)


class Path(Diagnosis):
    TEXT = """PING 10.10.2.2 (10.10.2.2) 56(84) bytes of data.
64 bytes from 10.10.2.2: icmp_seq=1 ttl=63 time=760 ms

--- 10.10.2.2 ping statistics ---
3 packets transmitted, %s received%s, 33%% packet loss, time 2001ms
"""

    def test_output_of_ping(self):
        times = "rtt min/avg/max/mdev = 760.281/760.541/760.812/0.217 ms\n"
        found = diagnose.read_ping(self.TEXT % (2, "") + times)
        self.assertEqual((found.average_ms, found.text), (760.541, "2 of 3 answers"))
        for text, expected in (
            (self.TEXT % (0, ", +3 errors"), "no answer"), ("ping: connect: Network is unreachable\n", "no route"),
            ("From 10.10.1.1 icmp_seq=1 Destination Host Unreachable\n" + self.TEXT % (0, ", +3 errors"), "no route"), ("", "no answer"),
        ):  # fmt: skip
            found = diagnose.read_ping(text)
            self.assertIsNone(found.average_ms)
            self.assertIn(expected, found.text)

    def test_no_ping_and_no_service(self):
        self.ping = diagnose.Ping(None, "no route")
        code, lines = self.diagnose(LOCAL, "--port", self.server(lambda request: [])[0])
        self.assertEqual(code, 4)
        self.assertTrue(lines[1].startswith("2. Path: FAIL, no route"), lines)
        self.assertIn("no route", lines[-1])

    def test_no_ping_but_a_service(self):
        """Some servers do not answer to ping."""
        self.ping = diagnose.Ping(None, "no answer")
        code, lines = self.diagnose(LOCAL, "--port", self.semtech())
        self.assertEqual(code, 0)
        self.assertIn("does not answer to ping", lines[-1])

    def test_ping_without_rights(self):
        """ping did not start, so nothing is known about its answers. In a new network namespace no user may use it."""
        for text in ("ping: socktype: SOCK_RAW\nping: socket: Operation not permitted\nping: => missing cap_net_raw+p capability or setuid?\n",
                     "ping: permission denied (are you root?)\n"):  # fmt: skip
            self.assertEqual(diagnose.read_ping(text), diagnose.Ping(None, "this user has no right to use ping", False))
        # A firewall of this computer: ping started.
        self.assertEqual(diagnose.read_ping("ping: sendmsg: Operation not permitted\n" + self.TEXT % (0, "")), diagnose.Ping(None, "no answer"))

    def test_ping_not_installed(self):
        with unittest.mock.patch.object(diagnose.subprocess, "run", side_effect=FileNotFoundError):
            self.assertEqual(self.real_ping(LOCAL), diagnose.Ping(None, "the program ping is not installed", False))

    def test_ping_not_possible(self):
        """No sentence about an answer to ping. If the service is silent too, the cause can also be the service."""
        self.ping = diagnose.Ping(None, "this user has no right to use ping", False)
        code, lines = self.diagnose(LOCAL, "--port", self.semtech())
        self.assertEqual((code, lines[1]), (0, "2. Path: OK, the computer answers in step 3. No ping: this user has no right to use ping"))
        self.assertEqual(lines[-1], diagnose.CONCLUSIONS["RX1"])
        port = self.server(lambda request: [])[0]
        code, lines = self.diagnose(LOCAL, "--port", port)
        self.assertEqual((code, lines[1]), (4, "2. Path: not known. No ping: this user has no right to use ping"))
        self.assertEqual(lines[-1], f"No answer from the computer {LOCAL} on UDP port {port}, and ping is not possible here. "
                                    "Check the cable, the address, the router and the service.")  # fmt: skip

    def test_no_ping_and_a_closed_port(self):
        """The message "port unreachable" comes from the computer itself, so the path is good."""
        self.ping = diagnose.Ping(None, "no answer")
        self.assertEqual(self.diagnose(LOCAL, "--port", self.closed_port())[0], 5)


class Service(Diagnosis):
    def test_port_closed(self):
        port = self.closed_port()
        code, lines = self.diagnose(LOCAL, "--port", port)
        self.assertEqual(code, 5)
        self.assertEqual(lines[-1], f"The computer answers, but nothing listens on UDP port {port}.")

    def test_service_silent(self):
        """No answer, or answers of another type or with another token."""
        def wrong(request):
            other = bytes(byte ^ 1 for byte in request[1:3])  # never the same token
            return [b"\x02" + request[1:3] + b"\x01", b"\x02\x00", b"\x02" + other + b"\x04"]

        for reply in (lambda request: [], wrong):
            port, requests = self.server(reply)
            code, lines = self.diagnose(LOCAL, "--port", port)
            self.assertEqual(code, 5)
            self.assertIn("firewall", lines[-1])
            self.assertEqual(len(requests), 3)

    def test_eui(self):
        """The server sends the orders of a gateway to the address of its last PULL_DATA, so never the EUI of the bench."""
        port, requests = self.server(lambda request: [b"\x02" + request[1:3] + b"\x04"])
        self.diagnose(LOCAL, "--port", port)
        self.assertEqual({request[3:] for request in requests}, {b"\x02" + bytes.fromhex("d15c0000000000ff")})
        self.assertEqual(len({request[1:3] for request in requests}), 5)

    def test_lost_packets(self):
        """Two of the five answers are lost: the median of the others."""
        count = iter(range(100))
        port = self.server(lambda request: [] if next(count) in (0, 3) else [b"\x02" + request[1:3] + b"\x04"])[0]
        self.assertEqual(self.diagnose(LOCAL, "--port", port)[0], 0)


class Delay(Diagnosis):
    def test_delay_limits(self):
        """R = 1 s, m = 42.5 ms, S = 341 ms: 616.5 and 808.25 ms. At the limit, the answer is late."""
        for round_trip, code in ((616_499, 0), (616_500, 0), (808_249, 0), (808_250, 6)):
            result = diagnose.delay(round_trip, 1, 42_500, 341_000)
            self.assertEqual((result.code, result.rx1_limit_us, result.rx2_limit_us), (code, 616_500, 808_250))
        for round_trip, windows in ((616_499, "RX1"), (616_500, "RX2"), (808_249, "RX2"), (808_250, "")):
            self.assertEqual(diagnose.delay(round_trip, 1, 42_500, 341_000).window, windows)

    def test_other_settings(self):
        """With R of 5 s, the window RX2 does not help. A limit is never below 0."""
        result = diagnose.delay(4_616_499, 5, 42_500, 341_000)
        self.assertEqual((result.window, result.rx1_limit_us, result.rx2_limit_us), ("RX1", 4_616_500, 4_616_500))
        self.assertEqual(diagnose.delay(4_616_500, 5, 42_500, 341_000).code, 6)
        result = diagnose.delay(0, 1, 42_500, 3_000_000)
        self.assertEqual((result.code, result.rx1_limit_us, result.rx2_limit_us), (6, 0, 0))

    def test_texts(self):
        """A server that needs 100 ms: only RX2 with S of 900 ms, and no answer in time with S of 1900 ms."""
        self.enterContext(unittest.mock.patch.object(diagnose, "TIMEOUT_S", 1))
        port = self.semtech(0.1)
        for server_time, code, texts in ((341, 0, ("RX1",)), (900, 0, ("only", "RX2", "28 times")),
                                         (1900, 6, ("rx1_delay", "rx_window", "deduplication_delay", "docs/NOTICE.md"))):  # fmt: skip
            found, lines = self.diagnose(LOCAL, "--port", port, "--server-time", server_time)
            self.assertEqual(found, code)
            for text in texts:
                self.assertIn(text, lines[-1])

    def test_all_good(self):
        code, lines = self.name(lambda query: [answer(query, [record(TYPE_A, HOME)])])
        self.assertEqual((code, len(lines)), (0, 5))
        self.assertTrue(lines[0].startswith(f"1. Name: OK, {NAME} is {LOCAL}"))
        self.assertTrue(lines[1].startswith("2. Path: OK, 3 of 3 answers to ping, round trip 0.4 ms"))
        self.assertTrue(lines[2].startswith("3. Service: OK"))
        self.assertRegex(lines[3], r"^4\. Delay: round trip \d+\.\d ms .*RX1 .* 616\.5 ms, RX2 .* 808\.2 ms")
        self.assertIn("in time for RX1", lines[4])

    def test_address(self):
        """No DNS query for an address."""
        code, lines = self.diagnose(LOCAL, "--dns", f"{LOCAL}:1", "--port", self.semtech())
        self.assertEqual(code, 0)
        self.assertEqual(lines[0], "1. Name: not necessary, 127.0.0.1 is an address")

    def test_wrong_options(self):
        for options in (["-R", "0"], ["-R", "16"], ["-m", "-1"], ["-m", "x"], ["--port", "0"], ["--port", "65536"], ["--dns", "x"],
                        ["--dns", "1.2.3.4:0"], ["--server-time", "-5"], ["--gateway-eui", "12"]):  # fmt: skip
            with self.subTest(options=options), contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as error:
                self.diagnose(LOCAL, *options)
            self.assertEqual(error.exception.code, 2)


if __name__ == "__main__":
    unittest.main()
