#!/usr/bin/env python3
"""test_tts.py - tests of the second server (bench/tts.sh, bench/tts/), without a container and without the bench.

The scripts work in a copy of their folder, with a false docker, ip and curl. The provisioning meets a small HTTP
server that keeps each request. Started by test_bench.py.
"""

import contextlib
import csv
import hashlib
import http.server
import importlib.util
import io
import json
import os
import pathlib
import re
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "bench"))
sys.dont_write_bytecode = True

import campaign  # noqa: E402
import plan  # noqa: E402
import settings  # noqa: E402
import validate  # noqa: E402

SECRET = "NNSXS.ABCDEFGHIJKLMNOPQRSTUVWXYZ234567.ABCDEFGHIJKLMNOPQRSTUVWXYZ234567"

# Each call goes to the file calls, one argument on each line, then a line "--".
DOCKER = """#!/bin/bash
printf '%s\\n' "$@" -- >>"${FAKE}/calls"
arguments=" $* "
case "${arguments}" in
*" ps --quiet --filter label=com.docker.compose.project="*)
    [[ ! -e ${FAKE}/engine-fails ]] || exit 1
    [[ ${arguments} != *"label=dls.variant=full-rtt "* || -e ${FAKE}/runs-full-rtt ]] || exit 0
    [[ ${arguments} != *"project=$(cat "${FAKE}/runs" 2>/dev/null) "* ]] || echo 0123456789ab ;;
*" --entrypoint cat stack /bin/ttn-lw-stack "*) cat "${FAKE}/program" ;;
*" is-db migrate "*) [[ ! -e ${FAKE}/migrate-fails ]] || { echo "no database" >&2; exit 1; } ;;
*" create-user-api-key "*) echo "a line of the log" >&2; cat "${FAKE}/answer" ;;
*" config --images "*) printf 'b:1@sha256:22\\na:1\\n' ;;
*" image inspect "*) echo "a@sha256:11" ;;
*" cp "*) exit 1 ;;
esac
"""
IP = "#!/bin/bash\necho '3: srv0 inet 10.10.2.2/24 scope global'\n"
CURL = "#!/bin/bash\nprintf '%s\\n' \"$@\" >>\"${FAKE}/curl\"\necho 200\n"


def module_of(name, path):
    specification = importlib.util.spec_from_file_location(name, ROOT / path)
    module = importlib.util.module_from_spec(specification)
    specification.loader.exec_module(module)
    return module


def official_program(first=1, second=1):
    """Bytes with the instructions of the two places, by hand: "np / 2", then the addition of QueueDelay."""
    at = bytes.fromhex("48 89 f9  48 c1 ef 3f  48 01 f9  48 d1 f9  48 03 0d")
    anytime = bytes.fromhex("48 89 f9  48 c1 ef 3f  48 8d 14 39  48 d1 fa  48 03 15")
    return b"\x7fELF" + b"begin" + at * first + bytes(range(256)) + anytime * second + b"end"


class FullRoundTrip(unittest.TestCase):
    """full_rtt.py with artificial bytes."""

    def setUp(self):
        self.folder = pathlib.Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.official, self.copy = self.folder / "official", self.folder / "copy"

    def program(self, content, code=0):
        self.official.write_bytes(content)
        command = [sys.executable, "-B", ROOT / "bench/tts/full_rtt.py", self.official, self.copy]
        result = subprocess.run(command, check=False, capture_output=True, text=True)
        self.assertEqual(result.returncode, code, result.stderr)
        return result.stdout + result.stderr

    def test_change(self):
        """Without the division: a copy of np to the same register, then instructions without an effect (0x90)."""
        content = official_program()
        output = self.program(content)
        copy = self.copy.read_bytes()
        self.assertEqual(len(copy), len(content))
        at = bytes.fromhex("48 89 f9" + "90" * 10 + "48 03 0d")
        anytime = bytes.fromhex("48 89 f9  48 89 ca" + "90" * 8 + "48 03 15")
        self.assertEqual(copy, b"\x7fELF" + b"begin" + at + bytes(range(256)) + anytime + b"end")
        self.assertEqual(self.official.read_bytes(), content)
        self.assertEqual(stat.S_IMODE(self.copy.stat().st_mode), 0o755)
        for text in (content, copy):
            self.assertIn(hashlib.sha256(text).hexdigest(), output)
        self.assertIn("20 bytes are different", output)

    def test_other_program(self):
        """The instructions are not there, or two times: another version. A changed copy is not changed again."""
        self.program(official_program())
        changed = self.copy.read_bytes()
        self.copy.unlink()
        for content in (b"", official_program(0, 1), official_program(1, 0), official_program(2, 1), official_program(1, 2), changed):
            self.assertIn("times in the program", self.program(content, code=1))
            self.assertFalse(self.copy.exists())

    def test_usage(self):
        result = subprocess.run([sys.executable, "-B", ROOT / "bench/tts/full_rtt.py", "one"], check=False, capture_output=True, text=True)
        self.assertEqual((result.returncode, result.stdout), (2, ""))

    def test_patch(self):
        """The same change in the source code: two lines, and each one only loses its "/2"."""
        lines = (ROOT / "bench/tts/full-rtt.patch").read_text(encoding="utf-8").splitlines()
        before = [line[1:] for line in lines if line.startswith("-\t")]
        after = [line[1:] for line in lines if line.startswith("+\t")]
        self.assertEqual([line.strip() for line in before], ["minScheduleTime = np/2 + QueueDelay"] * 2)
        self.assertEqual(after, [line.replace("np/2", "np") for line in before])


