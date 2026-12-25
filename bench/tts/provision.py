#!/usr/bin/env python3
"""provision.py - create the DownlinkScope bench objects in The Things Stack (experiment E17).

The script creates, through the HTTP interface of the server:
  - one gateway,
  - one application,
  - N devices (EU868, LoRaWAN 1.0.3, Class A, ABP), each one with a new session.

A new session starts its counters at 0, as each run of the simulator. The MAC settings of the devices are
equal to the wanted ones, so the server has no MAC command to send: each answer to a confirmed uplink is
an ACK alone (12 bytes). The frequency plan has its RX2 at 869.525 MHz with SF9.

The table of the devices has the same columns as bench/devices.csv, and it is another file. The script is
safe to run again: it reuses the objects and the table that exist. No key goes to the screen.

Only the standard library is necessary. The server starts with bench/tts.sh.
"""

import argparse
import csv
import json
import pathlib
import secrets
import sys
import urllib.error
import urllib.request

FOLDER = pathlib.Path(__file__).resolve().parent
APPLICATION = "downlinkscope"
PLAN = "EU_863_870_TTN"
CSV_FIELDS = ["dev_eui", "dev_addr", "nwk_s_key", "app_s_key"]
# The same identifiers as with ChirpStack (bench/provision.py). The keys are others.
DEV_EUI_BASE = 0xD15C00000000A000
DEV_ADDR_BASE = 0x00D15000
MAX_DEVICES = 1000
# The eight frequencies of the plan. With another list, the server adds commands to its answers.
FREQUENCIES = (868100000, 868300000, 868500000, 867100000, 867300000, 867500000, 867700000, 867900000)
RX2_FREQUENCY = 869525000
RX2_DATA_RATE = 3  # SF9


class ApiError(Exception):
    pass


class Api:
    def __init__(self, server: str, key: str) -> None:
        self.server = server
        self.key = key
        self.hidden = {key}  # an error of the server can repeat a value of the request
        # The server is on this computer: never through a proxy.
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def call(self, method: str, path: str, body: dict | None = None, accepted: int | None = None) -> None:
        """accepted: a code of an error that is normal here, for example 409 if the object exists."""
        request = urllib.request.Request(
            f"{self.server}/api/v3{path}",
            method=method,
            data=None if body is None else json.dumps(body).encode(),
            headers={"Authorization": f"Bearer {self.key}", "Content-Type": "application/json"},
        )
        try:
            with self.opener.open(request, timeout=30) as answer:
                answer.read()
        except urllib.error.HTTPError as exc:
            if exc.code == accepted:
                return
            raise ApiError(f"{method} {path}: {exc.code} {self.message(exc.read())}") from None

    def message(self, content: bytes) -> str:
        try:
            text = str(json.loads(content)["message"])
        except (ValueError, KeyError, TypeError):
            return "without a message"
        for value in self.hidden:
            for form in (value, value.upper(), value.lower()):
                text = text.replace(form, "<hidden>")
        return text


