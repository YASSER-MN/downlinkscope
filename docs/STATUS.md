# Project status

Last update: 24 December 2026.

## State

| Part | State | Evidence |
|---|---|---|
| Build, unit tests, sanitizers, lint, CI | done | `make verify`. The page "Actions" of the repository shows each CI run |
| `tmst` counter arithmetic | done | 5 unit tests |
| Bench network (namespaces, `netem`) | done, validated on the bench host | `docs/JOURNAL.md`, entry 2026-11-26 |
| ChirpStack v4 in Docker | done, validated on the bench host | cold start `ready` at the first attempt |
| Semtech UDP path through the bench network | done, validated on the bench host | `probe.py`: `PULL_ACK` and `PUSH_ACK` received |
| Provisioning (application, profile, gateway, devices) | done, validated on the bench host | first run creates, second run reuses |
| Reference gateway in Python (`bench/refsim.py`), runner (`bench/run.sh`) | written, not yet run on the bench host | |
| Private Docker Engine for a WSL 2 bench (`bench/engine.sh`) | written, not yet run on the laptop | |
| Original Semtech queue in the simulated gateway, `R` and `N` as parameters | not started | |
| DownlinkScope decoder, linker, classifier | not started | |
| Experiments and report | not started | |

## Next milestone: J1

`bench/run.sh smoke` on the bench host. Exit criterion:

1. At 0 ms, ChirpStack answers ten confirmed uplinks, and the gateway
   accepts the ten answers for RX1.
2. At 380 ms, the gateway refuses the ten RX1 orders and accepts the ten RX2
   orders.
3. The two captures are stored as reference files in `tests/golden/`.

The requirements are in `docs/spec/SPEC.md`.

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