class Scripts(unittest.TestCase):
    """tts.sh, and the new check of bench.sh."""

    def setUp(self):
        self.root = pathlib.Path(self.enterContext(tempfile.TemporaryDirectory()))
        for folder in ("bench/tts", "bench/chirpstack", "bin"):
            (self.root / folder).mkdir(parents=True)
        for name in ("tts.sh", "bench.sh"):
            text = (ROOT / "bench" / name).read_text(encoding="utf-8")
            # With the real socket, the script would find the real docker before the false one.
            self.assertGreaterEqual(text.count("/run/dls-docker.sock"), 1)
            (self.root / "bench" / name).write_text(text.replace("/run/dls-docker.sock", f"{self.root}/no.sock"), encoding="utf-8")
        shutil.copy(ROOT / "bench/tts/full_rtt.py", self.root / "bench/tts")
        (self.root / "program").write_bytes(official_program())
        self.copy = self.root / "bench/tts/.build/ttn-lw-stack-full-rtt"
        for name, text in (("docker", DOCKER), ("ip", IP), ("curl", CURL)):
            path = self.root / "bin" / name
            path.write_text(text, encoding="utf-8")
            path.chmod(0o755)
        (self.root / "answer").write_text(json.dumps({"id": "ABC", "key": SECRET, "name": "bench"}, indent=2), encoding="ascii")
        self.env = self.root / "bench/tts/.env"
        self.key = self.root / "bench/tts/.api_key"

    def script(self, name, *arguments, code=0):
        environment = {"PATH": f"{self.root}/bin:/usr/bin:/bin", "FAKE": str(self.root), "DOCKER_HOST": "unix:///no-engine.sock"}
        result = subprocess.run(["bash", self.root / "bench" / name, *arguments], check=False, capture_output=True, text=True,
                                env=environment, stdin=subprocess.DEVNULL)  # fmt: skip
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        self.assertNotIn(SECRET, result.stdout + result.stderr)
        return result.stdout + result.stderr

    def calls(self):
        path = self.root / "calls"
        text = path.read_text(encoding="utf-8") if path.exists() else ""
        path.unlink(missing_ok=True)
        return [call.split("\n") for call in text.split("\n--\n") if call]

    def commands(self):
        """The calls of docker compose, without the options of the project."""
        found = []
        for call in self.calls():
            if call[0] == "compose":
                self.assertEqual(call[1:5], ["--project-directory", f"{self.root}/bench/tts", "--env-file", str(self.env)])
                found.append(call[5:])
        return found

    def test_first_start(self):
        output = self.script("tts.sh", "up")
        commands = self.commands()
        run = ["run", "--rm", "-T", "stack", "is-db"]
        self.assertEqual(commands[0], [*run, "migrate"])
        self.assertEqual(commands[1][:-1], [*run, "create-admin-user", "--id", "admin", "--email", "admin@localhost.test", "--password"])
        self.assertEqual(commands[2], [*run, "create-user-api-key", "--user-id", "admin", "--name", "bench"])
        self.assertEqual(commands[3:], [["up", "-d"]])
        password = commands[1][-1]
        self.assertGreaterEqual(len(password), 32)
        self.assertNotIn(password, output)
        self.assertEqual(self.key.read_text(encoding="ascii"), SECRET + "\n")
        for path in (self.env, self.key):
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        self.assertIn("http://10.10.4.10:1885/api/v3/auth_info", (self.root / "curl").read_text(encoding="ascii"))
        # Nothing of the secrets in another file.
        others = [path for path in (self.root / "bench").rglob("*") if path.is_file() and path != self.key]
        for path in others:
            self.assertNotIn(SECRET, path.read_text(encoding="utf-8"))

    def test_secrets(self):
        output = self.script("tts.sh", "up")
        values = dict(re.findall(r"^(\w+)=(.*)$", self.env.read_text(encoding="ascii"), re.MULTILINE))
        self.assertEqual({name: len(value) for name, value in values.items()}, {
            "DLS_SERVER_IP": 9, "TTS_CLUSTER_KEY": 64, "TTS_COOKIE_BLOCK_KEY": 64, "TTS_COOKIE_HASH_KEY": 128})  # fmt: skip
        self.assertEqual(len(set(values.values())), 4)
        for name, value in values.items():
            if name.startswith("TTS_"):
                self.assertRegex(value, "^[0-9a-f]+$")
                self.assertNotIn(value, output)

    def test_second_start(self):
        """The database, the secrets and the key stay."""
        self.script("tts.sh", "up")
        before = self.env.read_bytes(), self.key.read_bytes()
        self.calls()
        self.script("tts.sh", "up")
        self.assertEqual(self.commands(), [["up", "-d"]])
        self.assertEqual((self.env.read_bytes(), self.key.read_bytes()), before)

    def test_first_start_that_fails(self):
        """Without a key, the next start prepares the database again."""
        (self.root / "migrate-fails").touch()
        self.assertIn("no database", self.script("tts.sh", "up", code=1))
        self.assertEqual(len(self.commands()), 1)
        self.assertFalse(self.key.exists())
        (self.root / "migrate-fails").unlink()
        self.script("tts.sh", "up")
        self.assertEqual(len(self.commands()), 4)

    def test_answer_that_is_not_a_key(self):
        """The answer can contain a secret in another form: the message does not show it."""
        for answer in ("", "{}", '{"key": ""}', '{"key": "PRIVATE with spaces"}', '["PRIVATE"]', "PRIVATE", '{"token": "PRIVATE"}'):
            with self.subTest(answer=answer):
                (self.root / "answer").write_text(answer, encoding="ascii")
                self.assertNotIn("PRIVATE", self.script("tts.sh", "up", code=1))
                self.assertFalse(self.key.exists())

    def test_one_server_at_a_time(self):
        """Both use UDP 1700 on the same address. An engine that does not answer is not a free port."""
        for script, other, name in (("tts.sh", "dls", "bench.sh down"), ("bench.sh", "dls-tts", "tts.sh down")):
            (self.root / "runs").write_text(other, encoding="ascii")
            self.assertIn(name, self.script(script, "up", code=1))
            self.assertEqual([call for call in self.calls() if call[0] == "compose"], [])
            (self.root / "engine-fails").touch()
            self.script(script, "up", code=1)
            self.assertEqual([call for call in self.calls() if call[0] == "compose"], [])
            (self.root / "engine-fails").unlink()
        for script, own in (("tts.sh", "dls-tts"), ("bench.sh", "dls")):  # its own containers are not a problem
            (self.root / "runs").write_text(own, encoding="ascii")
            self.script(script, "up")

    def test_no_bench_network(self):
        (self.root / "bin/ip").write_text("#!/bin/bash\necho '3: srv0 inet 110.10.2.2/24 scope global'\n", encoding="ascii")
        self.assertIn("netns.sh up", self.script("tts.sh", "up", code=1))
        self.assertEqual(self.calls(), [])

    def test_many_addresses(self):
        """The address is the first one of a long list: the check does not stop the program ip before its end."""
        (self.root / "bin/ip").write_text(IP + "seq -f '%.0f: x inet 10.99.0.1/24 scope global' 30000\n", encoding="ascii")
        for script in ("tts.sh", "bench.sh"):
            self.script(script, "up")

    def test_down_and_reset(self):
        """A campaign calls down before the first start: there is nothing to stop, and this is not an error."""
        self.script("tts.sh", "down")
        self.assertEqual(self.calls(), [])
        self.script("tts.sh", "reset", code=1)
        self.script("tts.sh", "up")
        self.calls()
        self.script("tts.sh", "down")
        self.assertEqual(self.commands(), [["down"]])
        self.assertTrue(self.key.exists())
        self.script("tts.sh", "reset")
        self.assertEqual(self.commands(), [["down", "--volumes"]])
        self.assertFalse(self.key.exists())

    def test_status_and_versions(self):
        self.script("tts.sh", "status", code=1)
        self.script("tts.sh", "up")
        self.calls()
        self.script("tts.sh", "status")
        self.assertEqual(self.commands(), [["ps"]])
        self.assertEqual(self.script("tts.sh", "versions"), "a:1 a@sha256:11\nb:1@sha256:22 a@sha256:11\n")

    def files(self):
        return [part for name in ("docker-compose.yml", "full-rtt.yml") for part in ("-f", f"{self.root}/bench/tts/{name}")]

    def test_full_rtt(self):
        """The first start reads the program out of the image and changes it. The next one takes the same copy."""
        self.script("tts.sh", "up")  # the secrets and the database
        self.script("tts.sh", "down")
        self.calls()
        self.script("tts.sh", "up-full-rtt")
        read = ["run", "--rm", "--no-deps", "-T", "--entrypoint", "cat", "stack", "/bin/ttn-lw-stack"]
        self.assertEqual(self.commands(), [read, [*self.files(), "up", "-d"]])
        self.assertEqual(len(self.copy.read_bytes()), len(official_program()))
        self.assertNotEqual(self.copy.read_bytes(), official_program())
        self.assertEqual([path.name for path in self.copy.parent.iterdir()], [self.copy.name])  # not the official program
        self.script("tts.sh", "down")
        self.calls()
        self.script("tts.sh", "up-full-rtt")
        self.assertEqual(self.commands(), [[*self.files(), "up", "-d"]])

    def test_full_rtt_is_the_first_start(self):
        """The official program prepares the database."""
        self.script("tts.sh", "up-full-rtt")
        commands = self.commands()
        self.assertEqual([command[4] for command in commands[:3]], ["is-db"] * 3)
        self.assertEqual(commands[3][-1], "/bin/ttn-lw-stack")
        self.assertEqual(commands[4:], [[*self.files(), "up", "-d"]])
        self.assertTrue(self.key.exists())

    def test_full_rtt_of_another_version(self):
        """No start, and nothing stays that the next start could take."""
        for content in (b"", b"another version", official_program(2, 1)):
            (self.root / "program").write_bytes(content)
            self.assertIn("another version", self.script("tts.sh", "up-full-rtt", code=1))
            self.assertFalse(self.copy.exists())
            self.assertNotIn([*self.files(), "up", "-d"], self.commands())

    def test_one_variant_at_a_time(self):
        """compose would replace the container of the other variant in silence."""
        (self.root / "runs").write_text("dls-tts", encoding="ascii")
        self.script("tts.sh", "up")
        self.calls()
        self.assertIn("tts.sh down", self.script("tts.sh", "up-full-rtt", code=1))
        self.assertEqual(self.commands(), [])
        (self.root / "runs-full-rtt").touch()
        self.assertIn("tts.sh down", self.script("tts.sh", "up", code=1))
        self.assertEqual(self.commands(), [])
        self.script("tts.sh", "up-full-rtt")  # its own containers are not a problem

    def test_versions_of_the_copy(self):
        """RUN.json keeps these lines: the copy is there only if it runs."""
        self.script("tts.sh", "up-full-rtt")
        images = "a:1 a@sha256:11\nb:1@sha256:22 a@sha256:11\n"
        self.assertEqual(self.script("tts.sh", "versions"), images)
        (self.root / "runs").write_text("dls-tts", encoding="ascii")
        self.assertEqual(self.script("tts.sh", "versions"), images)
        (self.root / "runs-full-rtt").touch()
        digest = hashlib.sha256(self.copy.read_bytes()).hexdigest()
        self.assertEqual(self.script("tts.sh", "versions"), f"{images}ttn-lw-stack-full-rtt sha256:{digest}\n")

    def test_second_compose_file(self):
        """Only the program changes, read-only, and the label that the script looks for."""
        text = (ROOT / "bench/tts/full-rtt.yml").read_text(encoding="utf-8")
        content = "\n".join(line for line in text.splitlines() if line and not line.lstrip().startswith("#"))
        self.assertEqual(content, """services:
  stack:
    entrypoint: ["/bin/ttn-lw-stack", "-c", "/config/stack.yml"]
    volumes:
      - ./.build/ttn-lw-stack-full-rtt:/bin/ttn-lw-stack:ro
    labels:
      dls.variant: full-rtt""")

    def test_usage(self):
        for arguments in ((), ("up", "x")):
            self.assertIn("Usage: bench/tts.sh", self.script("tts.sh", *arguments, code=2))
        self.script("tts.sh", "start", code=1)

    def test_compose_file(self):
        """No automatic restart, the port only on the address of the bench, and no secret in the file."""
        text = (ROOT / "bench/tts/docker-compose.yml").read_text(encoding="utf-8")
        self.assertRegex(text, r"\nname: dls-tts\n")
        self.assertEqual(text.count("image:"), text.count('restart: "no"'))
        self.assertEqual(re.findall(r"\n    ports:\n((?:      - .*\n)+)", text), ['      - "${DLS_SERVER_IP:?run bench/tts.sh up}:1700:1700/udp"\n'])
        self.assertRegex(text, r"image: thethingsnetwork/lorawan-stack:3\.37\.0@sha256:[0-9a-f]{64}\n")
        for name in ("TTS_CLUSTER_KEY", "TTS_COOKIE_BLOCK_KEY", "TTS_COOKIE_HASH_KEY"):
            self.assertEqual(text.count(f"${{{name}:?"), 1)


