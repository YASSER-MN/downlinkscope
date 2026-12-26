#!/usr/bin/env python3
"""test_relay.py - tests of bench/relay.py with a false broker on this computer, and of the second place of the bridge.

Only the standard library is necessary. test_bench.py starts these tests too.
Usage: test_relay.py (from the root of the repository)
"""

import contextlib
import os
import pathlib
import re
import signal
import socket
import subprocess
import sys
import threading
import tomllib
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "bench"))
sys.dont_write_bytecode = True

import relay  # noqa: E402

LOCAL = "127.0.0.1"


class Relay(unittest.TestCase):
    def setUp(self):
        self.broker = self.enterContext(socket.create_server((LOCAL, 0)))
        self.broker.settimeout(5)
        self.server = self.enterContext(socket.create_server((LOCAL, 0)))
        # The address now, and not in the thread: test_no_broker closes the broker at once.
        threading.Thread(target=self.serve, args=(self.broker.getsockname(),), daemon=True).start()

    def serve(self, broker):
        with contextlib.suppress(OSError):  # the end of the test closes the socket
            relay.serve(self.server, broker)

    def connect(self):
        """A client, and the connection that the broker gets for it."""
        client = self.enterContext(socket.create_connection(self.server.getsockname(), timeout=5))
        other = self.enterContext(self.broker.accept()[0])
        other.settimeout(5)
        return client, other

    def read(self, sock, size):
        data = b""
        while len(data) < size:
            part = sock.recv(65536)
            self.assertTrue(part, "the connection ended")
            data += part
        return data

    def test_both_directions(self):
        client, broker = self.connect()
        for number in range(20):
            client.sendall(b"up %d" % number)
            self.assertEqual(self.read(broker, len(b"up %d" % number)), b"up %d" % number)
            broker.sendall(b"down %d" % number)
            self.assertEqual(self.read(client, len(b"down %d" % number)), b"down %d" % number)

    def test_many_bytes(self):
        """More than the buffers of the sockets, in both directions at the same time, and nothing changes."""
        client, broker = self.connect()
        up, down = os.urandom(3_000_000), os.urandom(3_000_000)
        senders = [threading.Thread(target=sock.sendall, args=(data,)) for sock, data in ((client, up), (broker, down))]
        result = {}
        reader = threading.Thread(target=lambda: result.update(up=self.read(broker, len(up))))
        for thread in (*senders, reader):
            thread.start()
        self.assertEqual(self.read(client, len(down)), down)
        for thread in (*senders, reader):
            thread.join(5)
        self.assertEqual(result["up"], up)

    def test_two_clients(self):
        first, broker_first = self.connect()
        second, broker_second = self.connect()
        second.sendall(b"second")
        first.sendall(b"first")
        self.assertEqual((self.read(broker_first, 5), self.read(broker_second, 6)), (b"first", b"second"))

    def test_end_of_each_side(self):
        """The bytes before the end arrive, then the other side also sees the end."""
        for number in (0, 1):
            pair = self.connect()
            pair[number].sendall(b"last")
            pair[number].close()
            self.assertEqual(self.read(pair[1 - number], 4), b"last")
            self.assertEqual(pair[1 - number].recv(10), b"")

    def test_no_broker(self):
        """The client sees the end of its connection. The relay goes on when the broker is back."""
        address = self.broker.getsockname()
        self.broker.close()
        with socket.create_connection(self.server.getsockname(), timeout=5) as client:
            self.assertEqual(client.recv(10), b"")
        self.broker = self.enterContext(socket.create_server(address))
        self.broker.settimeout(5)
        client, broker = self.connect()
        client.sendall(b"again")
        self.assertEqual(self.read(broker, 5), b"again")

    def test_no_waiting(self):
        """A small message leaves at once, also if the one before has no acknowledgement yet."""
        left, right = socket.create_connection(self.broker.getsockname()), self.broker.accept()[0]
        with left, right:
            relay.no_waiting(left)
            self.assertNotEqual(left.getsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY), 0)
            self.assertEqual(right.getsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY), 0)

    def test_program(self):
        """run.sh waits for the first line, and stops the program with SIGTERM."""
        broker = ":".join(map(str, self.broker.getsockname()))
        command = [sys.executable, "-B", ROOT / "bench/relay.py", "--listen", f"{LOCAL}:0", "--connect", broker]
        with subprocess.Popen(command, stdout=subprocess.PIPE, text=True) as process:
            try:
                first = process.stdout.readline()
                self.assertRegex(first, rf"^relay: {re.escape(LOCAL)}:[1-9]\d* to {re.escape(broker)}\n$")
                port = int(first.split()[1].rpartition(":")[2])
                with socket.create_connection((LOCAL, port), timeout=5) as client:
                    client.sendall(b"hello")
                    with self.broker.accept()[0] as other:
                        self.assertEqual(self.read(other, 5), b"hello")
            finally:
                process.send_signal(signal.SIGTERM)
            self.assertEqual(process.wait(5), -signal.SIGTERM)

    def test_wrong_address(self):
        for text in ("10.10.2.2", "10.10.2.2:", ":1883", "10.10.2.2:x", "10.10.2.2:70000"):
            with self.subTest(text=text), self.assertRaises(ValueError):
                relay.address(text)
        self.assertEqual(relay.address("10.10.2.2:1883"), ("10.10.2.2", 1883))


class SecondPlace(unittest.TestCase):
    """The files of the bridge that runs on the gateway."""

    CONFIGURATION = ROOT / "bench/chirpstack/bridge-on-gateway.toml"

    def test_same_topics(self):
        """The two bridges use the same topics, so ChirpStack sees no difference. Those of the container are variables."""
        mqtt = tomllib.loads(self.CONFIGURATION.read_text(encoding="utf-8"))["integration"]["mqtt"]
        compose = (ROOT / "bench/chirpstack/docker-compose.yml").read_text(encoding="utf-8")
        found = dict(re.findall(r"- INTEGRATION__MQTT__(\w+_TOPIC_TEMPLATE)=(.*)\n", compose))
        self.assertEqual({name.lower(): value for name, value in found.items()},
                         {name: value for name, value in mqtt.items() if name.endswith("_topic_template")})  # fmt: skip
        self.assertEqual(len(found), 3)

    def test_addresses(self):
        """The bridge listens only on the address of the gateway, and its broker is the relay, behind the slow link.
        The port of the relay is not 1883: with the mirrored network of WSL 2, a broker on Windows can have it."""
        content = tomllib.loads(self.CONFIGURATION.read_text(encoding="utf-8"))
        self.assertEqual(content["backend"]["semtech_udp"]["udp_bind"], "10.10.1.2:1700")
        self.assertEqual(content["integration"]["mqtt"]["auth"]["generic"]["servers"], ["tcp://10.10.2.2:21883"])
        script = (ROOT / "bench/run.sh").read_text(encoding="utf-8")
        self.assertIn("--listen 10.10.2.2:21883 --connect 10.10.3.11:1883", script)
        compose = (ROOT / "bench/chirpstack/docker-compose.yml").read_text(encoding="utf-8")
        self.assertIn("ipv4_address: 10.10.3.11 # MQTT on port 1883", compose)


if __name__ == "__main__":
    unittest.main()
