# Project status

Last update: 30 December 2026.

## State

| Part | State | Evidence |
|---|---|---|
| Build, unit tests, sanitizers, lint, CI | done | `make verify`. The page "Actions" of the repository shows each CI run. 258 unit tests in C. All the tests together execute 98.8 % of the lines of the program and 95.6 % of its branches (`make coverage`). The live tests that need `sudo` run in the CI |
| `tmst` counter arithmetic | done | 5 unit tests |
| Bench network (namespaces, `netem`) | done, validated on the bench host | `docs/JOURNAL.md`, entry 2026-11-26 |
| ChirpStack v4 in Docker | done, validated on the bench host | cold start `ready` at the first attempt |
| Semtech UDP path through the bench network | done, validated on the bench host | `probe.py`: `PULL_ACK` and `PUSH_ACK` received |
| Provisioning (application, profile, gateway, devices) | done, validated on the bench host | first run creates, second run reuses |
| Reference gateway in Python (`bench/refsim.py`), runner (`bench/run.sh`) | done, run on the laptop | `docs/JOURNAL.md`, entry 2026-12-24: 10 answers in RX1 at 0 ms, 10 in RX2 at 380 ms |
| Private Docker Engine for a WSL 2 bench (`bench/engine.sh`) | done, used on the laptop | the same entry |
| Reference captures and a second reader (`tests/golden/`) | done | `tests/golden/README.md` |
| Original Semtech queue in the simulated gateway, `R` and `N` as parameters | done, run on the laptop with `R` = 1 s and 8 devices | `tests/bench/test_queue.py`, `data/validation/*.gateway.log`: the texts of the original program |
| Decoders: Semtech messages, base64, LoRaWAN header | done | unit tests. `make fuzz`, almost six hours for each of its two programs, with sanitizers: 103.7 million random inputs, no finding (`data/fuzz.csv`) |
| Capture source and display (`-r`, `-i`, `-w`, `-v`) | done | `make test`: 15 reference captures equal byte for byte, 2000 random datagrams equal to the second reader, live capture with a stop directly after the last packet: 66 of 66 datagrams, and the frames of ten reference captures from a RAW socket: 680 of 680 lines. If the kernel drops packets, their number is exact (100,000 packets sent), and no frame leaves the interface. On the bench: `data/live/`, 484 datagrams, 0 lost |
| Linker, margin, classes, busy radio, CSV file, indicators (`-o`, `-s`, `-R`, `-m`) | done | unit tests, `make fuzz` with sequences of datagrams. `make test`: the classes, the answers and the busy radio of three real captures are equal to the log of the simulated gateway (the third one has 10 orders with a busy radio), and a live capture gives the CSV file of its own capture file |
| Copies of a frame from several gateways, time of the link and of the server (`-d`), transmitted orders (`txnb`) | done, used on the bench in E11 and E15 | sections 11 and 13 of the specification, unit tests `test_copy`, `test_delays`, `test_stat`, `make fuzz`. Reference captures `gateways.pcap` and `status.pcap`, equal byte for byte to the second implementation |
| Alarms (`-a`): repeated frame, burst of join requests, transmit time | done. On captures of the bench: the transmit time is that of the log of the gateway. No recording of the experiments gives an alarm | section 12 of the specification, unit tests `test_alarm`, `test_txtime`, `make fuzz`. Reference captures `alarms.pcap` and `alarms-time.pcap`, and random traffic, equal byte for byte to the second implementation |
| Transmit time of the gateway (`-a -s`) against the log of the simulated gateway | done, from stored data | `tests/bench/test_bench.py`, `TransmitTime`: the 8 captures of `data/validation/` and `data/live/`, 1500 uplinks, 390.769 s in total, each band equal to the millisecond, no alarm |
| Validation of the tool on the bench (`bench/run.sh validate`, `bench/validate.py`) | done, run on the laptop | `data/validation/`, `docs/JOURNAL.md`: 5 delays, 2 runs with loss, 1400 uplinks, 0 differences from the log of the gateway and from the events of ChirpStack |
| Campaigns (`bench/campaign.sh`), campaign e0 | done, run on the laptop | `data/e0/`, `docs/JOURNAL.md`: 60 runs, 3000 uplinks. No visible effect of the delay on `p`. `p` changes with the time: 7.1 ms between the first and the last 20 runs, cause not known |
| CSV files of the reference captures from a second implementation (D8) | done | `tests/golden/check.sh` compares the tool with `tests/golden/linker.py`: 15 reference captures and 10 random captures with 4,975 uplinks, equal |
| Validation of `p` with the log of the server (`bench/steps.py --compare`) | done, from stored data | `docs/JOURNAL.md`: 3000 uplinks of `data/e0`, correlation 0.977 |
| Change of `p` on the laptop | measured: the laptop has two speeds. The cause is not proven. The power saving of its processor is a possible one | `data/e1/rhythm.csv`, `docs/JOURNAL.md`, entry 2026-12-27. The second computer has one speed only |
| Lists of the campaigns, and the settings of the server as parameters of a run | done, run on the laptop | `bench/campaigns/`, `bench/settings.py`: one short run for each setting, and a run with a wrong setting is refused |
| Experiments E1 to E22 | done | `data/NAME/` for each one, `data/README.md`, and `docs/JOURNAL.md` for the results: 1,685 runs, 121,065 uplinks. Their predictions were published before their first run (for E6, only the rule of the comparison) |
| Limits of the delay against the equation (`data/*/limits.csv`) | done: 15 limits, each one confirmed | the largest difference is 1.8 ms for a limit that contains one round trip (2.5 ms are permitted), and 1.0 ms for one that contains two (1.5 ms are permitted). One published prediction of a limit was wrong, E4: the server became faster |
| Predictions, three sets, and the program of the analysis | done, each one published before the runs that it is for | `docs/spec/SPEC.md`, sections 7 and 14 to 21, `data/prediction-*.csv`, `data/p-315/`, `data/p-311/`. `make predictions` makes the files again, but not the one of E22 |
| Second computer, a server of the university (E6) | done: all the tables again from the stored data, equal byte for byte, then 84 runs | `data/e6/`, `docs/JOURNAL.md`: limits 322.5 and 412.5 ms. The equation gives 322.6 and 410.7 ms with only the `p` of this computer, as published (4 and 2 ms are permitted), and 323.2 and 411.5 ms with all its times |
| Second server (The Things Stack, E17 and E19) and the emulator of another team (ELoRa, E18) | done | `data/e0-tts/`, `data/e17/`, `data/e18/`, `data/e19/`, and the rule of this server from the traffic alone, `data/rule.csv` |
| Refused attempts of the campaigns | 41 attempts, each one with its reason | `data/refused.csv` |
| The published tables, again from the recording of each run | done: each table is equal, byte for byte | `bench/recheck.py`, with the file of the recordings on the page "Releases". `data/captures.sha256` has the checksum of each recording |
| Causes of the losses, and the time that the gateway needs | done | `data/*/causes.csv`, `data/*/secondary.csv` |
| The load against simulated runs with the same moments, and the loss that the link of E2 really had | done, after the runs | `data/load-pairs.csv`: 0.16 points of difference at the most for the transmitted answers. `data/link-loss.csv`: 0.9, 5.0 and 10.6 % for 1, 5 and 10 % |
| Figures of the report (`make reproduce`) | done | `figures/` |

## Milestone J2: reached on 25 December 2026

J2: `downlinkscope` measures the margin and the class of each uplink.

| Criterion | Proof |
|---|---|
| 1. The output for each reference capture is equal, byte for byte, to the text of the second implementation, for `-v` and for `-o` | `make test`, lines `golden:`, `compare:` and `compare_links:` |
| 2. A live capture and the file that it writes give the same output | `make test`, line `live:`. On the bench: the two pairs of files in `data/live/` |
| 3. A stop signal loses no packet | `make test`, line `live:`. On the bench: `data/live/d306-l0.live.last.txt` |
| 4. The classes are equal to the log of the simulated gateway for 4 delays, with 200 uplinks or more for each one (V1) | `data/validation/validation.csv`: 5 delays without loss, 200 uplinks each, 0 differences. The original queue of Semtech decides. `bench/run.sh compare data/validation` repeats it without a bench |

Next: only a measurement with a real gateway is left (phase 2 of the proposal, an option).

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