def program():
    return module_of("provision_tts", "bench/tts/provision.py")


class Handler(http.server.BaseHTTPRequestHandler):
    def answer(self):
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or "null")
        self.server.requests.append((self.command, self.path, body))
        self.server.keys.add(self.headers["Authorization"])
        code, content = self.server.reply(self.command, self.path, body)
        data = json.dumps(content).encode()
        self.send_response(code)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    do_GET = do_POST = do_PUT = do_DELETE = answer

    def log_message(self, *_):
        pass


class SecondProvision(unittest.TestCase):
    """bench/tts/provision.py with a server that keeps the requests."""

    def setUp(self):
        self.folder = pathlib.Path(self.enterContext(tempfile.TemporaryDirectory()))
        (self.folder / "key").write_text(SECRET + "\n", encoding="ascii")
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.addCleanup(self.server.server_close)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.shutdown)
        self.server.requests, self.server.keys = [], set()
        self.server.reply = lambda method, path, body: (200, {})

    def provision(self, *options, code=0):
        self.server.requests.clear()
        output = io.StringIO()
        sys.argv = ["provision.py", "--server", f"http://127.0.0.1:{self.server.server_port}", "--api-key-file", str(self.folder / "key"),
                    "--devices-file", str(self.folder / "devices.csv"), *options]  # fmt: skip
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
            self.assertEqual(program().main(), code, output.getvalue())
        self.assertNotIn(SECRET, output.getvalue())
        return output.getvalue()

    def table(self):
        with (self.folder / "devices.csv").open(newline="", encoding="ascii") as handle:
            return list(csv.DictReader(handle))

    def test_gateway(self):
        self.provision("--gateway-eui", "d15c00000000010a", "--devices", "1")
        self.assertEqual(self.server.keys, {f"Bearer {SECRET}"})
        method, path, body = self.server.requests[0]
        self.assertEqual((method, path), ("POST", "/api/v3/users/admin/gateways"))
        gateway = body["gateway"]
        self.assertEqual(gateway["ids"], {"gateway_id": "dls-d15c00000000010a", "eui": "d15c00000000010a"})
        self.assertEqual(gateway["frequency_plan_id"], "EU_863_870_TTN")
        self.assertIs(gateway["enforce_duty_cycle"], False)  # the bench does not apply the legal limit, as with ChirpStack
        self.assertEqual(gateway["schedule_anytime_delay"], "0s")

    def test_devices(self):
        """Each device: made, its old session deleted (404 the first time), then the new session in the two servers."""
        self.server.reply = lambda method, path, body: (404, {"message": "not found"}) if method == "DELETE" else (200, {})
        output = self.provision("--rx1-delay", "5", "--devices", "8")
        table = self.table()
        self.assertEqual(stat.S_IMODE((self.folder / "devices.csv").stat().st_mode), 0o600)
        self.assertEqual([row["dev_addr"] for row in table], [f"00d1500{index}" for index in range(8)])
        self.assertEqual(self.server.requests[1][1], "/api/v3/users/admin/applications")
        self.assertEqual(len(self.server.requests), 2 + 4 * 8)
        for index, row in enumerate(table):
            self.assertNotIn(row["nwk_s_key"], output)
            create, delete, network, application = self.server.requests[2 + 4 * index:][:4]
            name = f"dls-{row['dev_addr']}"
            self.assertEqual([request[:2] for request in (create, delete, network, application)], [
                ("POST", "/api/v3/applications/downlinkscope/devices"),
                ("DELETE", f"/api/v3/ns/applications/downlinkscope/devices/{name}"),
                ("PUT", f"/api/v3/ns/applications/downlinkscope/devices/{name}"),
                ("PUT", f"/api/v3/as/applications/downlinkscope/devices/{name}"),
            ])  # fmt: skip
            device, mask = network[2]["end_device"], network[2]["field_mask"]["paths"]
            self.assertEqual(device["session"], {"dev_addr": row["dev_addr"].upper(),
                                                 "keys": {"f_nwk_s_int_key": {"key": row["nwk_s_key"].upper()}}})  # fmt: skip
            self.assertEqual(device["ids"]["dev_eui"], row["dev_eui"].upper())
            keys = application[2]["end_device"]["session"]["keys"]
            self.assertEqual(keys, {"app_s_key": {"key": row["app_s_key"].upper()}})
            for request in (network, application):  # the server refuses this path
                self.assertNotIn("ids.dev_addr", request[2]["field_mask"]["paths"])
            values = device["mac_settings"]
            self.assertEqual(set(mask) & {f"mac_settings.{name}" for name in values}, {f"mac_settings.{name}" for name in values})

    def test_mac_settings(self):
        """No object around a value. The real values are the wanted ones, so the server has no MAC command to send."""
        self.provision("--rx1-delay", "5", "--devices", "1")
        values = self.server.requests[4][2]["end_device"]["mac_settings"]
        self.assertEqual((values["rx1_delay"], values["rx2_data_rate_index"], values["rx2_frequency"]), ("RX_DELAY_5", "DATA_RATE_3", "869525000"))
        for name, value in values.items():
            if name.startswith("desired_"):
                self.assertEqual(value, values[name.removeprefix("desired_")])
        self.assertIs(values["resets_f_cnt"], True)
        self.assertEqual(sorted(values["factory_preset_frequencies"]), [str(867_100_000 + 200_000 * index) for index in range(8)])
        self.assertEqual((values["status_time_periodicity"], values["status_count_periodicity"], values["adr"]), ("0s", 0, {"disabled": {}}))

    def test_again(self):
        """The objects exist (409), and the keys of the table stay."""
        self.provision("--devices", "2")
        before = self.table()
        self.server.reply = lambda method, path, body: (409, {"message": "exists"}) if method == "POST" else (200, {})
        self.provision("--devices", "3")
        self.assertEqual(self.table()[:2], before)
        self.provision("--devices", "1")  # fewer devices: the table keeps the others
        self.assertEqual(len(self.table()), 3)
        self.assertEqual(len(self.server.requests), 2 + 4)

    def test_error_without_a_secret(self):
        """The text of the server can repeat a value of the request."""

        def reply(method, path, body):
            text = json.dumps(body)
            return (400, {"message": f"wrong: {text} {SECRET}"}) if method == "PUT" else (200, {})

        self.server.reply = reply
        output = self.provision("--devices", "1", code=1)
        self.assertIn("PUT /ns/applications/downlinkscope/devices/dls-00d15000: 400", output)
        row = self.table()[0]
        for value in (row["nwk_s_key"], row["app_s_key"]):
            self.assertNotIn(value.upper(), output.upper())

    def test_other_errors(self):
        self.server.reply = lambda method, path, body: (403, {"message": "no rights"})
        self.assertIn("403 no rights", self.provision(code=1))
        self.server.reply = lambda method, path, body: (500, ["no object"])
        self.assertIn("500", self.provision(code=1))
        (self.folder / "key").unlink()
        self.assertIn("tts.sh up", self.provision(code=1))
        self.assertEqual(self.server.requests, [])
        for options in (("--gateway-eui", "123"), ("--gateway-eui", "D15C00000000010G"), ("--rx1-delay", "16"), ("--devices", "0")):
            with self.assertRaises(SystemExit):
                self.provision(*options)

    def test_no_server(self):
        (self.folder / "key").write_text(SECRET, encoding="ascii")
        self.server.server_close()
        self.assertIn("error", self.provision(code=1))


