#!/usr/bin/env python3
"""wrong_setting.py - a test on the bench: does a campaign refuse a run with a wrong setting of the server?

The server gets rx_window = 2 (only RX2), and the run needs 0 (RX1, then RX2). The check knows
nothing about this change: it must see it in the capture and in the orders of the server.

Usage: bench/run.sh wrong-setting (it calls this program)
Exit code: 0 the run is refused because of its settings, 1 it is not, 2 an error.
"""

import datetime
import subprocess
import sys

import campaign
import plan
import settings

RUN = plan.settings(plan.NORMAL | {"delay_ms": [100], "uplinks": [10]})[0] | {"run": "d100-wrong", "repetition": 1}
EXPECTED = ("setting: orders of the capture", "setting: orders of the server")


def main() -> int:
    run = {name: str(RUN[name]) for name in plan.FIELDS}
    date = datetime.datetime.now(datetime.UTC).strftime("%Y%m%dT%H%M%SZ")
    folder = campaign.ROOT / "results" / f"{date}-wrong-setting"
    server = settings.Server(campaign.ROOT / "results/server.json")
    try:
        folder.mkdir(parents=True)
        try:
            server.prepare(run | {"rx_window": "2"})
            campaign.measure(run, folder)
        finally:
            server.restore()
        line, found = campaign.check(run, folder, 1)
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as exc:
        print(f"wrong_setting.py: error: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    print(f"capture: {line['seen_capture']}\nserver: {line['seen_mqtt']}")
    print("\n".join(["reasons to refuse the run:", *found]))
    is_refused = all(any(reason.startswith(text) for reason in found) for text in EXPECTED)
    print(f"wrong setting: {'PASS, the run is refused' if is_refused else 'FAIL'} ({folder.relative_to(campaign.ROOT)})")
    return 0 if is_refused else 1


if __name__ == "__main__":
    sys.exit(main())
