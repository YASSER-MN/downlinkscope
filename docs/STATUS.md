# Project status

Last update: 26 November 2026.

## State

| Part | State | Evidence |
|---|---|---|
| Build, unit tests, sanitizers, lint, CI | done | CI green on commit `f531885` |
| `tmst` counter arithmetic | done | 5 unit tests |
| Bench network (namespaces, `netem`) | done, validated on the bench host | `docs/JOURNAL.md`, entry 2026-11-26 |
| ChirpStack v4 in Docker | done, validated on the bench host | cold start `ready` at the first attempt |
| Semtech UDP path through the bench network | done, validated on the bench host | `probe.py`: `PULL_ACK` and `PUSH_ACK` received |
| Provisioning (application, profile, gateway, devices) | done, validated on the bench host | first run creates, second run reuses |
| Gateway and device simulator (`dls-sim`) | not started | |
| DownlinkScope decoder, linker, classifier | not started | |
| Experiments and report | not started | |

Work on the code is paused from 27 November to 4 December 2026 (exam
period). It starts again on 5 December 2026.

## Next milestone: J1

One simulated device sends one confirmed uplink through the simulated
gateway. The exit criterion has four parts, all on the bench host:

1. ChirpStack accepts the uplink (valid MIC, valid frame counter).
2. ChirpStack sends a `PULL_RESP` that contains the ACK.
3. The simulated gateway answers with `TX_ACK`.
4. ChirpStack records the downlink as transmitted.

Two packet captures are then stored as reference files: one with no added
delay (ACK in RX1) and one with a delay that moves the ACK to RX2.

Planned increments:

| # | Increment | Content |
|---|---|---|
| 1 | Semtech UDP codec | build `PUSH_DATA`, `PULL_DATA`, `TX_ACK`; read `PULL_RESP` |
| 2 | LoRaWAN frame | confirmed uplink in ABP mode, MIC with AES-CMAC |
| 3 | Gateway loop | UDP socket, periodic `PULL_DATA`, `tmst` counter, device table |
| 4 | Downlink path | just-in-time queue, `TX_ACK`, RX1 and RX2 window check |

## Points to verify during J1

These points come from the documentation and the source code of ChirpStack
and of the Semtech packet forwarder. No measurement on the bench confirms
them yet.

- The server processing time is at least 300 ms (`deduplication_delay` of
  200 ms plus `get_downlink_data_delay` of 100 ms).
- The gateway must send `PULL_DATA` periodically, or the Gateway Bridge
  forgets its address.
- The gateway must always send `TX_ACK`.
- When the gateway refuses the RX1 order, the Gateway Bridge sends the RX2
  order with the same token.
- ChirpStack can add MAC commands to the first downlinks of a new device.

## How to start the bench again

On the bench host, from the repository root:

```sh
sudo bench/netns.sh up --delay 100
sudo bench/netns.sh verify          # expected: round trip 200 ms, PASS
sudo bench/netns.sh set --delay 0
bench/bench.sh up                   # expected: "ready"
sudo bench/netns.sh exec python3 "$PWD/bench/probe.py" --stat
                                    # expected: PULL_DATA: OK, PUSH_DATA: OK
```

`bench/bench.sh down` keeps the ChirpStack data. If the data was deleted
with `bench/bench.sh reset`, do step 4 of `bench/README.md` again.