class SecondLists(unittest.TestCase):
    def values(self, name, *columns):
        runs = plan.plan(plan.CAMPAIGNS[name])
        return len(runs), {tuple(run[column] for column in columns) for run in runs}

    def test_lists(self):
        delays = {*range(0, 1001, 50), 225, 275, 475, 525, 575, 725, 775}
        columns = ("delay_ms", "server", "rx2_sf", "uplinks", "rx1_delay_s")
        self.assertEqual(self.values("e17", *columns), (140, {(delay, "tts", 9, 55, 1) for delay in delays}))
        self.assertEqual(self.values("e0-tts", *columns), (6, {(0, "tts", 9, 55, 1), (100, "tts", 9, 55, 1)}))
        slower = {(delay, "tts-full-rtt", 9, 55, 1) for delay in (200, 250, 300, 350, 400, 450, 500, 600, 700)}
        self.assertEqual(self.values("e19", *columns), (45, slower))
        self.assertEqual(self.values("pilot5", *columns), (1, {(350, "tts-full-rtt", 9, 55, 1)}))
        self.assertEqual(self.values("pilot3", *columns), (3, {(350, "tts", 9, 55, 1), (650, "tts", 9, 55, 1), (350, "tts", 9, 55, 5)}))

    def test_column(self):
        """The last one. The older lists do not have it, and their runs are runs of ChirpStack."""
        self.assertEqual(plan.FIELDS[-1], "server")
        for name in plan.CAMPAIGNS:
            servers = {plan.complete(run)["server"] for run in validate.read_csv(ROOT / f"bench/campaigns/{name}.csv")}
            expected = {"tts-full-rtt"} if name in ("pilot5", "e19") else {"tts"} if name in ("e0-tts", "pilot3", "e17") else {""}
            self.assertEqual(servers, expected, name)

    def test_names(self):
        """A run is also a folder. Only the sign of a number becomes a letter."""
        self.assertEqual(plan.plan(plan.CAMPAIGNS["pilot5"])[0]["run"], "d350-l0-R1-n8-s9-ktts-full-rtt-01")
        self.assertEqual([plan.name_part(value) for value in ("-1,8", "100,1", "tts", 32.5)], ["m1x8", "100x1", "tts", "32"])

    def test_two_servers_in_one_list(self):
        for servers in (["", "tts"], ["tts", "tts-full-rtt"]):
            with self.assertRaisesRegex(ValueError, "one server"):
                plan.plan(plan.CAMPAIGNS["e0-tts"] | {"server": servers})


