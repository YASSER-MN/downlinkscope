# Project status

Last update: 27 December 2026.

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
| Original Semtech queue in the simulated gateway, `R` and `N` as parameters | done, run on the laptop with `R` = 1 s and 8 devices | `tests/bench/test_queue.py`, `data/validation/*.gateway.log`: the texts of the original program |
| Decoders: Semtech messages, base64, LoRaWAN header | done | 53 unit tests. `make fuzz`, three hours for each of its two programs, with sanitizers: 51.7 million random inputs, no finding (`data/fuzz.csv`) |
| Capture source and display (`-r`, `-i`, `-w`, `-v`) | done | `make test`: 7 reference captures equal byte for byte, 2000 random datagrams equal to the second reader, live capture with a stop directly after the last packet: 66 of 66 datagrams. On the bench: `data/live/`, 484 datagrams, 0 lost |
| Linker, margin, classes, busy radio, CSV file, indicators (`-o`, `-s`, `-R`, `-m`) | done | 77 unit tests, `make fuzz` with sequences of datagrams. `make test`: the classes, the answers and the busy radio of the two real captures are equal to the log of the simulated gateway, and a live capture gives the CSV file of its own capture file |
| Copies of a frame from several gateways, time of the link and of the server (`-d`), transmitted orders (`txnb`) | done, used on the bench in short trials (`pilot2`, `pilot6`), no campaign yet | sections 11 and 13 of the specification, unit tests `test_copy`, `test_delays`, `test_stat`, `make fuzz`. Reference captures `gateways.pcap` and `status.pcap`, equal byte for byte to the second implementation |
| Alarms (`-a`): repeated frame, burst of join requests, transmit time | done. On captures of the bench: the transmit time is that of the log of the gateway, and normal repetitions give no alarm. No capture of the bench has an alarm yet | section 12 of the specification, unit tests `test_alarm`, `test_txtime`, `make fuzz`. Reference captures `alarms.pcap` and `alarms-time.pcap`, and random traffic, equal byte for byte to the second implementation |
| Transmit time of the gateway (`-a -s`) against the log of the simulated gateway | done, from stored data | `tests/bench/test_bench.py`, `TransmitTime`: the 8 captures of `data/validation/` and `data/live/`, 1500 uplinks, 390.769 s in total, each band equal to the millisecond, no alarm |
| Validation of the tool on the bench (`bench/run.sh validate`, `bench/validate.py`) | done, run on the laptop | `data/validation/`, `docs/JOURNAL.md`: 5 delays, 2 runs with loss, 1400 uplinks, 0 differences from the log of the gateway and from the events of ChirpStack |
| Predictions of all the experiments, with the program of the analysis | done, published before the first run of E1 | `docs/spec/SPEC.md`, section 7, `data/prediction-*.csv`. `make predictions` makes the files again from `data/e0`, which contains no order that is late |
| Campaigns (`bench/campaign.sh`), campaign e0 | done, run on the laptop | `data/e0/`, `docs/JOURNAL.md`: 60 runs, 3000 uplinks. No visible effect of the delay on `p`. `p` changes with the time: 7.1 ms between the first and the last 20 runs, cause not known |
| CSV files of the reference captures from a second implementation (D8) | done | `tests/golden/check.sh` compares the tool with `tests/golden/linker.py`: 10 captures, 3000 uplinks, equal |
| Validation of `p` with the log of the server (`bench/steps.py --compare`) | done, from stored data | `docs/JOURNAL.md`: 3000 uplinks of `data/e0`, correlation 0.977 |
| Cause of the change of `p` (`bench/run.sh server-load`) | open, but it is not the load | `data/server-load/`, `docs/JOURNAL.md`, entry 2026-12-27: `p` is 26 ms shorter since 26 December, also on a quiet computer. Each step of the server is faster |
| Lists of the campaigns, and the settings of the server as parameters of a run | done, run on the laptop | `bench/campaigns/`, `bench/settings.py`: one short run for each setting, and a run with a wrong setting is refused |
| Experiment E1 | done, the prediction was right | `data/e1/`, `docs/JOURNAL.md`: 230 runs, limits 307.6 ms (predicted 307.2) and 402.8 ms (predicted 403.0) |
| Experiment E4 | in progress: 119 of 170 runs. The prediction is wrong by 15 ms, and the equation with the new `p` is right | `data/e4/`, `docs/JOURNAL.md`: limit 2322.1 ms, predicted 2307.2 ms, equation 2320.3 ms |
| Second computer, a server of the university (E6) | done: all the tables again from the stored data, equal byte for byte, then 84 runs | `data/e6/`, `docs/JOURNAL.md`: limits 322.5 ms (equation 322.6) and 412.5 ms (equation 410.7) |
| Second set of predictions, for the faster server | done, published before the first run of E5, E7, E9 to E15 and E20 | `docs/spec/SPEC.md`, section 19, `data/p-315/`. `make predictions` makes the files again from the first 119 runs of `data/e4` |
| Third set of predictions, for the second computer | published before the first run of E5, E7, E9 to E15 and E21 | `docs/spec/SPEC.md`, section 20, `data/p-311/`. `make predictions` makes the files again from the 84 runs of `data/e6` |
| Second server (The Things Stack), its time `p` and the predictions of E17 to E19 | done, published before their first run | `data/e0-tts/`: 6 runs. `docs/spec/SPEC.md`, sections 15 to 17, `data/prediction-e17.csv`, `-e19.csv` and `-limits-3.csv` |
| Causes of the losses, and the time that the gateway needs, from the data of E1 | done | `data/e1/causes.csv`, `data/e1/secondary.csv` (43.37 and 43.21 ms, equation 43.20 ms), `docs/JOURNAL.md` |
| Figures of the report (`make reproduce`) | two are made, the causes in E1 and the two speeds of the server. The others need their experiments | `figures/` |
| Other experiments and report | in progress | |

## Milestone J2: reached on 25 December 2026

J2: `downlinkscope` measures the margin and the class of each uplink.

| Criterion | Proof |
|---|---|
| 1. The output for each reference capture is equal, byte for byte, to the text of the second implementation, for `-v` and for `-o` | `make test`, lines `golden:`, `compare:` and `compare_links:` |
| 2. A live capture and the file that it writes give the same output | `make test`, line `live:`. On the bench: the two pairs of files in `data/live/` |
| 3. A stop signal loses no packet | `make test`, line `live:`. On the bench: `data/live/d306-l0.live.last.txt` |
| 4. The classes are equal to the log of the simulated gateway for 4 delays, with 200 uplinks or more for each one (V1) | `data/validation/validation.csv`: 5 delays without loss, 200 uplinks each, 0 differences. The original queue of Semtech decides. `bench/run.sh compare data/validation` repeats it without a bench |

Next: the other experiments.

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
