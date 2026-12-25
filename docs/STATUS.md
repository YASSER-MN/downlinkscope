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
| Reference gateway in Python (`bench/refsim.py`), runner (`bench/run.sh`) | done, run on the laptop | `docs/JOURNAL.md`, entry 2026-12-24: 10 answers in RX1 at 0 ms, 10 in RX2 at 380 ms |
| Private Docker Engine for a WSL 2 bench (`bench/engine.sh`) | done, used on the laptop | the same entry |
| Reference captures and a second reader (`tests/golden/`) | done | `tests/golden/README.md` |
| Original Semtech queue in the simulated gateway, `R` and `N` as parameters | not started | |
| Decoders: Semtech messages, base64, LoRaWAN header | done | 53 unit tests, `make fuzz` |
| Capture source and display (`-r`, `-i`, `-w`, `-v`) | done | `make test`: 7 reference captures equal byte for byte, 2000 random datagrams equal to the second reader, live capture with a stop directly after the last packet: 66 of 66 datagrams. The live capture (`-i`) is not yet run on the bench |
| Linker, margin, classes, busy radio, CSV file, indicators (`-o`, `-s`, `-R`, `-m`) | done | 77 unit tests, `make fuzz` with sequences of datagrams. `make test`: the classes, the answers and the busy radio of the two real captures are equal to the log of the simulated gateway, and a live capture gives the CSV file of its own capture file |
| Validation of the tool on the bench (`bench/run.sh validate`, `bench/validate.py`) | done, run on the laptop | `data/validation/`, `docs/JOURNAL.md`: 5 delays, 2 runs with loss, 1400 uplinks, 0 differences from the log of the gateway and from the events of ChirpStack |
| Predictions of all the experiments, with the program of the analysis | done, published before the first run of E1 | `docs/spec/SPEC.md`, section 7, `data/prediction-*.csv`. `make predictions` makes the files again from `data/e0`, which contains no order that is late |
| Campaigns (`bench/campaign.sh`), campaign e0 | done, run on the laptop | `data/e0/`, `docs/JOURNAL.md`: 60 runs, 3000 uplinks. No visible effect of the delay on `p`. `p` changes with the time: 7.1 ms between the first and the last 20 runs, cause not known |
| CSV files of the reference captures from a second implementation (D8) | not started | |
| Experiments and report | not started | |

## Next milestone: J2

Milestone J1 (first captures) is reached. J2: `downlinkscope` measures the
margin and the class of each uplink. Exit criterion:

1. The output for each reference capture is equal, byte for byte, to the text
   of the second implementation: reached for `-v`, not started for `-o`.
2. A live capture and the file that it writes give the same output: reached.
3. A stop signal loses no packet: reached.
4. The classes are equal to the log of the simulated gateway for 4 delays, with
   200 uplinks or more for each one (V1): reached with the reference gateway
   in Python, 5 delays.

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