class SecondNight(unittest.TestCase):
    """The real main() of campaign.py with a list of this server. Each command is only written."""

    PROVISION = "provision {} R{}"

    def setUp(self):
        self.root = pathlib.Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.done, self.reasons, self.during = [], [], lambda: None
        (self.root / "bench/campaigns").mkdir(parents=True)
        (self.root / "results").mkdir()
        self.runs = [run | {"uplinks": 55} for run in plan.plan(plan.CAMPAIGNS["pilot3"])]
        self.write()
        self.note = self.root / "results/server.json"
        self.note.write_text(json.dumps(settings.DEFAULTS), encoding="ascii")
        self.enterContext(mock.patch.multiple(campaign, ROOT=self.root, measure=self.measure, check=self.check))
        self.enterContext(mock.patch.object(settings, "run_step", self.step))
        for number in (signal.SIGTERM, signal.SIGHUP):
            self.addCleanup(signal.signal, number, signal.signal(number, signal.SIG_DFL))

    def write(self):
        with (self.root / "bench/campaigns/night.csv").open("w", newline="", encoding="ascii") as handle:
            writer = csv.DictWriter(handle, plan.FIELDS, lineterminator="\n")
            writer.writeheader()
            writer.writerows(self.runs)

    def step(self, step, _):
        variables, command = step
        if command[0] in ("bench/bench.sh", "bench/tts.sh"):
            self.done.append(" ".join(command).removeprefix("bench/"))
            if command == ["bench/bench.sh", "up"]:
                self.assertEqual(variables, {"DLS_REGION_RX1_DELAY": "1", "DLS_DEDUP_DELAY": "200ms", "DLS_RX_WINDOW": "0"})
        elif command[:2] == ["bench/run.sh", "warm-up"]:
            self.done.append(f"warm-up R{command[2]} {command[3]} {command[4]}")
        else:
            self.assertEqual(command[1], "bench/tts/provision.py")
            options = dict(zip(command[2::2], command[3::2], strict=True))
            self.assertEqual(options.pop("--devices"), "8")
            self.done.append(self.PROVISION.format(options.pop("--gateway-eui"), options.pop("--rx1-delay")))
            self.assertEqual(options, {})

    def measure(self, run, folder):
        self.done.append(f"measure {run['gateway_eui']}")
        self.assertNotIn("first_f_cnt", run)
        self.during()

    def check(self, run, folder, tries):
        line = {"run": run["run"], "delay_ms": run["delay_ms"], "date": "x", "p_50_ms": "458.000"}
        return line, [self.reasons.pop(0)] if self.reasons else []

    def main(self, *arguments):
        with mock.patch.object(sys, "argv", ["campaign.py", "night", *arguments]), contextlib.redirect_stdout(io.StringIO()), \
                contextlib.redirect_stderr(io.StringIO()) as self.errors:
            return campaign.main()

    def start(self, delay):
        return ["tts.sh down", "bench.sh down", "tts.sh up", f"provision d15c000000000101 R{delay}", f"warm-up R{delay} 0 d15c000000000101"]

    END = ["tts.sh down", "bench.sh up"]

    def test_order(self):
        """A new server, one warm-up, and a new gateway for each attempt: the server keeps the round trips of a gateway."""
        self.assertEqual(self.main(), 0)
        expected = self.start(self.runs[0]["rx1_delay_s"])
        for number, run in enumerate(self.runs, 0x0102):
            expected += [f"provision d15c00000000{number:04x} R{run['rx1_delay_s']}", f"measure d15c00000000{number:04x}"]
        self.assertEqual(self.done, expected + self.END)
        self.assertNotEqual(json.loads(self.note.read_text(encoding="ascii")), settings.DEFAULTS)  # not known for the next campaign

    def test_variant(self):
        """The server without the division by two. All the other steps are the same."""
        self.runs = [run | {"server": "tts-full-rtt"} for run in self.runs]
        self.write()
        self.assertEqual(self.main("1"), 0)
        delay = self.runs[0]["rx1_delay_s"]
        start = [text.replace("tts.sh up", "tts.sh up-full-rtt") for text in self.start(delay)]
        self.assertEqual(self.done, [*start, f"provision d15c000000000102 R{delay}", "measure d15c000000000102", *self.END])

    def test_second_attempt(self):
        self.reasons = ["1 open uplinks"]
        self.assertEqual(self.main("1"), 0)
        delay = self.runs[0]["rx1_delay_s"]
        attempts = [f"{name} d15c00000000{number}{end}" for number in ("0102", "0103") for name, end in (("provision", f" R{delay}"), ("measure", ""))]
        self.assertEqual(self.done, self.start(delay) + attempts + self.END)

    def test_wrong_setting(self):
        """Then the next attempt starts the server again."""
        self.reasons = ["setting: median of p: 600 ms, expected 390 to 530 ms"]
        self.assertEqual(self.main("1"), 0)
        delay = self.runs[0]["rx1_delay_s"]
        attempt = [f"provision d15c000000000102 R{delay}", "measure d15c000000000102"]
        self.assertEqual(self.done, (self.start(delay) + attempt) * 2 + self.END)

    def test_stop(self):
        self.during = lambda: os.kill(os.getpid(), signal.SIGTERM)
        with self.assertRaises(KeyboardInterrupt):
            self.main()
        self.assertEqual(self.done[-2:], self.END)

    def test_start_that_fails(self):
        """ChirpStack comes back also then."""
        def fail(step, log):
            self.step(step, log)
            if self.done[-1] == "tts.sh up":
                raise subprocess.CalledProcessError(1, step[1])

        with mock.patch.object(settings, "run_step", fail):
            self.assertEqual(self.main("1"), 1)
        self.assertEqual(self.done, self.start(1)[:3] * 3 + self.END)

    def test_lists_that_are_wrong(self):
        for changes, text in (({"server": ""}, "one server"), ({"server": "moon"}, "one server")):
            before = self.runs[1]
            self.runs[1] = before | changes
            self.write()
            self.assertEqual(self.main(), 2)
            self.assertIn(text, self.errors.getvalue())
            self.runs[1] = before
        self.runs = [run | {"server": "moon"} for run in self.runs]
        self.write()
        self.assertEqual(self.main(), 2)
        self.assertIn("moon", self.errors.getvalue())
        self.assertEqual(self.done, [])

    def test_setting_that_this_server_does_not_have(self):
        """Its RX2 is always at SF9, and no program changes its other settings."""
        for changes in ({"rx2_sf": 12}, {"dedup_ms": 50}, {"rx_window": 2}, {"second_delay_ms": 100}, {"fcnt_check": 1}, {"bridge": "gateway"}):
            self.runs = [run | changes for run in self.runs]
            self.write()
            self.assertEqual(self.main(), 2, changes)
        self.assertEqual(self.done, [])