def load_or_create_devices(path: pathlib.Path, count: int) -> list[dict]:
    """Read the table, and add new devices if it is too short."""
    rows: list[dict] = []
    if path.exists():
        with path.open(newline="", encoding="ascii") as handle:
            rows = list(csv.DictReader(handle))
        if rows and list(rows[0]) != CSV_FIELDS:
            raise ValueError(f"{path} does not have the columns {CSV_FIELDS}")
    for index in range(len(rows), count):
        rows.append({
            "dev_eui": f"{DEV_EUI_BASE + index:016x}", "dev_addr": f"{DEV_ADDR_BASE + index:08x}",
            "nwk_s_key": secrets.token_hex(16), "app_s_key": secrets.token_hex(16),
        })  # fmt: skip
    path.touch(mode=0o600, exist_ok=True)
    path.chmod(0o600)
    with path.open("w", newline="", encoding="ascii") as handle:
        writer = csv.DictWriter(handle, fieldnames=CSV_FIELDS, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    return rows[:count]


def gateway(eui: str) -> dict:
    """enforce_duty_cycle: the bench does not apply the legal limit of the transmit time (F13)."""
    return {"gateway": {
        "ids": {"gateway_id": f"dls-{eui}", "eui": eui}, "frequency_plan_id": PLAN, "enforce_duty_cycle": False,
        "gateway_server_address": "127.0.0.1", "schedule_anytime_delay": "0s",
    }}  # fmt: skip


def mac_settings(rx1_delay: int) -> dict:
    """The values have no object around them. resets_f_cnt: each run starts at the counter 0."""
    radio = {
        "rx1_delay": f"RX_DELAY_{rx1_delay}",
        "rx1_data_rate_offset": "DATA_RATE_OFFSET_0",
        "rx2_data_rate_index": f"DATA_RATE_{RX2_DATA_RATE}",
        "rx2_frequency": str(RX2_FREQUENCY),
    }
    return {
        "supports_32_bit_f_cnt": True,
        "resets_f_cnt": True,
        **radio,
        **{f"desired_{name}": value for name, value in radio.items()},
        "factory_preset_frequencies": [str(frequency) for frequency in FREQUENCIES],
        # No request of the status and no change of the data rate: both are MAC commands.
        "status_time_periodicity": "0s",
        "status_count_periodicity": 0,
        "adr": {"disabled": {}},
    }


def create_device(api: Api, row: dict, rx1_delay: int) -> None:
    name = f"dls-{row['dev_addr']}"
    address = row["dev_addr"].upper()
    identity = {"device_id": name, "dev_eui": row["dev_eui"].upper(), "application_ids": {"application_id": APPLICATION}}
    servers = {"network_server_address": "127.0.0.1", "application_server_address": "127.0.0.1"}
    path = f"applications/{APPLICATION}/devices"
    api.call("POST", f"/{path}", {"end_device": {"ids": identity, **servers}, "field_mask": {"paths": list(servers)}}, accepted=409)
    api.call("DELETE", f"/ns/{path}/{name}", accepted=404)  # the old session, with its counters

    identity["dev_addr"] = address  # necessary in the object, and refused in the list of the fields
    settings = mac_settings(rx1_delay)
    device = {
        "supports_join": False, "lorawan_version": "MAC_V1_0_3", "lorawan_phy_version": "PHY_V1_0_3_REV_A",
        "frequency_plan_id": PLAN,
    }  # fmt: skip
    session = {"dev_addr": address, "keys": {"f_nwk_s_int_key": {"key": row["nwk_s_key"].upper()}}}
    fields = [*device, "ids.dev_eui", "session.dev_addr", "session.keys.f_nwk_s_int_key.key", *(f"mac_settings.{key}" for key in settings)]
    api.call("PUT", f"/ns/{path}/{name}", {
        "end_device": {"ids": identity, **device, "mac_settings": settings, "session": session}, "field_mask": {"paths": fields},
    })  # fmt: skip
    session = {"dev_addr": address, "keys": {"app_s_key": {"key": row["app_s_key"].upper()}}}
    fields = ["ids.dev_eui", "session.dev_addr", "session.keys.app_s_key.key"]
    api.call("PUT", f"/as/{path}/{name}", {"end_device": {"ids": identity, "session": session}, "field_mask": {"paths": fields}})


def provision(api: Api, eui: str, devices: list[dict], rx1_delay: int) -> None:
    api.hidden |= {row[name] for row in devices for name in ("nwk_s_key", "app_s_key")}
    api.call("POST", "/users/admin/gateways", gateway(eui), accepted=409)
    api.call("POST", "/users/admin/applications", {"application": {"ids": {"application_id": APPLICATION}}}, accepted=409)
    for row in devices:
        create_device(api, row, rx1_delay)


def gateway_eui(text: str) -> str:
    value = text.lower()
    if len(value) != 16 or any(character not in "0123456789abcdef" for character in value):
        raise argparse.ArgumentTypeError("must have 16 hexadecimal characters")
    return value


def main() -> int:
    parser = argparse.ArgumentParser(description="Create the DownlinkScope bench objects in The Things Stack.")
    parser.add_argument("--server", default="http://10.10.4.10:1885", help="address of the server (default: http://10.10.4.10:1885)")
    parser.add_argument("--api-key-file", type=pathlib.Path, default=FOLDER / ".api_key", help="file with the API key")
    parser.add_argument("--devices-file", type=pathlib.Path, default=FOLDER / "devices.csv", help="device table (CSV)")
    parser.add_argument("--gateway-eui", type=gateway_eui, default="d15c000000000001", help="gateway EUI")
    parser.add_argument("--devices", type=int, default=8, help="number of devices (default: 8)")
    parser.add_argument("--rx1-delay", type=int, default=1, help="RX1 delay in seconds, 1 to 15 (default: 1)")
    args = parser.parse_args()
    if not 1 <= args.devices <= MAX_DEVICES:
        parser.error(f"--devices must be from 1 to {MAX_DEVICES}")
    if not 1 <= args.rx1_delay <= 15:
        parser.error("--rx1-delay must be from 1 to 15")
    try:
        api = Api(args.server, args.api_key_file.read_text(encoding="ascii").strip())
        provision(api, args.gateway_eui, load_or_create_devices(args.devices_file, args.devices), args.rx1_delay)
    except FileNotFoundError:
        print(f"error: no API key file {args.api_key_file}. Run 'bench/tts.sh up' first.", file=sys.stderr)
        return 1
    except (ApiError, OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(f"gateway {args.gateway_eui}, {args.devices} devices with new sessions, RX1 delay {args.rx1_delay} s, {PLAN}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
