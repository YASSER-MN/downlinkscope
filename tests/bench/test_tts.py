#!/usr/bin/env python3
"""test_tts.py - tests of the second server (bench/tts.sh, bench/tts/), without a container and without the bench.

The scripts work in a copy of their folder, with a false docker, ip and curl. The provisioning meets a small HTTP
server that keeps each request. Started by test_bench.py.
"""

import contextlib
import csv
import http.server
import importlib.util
import io
import json
import os
import pathlib
import re
import stat
import subprocess
import sys
import tempfile
import threading
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
SECRET = "NNSXS.ABCDEFGHIJKLMNOPQRSTUVWXYZ234567.ABCDEFGHIJKLMNOPQRSTUVWXYZ234567"

# Each call goes to the file calls, one argument on each line, then a line "--".
DOCKER = """#!/bin/bash
printf '%s\\n' "$@" -- >>"${FAKE}/calls"
arguments=" $* "
case "${arguments}" in
*" ps --quiet --filter label=com.docker.compose.project="*)
    [[ ! -e ${FAKE}/engine-fails ]] || exit 1
    [[ ${arguments} != *"project=$(cat "${FAKE}/runs" 2>/dev/null) "* ]] || echo 0123456789ab ;;
*" is-db migrate "*) [[ ! -e ${FAKE}/migrate-fails ]] || { echo "no database" >&2; exit 1; } ;;
*" create-user-api-key "*) echo "a line of the log" >&2; cat "${FAKE}/answer" ;;
*" config --images "*) printf 'b:1@sha256:22\\na:1\\n' ;;
*" image inspect "*) echo "a@sha256:11" ;;
*" cp "*) exit 1 ;;
esac
"""
IP = "#!/bin/bash\necho '3: srv0 inet 10.10.2.2/24 scope global'\n"
CURL = "#!/bin/bash\nprintf '%s\\n' \"$@\" >>\"${FAKE}/curl\"\necho 200\n"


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
    specification = importlib.util.spec_from_file_location("provision_tts", ROOT / "bench/tts/provision.py")
    module = importlib.util.module_from_spec(specification)
    specification.loader.exec_module(module)
    return module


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


if __name__ == "__main__":
    unittest.main()