class SecondOptions(unittest.TestCase):
    """What run.sh gives to the simulator."""

    def options(self, code=0, **changes):
        run = plan.complete(dict.fromkeys(plan.FIELDS[:8], "1")) | {"server": "tts", "gateway_eui": "d15c000000000102"} | changes
        command = ["bash", ROOT / "bench/run.sh", "options", campaign.settings_text(run)]
        result = subprocess.run(command, check=False, capture_output=True, text=True)
        self.assertEqual(result.returncode, code, result.stderr)
        return result.stdout.splitlines()[-1] if code == 0 else result.stderr

    def test_options(self):
        """The complete line: the path of this folder can have a space."""
        for server in ("tts", "tts-full-rtt"):
            expected = f"gateway: --devices-file {ROOT}/bench/tts/devices.csv --gateway-eui d15c000000000102"
            self.assertEqual(self.options(server=server), expected)

    def test_errors(self):
        for server in ("moon", "tts-", "tts-full-rtt2"):
            self.assertIn("server", self.options(1, server=server))
        for eui in ("", "x", "d15c000000000102 --count 3"):
            self.assertIn("EUI", self.options(1, gateway_eui=eui))
        self.assertIn("second server", self.options(1, second_delay_ms="100"))


class SecondSettings(unittest.TestCase):
    """The settings that a run of this server shows: (R, SF7) or (R + 1 s, SF9), one order for each uplink, and p."""

    RUN = plan.complete(dict.fromkeys(plan.FIELDS[:8], "1")) | {"server": "tts", "rx2_sf": "9"}

    def packets(self, *orders):
        """orders: for each uplink, its orders (delay in s, spreading factor)."""
        found = []
        for number, group in enumerate(orders):
            tmst = 5_000_000 * number + 7
            fields = {"addr": f"00d1500{number % 8}", "tmst": str(tmst)}
            found.append({"type": "PUSH_DATA", "gateway": "a", "fields": fields})
            for delay, factor in group:
                found.append({"type": "PULL_RESP", "gateway": "a", "fields": fields | {"tmst": str(tmst + delay * 10**6), "datr": f"SF{factor}BW125"}})
        return found

    def wrong(self, *orders, p="458.000", **changes):
        found = settings.wrong_settings(self.RUN | changes, self.packets(*orders), [], p)
        return [re.match(r"setting: ([a-zA-Z0-9 ]+)", reason)[1] for reason in found]

    RX1, RX2 = [(1, 7)], [(2, 9)]

    def test_good(self):
        for orders in ([self.RX1] * 3, [self.RX2] * 3, [self.RX1, self.RX2, []]):  # RX2 alone is normal here
            self.assertEqual(self.wrong(*orders), [])
        self.assertEqual(self.wrong([(5, 7)], [(6, 9)], rx1_delay_s="5"), [])
        self.assertEqual(self.wrong(self.RX2, self.RX2, server="tts-full-rtt"), [])
        self.assertEqual(self.wrong(self.RX1, p="341.000", server="tts-full-rtt"), ["median of p"])

    def test_wrong(self):
        self.assertEqual(self.wrong([(2, 12)]), ["orders of the capture"])
        self.assertEqual(self.wrong([(5, 7)]), ["orders of the capture"])
        self.assertEqual(self.wrong([]), ["orders of the capture"])
        self.assertEqual(self.wrong(self.RX1, [(1, 7), (2, 9)]), ["uplinks with two orders or more"])
        self.assertEqual(self.wrong(self.RX1, [(1, 7), (1, 7)]), ["uplinks with two orders or more"])
        for p, is_good in (("389.9", False), ("390", True), ("530", True), ("530.1", False), ("", False)):
            self.assertEqual(self.wrong(self.RX1, p=p), [] if is_good else ["median of p"], p)


class SecondRun(unittest.TestCase):
    """campaign.check() on stored runs of ChirpStack, with the name of the other server: there is no file of the events."""

    def result(self, name, **changes):
        folder = pathlib.Path(self.enterContext(tempfile.TemporaryDirectory()))
        for path in (ROOT / "data/validation").glob(f"{name}.*"):
            if path.suffixes[0] != ".events":
                shutil.copy(path, folder)
        env = json.loads((folder / f"{name}.json").read_text(encoding="utf-8"))
        run = plan.complete({field: str(env.get(field, "1")) for field in plan.FIELDS[:8]}) | {
            "run": name, "server": "tts", "rx2_sf": "9", "devices": "8", "gateway_eui": "d15c000000000102"} | changes  # fmt: skip
        env |= json.loads(campaign.settings_text(run))
        (folder / f"{name}.json").write_text(json.dumps(env), encoding="utf-8")
        self.tool = validate.read_csv(folder / f"{name}.tool.csv")
        return campaign.check(run, folder, 1)

    def test_two_sources(self):
        """At 0 ms, each uplink has one order for RX1, as with the other server. Only p is that of ChirpStack."""
        line, reasons = self.result("d0-l0")
        self.assertEqual(len(reasons), 1, reasons)
        self.assertRegex(reasons[0], r"^setting: median of p: 3\d\d\.\d+ ms, expected 390 to 530 ms$")
        self.assertEqual((line["seen_mqtt"], line["p_window"], line["RX1"], line["p2_50_ms"]), ("none", 0, len(self.tool), ""))
        self.assertEqual(list(line), campaign.FIELDS)

    def test_variant(self):
        """The same checks, and its name is in runs.csv."""
        line, reasons = self.result("d0-l0", server="tts-full-rtt")
        self.assertEqual((line["server"], line["seen_mqtt"], line["p_window"], len(reasons)), ("tts-full-rtt", "none", 0, 1))

    def test_first_uplinks(self):
        """They do not count for p: the server does not know the round trip yet."""
        line, _ = self.result("d0-l0")
        arrivals = sorted(float(row["rx1_arrival_ms"]) for row in self.tool[5:])
        self.assertAlmostEqual(float(line["p_max_ms"]) - float(line["p_min_ms"]), arrivals[-1] - arrivals[0], places=3)
        everything = sorted(float(row["rx1_arrival_ms"]) for row in self.tool)
        self.assertEqual(line["uplinks"], str(len(everything)))

    def test_two_orders(self):
        """At 500 ms, ChirpStack gives a second order after the refusal. The other server never does this."""
        _, reasons = self.result("d500-l0")
        self.assertTrue(any(reason.startswith("setting: uplinks with two orders or more: ") for reason in reasons), reasons)

    def test_gateway_and_tool(self):
        """The comparison with the log of the gateway is still there."""
        with mock.patch.object(validate, "compare_uplinks", return_value=["x"]):
            self.assertTrue(self.result("d0-l0")[1][0].startswith("uplinks: 1 differences"))

    def test_line_of_validate(self):
        """The line says that the third source does not exist."""
        with mock.patch.object(campaign, "check_run", side_effect=validate.check_run) as function:
            self.result("d0-l0")
        base, program = function.call_args.args
        line, differences, _ = validate.check_run(base, program)
        self.assertEqual((line["events"], line["events_missing"], line["differences_events"]), ("none", "none", "none"))
        self.assertEqual(set(differences), {"packets", "uplinks"})


if __name__ == "__main__":
    unittest.main()
