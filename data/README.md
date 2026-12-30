# Measured data

All the results come from this folder. `make reproduce` makes the predictions, the tables and the figures again
from it, and `make check-data` compares each file with `SHA256SUMS`. A raw result never changes after its
measurement. `bench/README.md` explains the bench, and `docs/spec/SPEC.md` the experiments and the rules.

## Folders

| Folder | Content | Measured (UTC) |
|---|---|---|
| `e0/` | time `p` of the server: 60 runs of 50 uplinks at 0, 100 and 200 ms. The source of the predictions | 24 December 2026 |
| `e0-tts/` | time `p` of the second server, The Things Stack: 6 runs of 55 uplinks at 0 and 100 ms. The source of the predictions of E17 and E19 | 27 December 2026 |
| `e1/` | experiment E1, the delay from 0 to 1000 ms: 230 runs of 50 uplinks | 25 December 2026 |
| `e2/` | experiment E2, losses of 0, 1, 5 and 10 % at 100 and 380 ms: 40 runs of 50 uplinks | 27 and 28 December 2026 |
| `e3/` | experiment E3, 1, 10 and 50 devices at 100 and 380 ms: 30 runs of 300 s | 27 and 28 December 2026 |
| `e4/` | experiment E4, `R` = 5 s: 170 runs of 50 uplinks. Its first 119 runs are the source of the second set of predictions | 26 to 28 December 2026 |
| `e5/` | experiment E5, a gateway with `m` = 32.5 ms, near the limits: 115 runs | 29 December 2026 |
| `e6/` | a short E1 on a second computer, a server of the university: 84 runs of 50 uplinks at 28 delays (specification, section 18) | 27 December 2026 |
| `e7/` | experiment E7, only RX2, 0 to 1000 ms: 125 runs | 28 December 2026 |
| `e8/` | experiment E8, 10 and 50 devices with RX2 at SF9 or without RX2: 30 runs of 300 s | 28 December 2026 |
| `e9/` | experiment E9, `R` = 5 s in the devices only: 100 runs | 29 December 2026 |
| `e10/` | experiment E10, `deduplication_delay` of 50 ms: 115 runs | 28 and 29 December 2026 |
| `e11/` | experiment E11, two gateways: 85 runs | 28 December 2026 |
| `e12/` | experiment E12, two different delays in the two directions: 15 runs | 29 December 2026 |
| `e13/` | experiment E13, the Gateway Bridge on the gateway: 80 runs | 28 December 2026 |
| `e14/` | experiment E14, a random delay: 20 runs | 29 December 2026 |
| `e15/` | experiment E15, a gateway that hears nothing while it transmits: 40 runs of 300 s | 28 December 2026 |
| `e16/` | experiment E16, each frame comes two times: 4 runs of 20 frames | 27 December 2026 |
| `e17/` | experiment E17, The Things Stack, 0 to 1000 ms: 140 runs of 55 uplinks | 28 December 2026 |
| `e18/` | experiment E18, the emulator ELoRa with The Things Stack at 0, 250, 350 and 600 ms: 12 runs of 5 minutes (`bench/elora/experiment.py`) | 28 December 2026 |
| `e19/` | experiment E19, E17 with a server that does not divide the round trip by two: 45 runs | 28 December 2026 |
| `e20/` | experiment E20, E1 again near its two limits, with the faster server of the laptop: 80 runs | 28 December 2026 |
| `e21/` | experiment E21, the same list on the second computer: the reference for E5, E7, E9, E10 and E13. 80 runs | 28 December 2026 |
| `e22/` | experiment E22, losses of 1, 5 and 10 % at 100, 380 and 600 ms with the Gateway Bridge on the gateway: 45 runs | 29 December 2026 |
| `p-315/` | the second set of predictions, for a faster server: `p` = 315.4 ms (specification, section 19) | calculated |
| `p-311/` | the third set of predictions, for the second computer: `p` = 310.8 ms (specification, section 20) | calculated |
| `validation/` | the tool against the log of the gateway and the events of ChirpStack: 7 runs of 200 uplinks, with the captures | 25 December 2026 |
| `live/` | the tool captures itself, 100 uplinks at 306 ms | 25 December 2026 |
| `server-time/` | six runs with other gaps between the uplinks: does `p` change? | 24 December 2026 |
| `server-load/` | nine runs, alone or with a busy processor or a busy disk: does `p` change? | 26 December 2026 |
| `token/` | one case of two orders with the same token (fact F16 of the specification) | 25 December 2026 |
| `diagnose/` | `bench/diagnose.py` on the gateway of the bench, four cases: a good link, a slow one, a closed port, an unknown name. The complete text of each case, and `cases.csv` with the expected and the measured exit codes (`bench/run.sh diagnose`) | 26 December 2026 |

## Files

| File | Content | Made by |
|---|---|---|
| `prediction-*.csv`, `p-315/prediction-*.csv`, `p-311/prediction-*.csv` | the three sets of predictions. Each one is published before the first run of its experiment | `bench/predict.sh` |
| `prediction-e22.csv` | the prediction of E22, also published before its first run (specification, section 21) | `bench/tcp_link.py data/e20/runs`. It is measured with the TCP of Linux, so another start gives nearly the same numbers |
| `NAME/runs.csv` | one line for each run, see below | `bench/campaign.py` |
| `NAME/runs/RUN.tool.csv` | output of `downlinkscope` for the capture, one line for each uplink (specification, section 10) | the tool |
| `NAME/runs/RUN.gateway.csv` | log of the simulated gateway, one line for each uplink | `bench/refsim.py` |
| `NAME/runs/RUN.json` | the settings and the environment of the run: commit, date, kernel, versions, digests of the images | `bench/run.sh` |
| `NAME/points.csv` | the runs of a setting together, next to the prediction | `bench/analyse.py` |
| `NAME/limits.csv` | the measured limits of the delay, next to the prediction | `bench/analyse.py` |
| `e6/limits.csv` | the limits of the two computers, and the equation with the `p` of each one. The other times of the equation (`e`, `k`, `p2`) are those of the first computer, as published | `bench/second_machine.py` |
| `NAME/causes.csv` | the answers of the gateway for each setting | `bench/causes.py` |
| `NAME/secondary.csv` | the limits again with a second method, from the time that was left for each uplink, and the time that the gateway really needs | `bench/secondary.py --experiment NAME` |
| `e1/rhythm.csv` | the time of the server and of the gateway program for each moment of a period of 12.5 s: the answers are fast for 2 s of each period | `bench/rhythm.py data/e1` |
| `rule.csv` | the rule that The Things Stack uses to choose between RX1 and RX2, from the orders of E17 alone, and how many orders of E18 and E19 follow it | `bench/tts/rule.py` |
| `refused.csv` | each attempt of a campaign that is not in its `runs.csv`, with the reason: a check found a problem, or the run was stopped. Twelve complete runs are in it too, with their result: one of E0, whose program was not yet in Git, five of E4 that were measured again because the server was slower than in the other runs, five of E3 that are not used because this experiment moved to the second computer, and one of E22 that was not necessary, because a check had refused its first attempt wrongly | the file `reason.txt` of each attempt |
| `clock.csv` | the clock of the laptop each 15 s during its measurements since 27 December: jump in s, and speed against the clock of the processor in millionths. Time of the laptop, UTC + 1 h | `bench/clock.py`, a part of the program of the student that starts the campaigns of the laptop |
| `speed.csv` | the speed of the laptop each 15 s since 28 December: time of a fixed calculation in µs, just after a pause and the shortest of five, load of the system, and `loop` = 1 if `bench/background.py` keeps the processor awake | the same program |
| `load-pairs.csv` | each run of E3, E8 and E15 against simulated runs that send at the same moments: the mean difference for each setting, and its interval at 95 %. This comparison came after the runs | `bench/load.py data/e6/runs --pairs --runs 10` |
| `link-loss.csv` | the loss that the link of E2 really had in each direction, from the uplinks without a round trip in the recordings | `bench/recheck.py captures --write-loss` |
| `captures.sha256` | the checksum of the recording of each run: `NAME/RUN.pcap` | the file of the recordings (below) |
| `fuzz.csv` | the decoders (`fuzz_semtech`) and the linker with the report (`fuzz_sequence`) with random inputs and sanitizers: time limit in s, number of inputs, parts of the code that they reach, number of findings, and the commit or the version of the program | `make fuzz FUZZ_TIME=3600`, numbers copied from its output |

The other folders have their own `README.md`, except `diagnose/`.

## The recordings of the runs

The raw recordings of the campaigns are too large for the repository. They are one file on the page "Releases" of GitHub:
`downlinkscope-1.0.0-captures.tar.xz`, with one capture for each run (`captures/NAME/RUN.pcap`). `bench/recheck.py` reads each
one again with the program of this repository, and compares the result with the published table `NAME/runs/RUN.tool.csv`, byte
for byte. It needs no root rights and no Docker:

```sh
tar xf downlinkscope-1.0.0-captures.tar.xz
python3 bench/recheck.py captures
```

So each table of this folder can be made again from the packets of its run, with the version 1.0.0 of the program. The runs
themselves used older states of it: the column `commit` of `runs.csv` names each one.

The predictions of E3 and E8 are for the times of the laptop, but these experiments were measured on the second computer. The rate of the accepted orders
depends on these times. `python3 bench/load.py data/e6/runs` calculates it again with those of the second computer: 74 % with 50 devices at 380 ms, in the
place of 79 %, and 73 % measured. This calculation came after the runs.

## The columns of `runs.csv`

An empty cell means "not used" or "no value". The older files do not have the later columns: a missing column has the
default value of the bench. Times end with their unit. In `p_*_ms` the star is `min`, `5`, `50`, `95` and `max`:
the smallest value, the values for 5, 50 and 95 %, and the largest one.

| Column | Content |
|---|---|
| `run` | name of the run, and of its files in `runs/` |
| `delay_ms`, `loss_pct` | delay and loss of the network, in each direction |
| `rx1_delay_s` | `R`, the RX1 delay of the devices |
| `devices`, `uplinks`, `gap_s` | number of devices, number of uplinks of the run, time between two uplinks |
| `repetition` | number of the repetition. With random times, also the seed |
| `region_delay_s`, `dedup_ms` | server: RX1 delay of the region, `deduplication_delay` |
| `rx2_sf`, `rx_window` | spreading factor of RX2. Orders of the server: 0 for RX1 then RX2, 1 for RX1, 2 for RX2 |
| `lead_time_ms` | `m`, the time that the gateway needs before a transmission |
| `duration_s` | random times of the uplinks during this time. Empty: one uplink each `gap_s` |
| `second_delay_ms` | delay of the link of a second gateway |
| `signal`, `priority` | signal-to-noise ratio at the two gateways in dB, and their weights |
| `delay_down_ms`, `jitter_ms` | delay from the server to the gateway if it is different, standard deviation of random delays |
| `bridge` | `gateway`: the Gateway Bridge runs on the gateway |
| `half_duplex`, `stat` | 1: the gateway hears nothing while it transmits. 1: it sends its report each 30 s |
| `repeat`, `repeat_after_s` | each frame is sent again: how many times, and after how many seconds |
| `fcnt_check` | 1: the server refuses a frame counter that it already saw |
| `server` | empty: ChirpStack. `tts`: The Things Stack. `tts-full-rtt`: the same without the division of the round trip by two |
| `date` | start of the run, UTC |
| `RX1`, `RX2`, `LOST`, `NO_ORDER`, `COPY` | number of uplinks with each class, from the tool |
| `radio_busy` | accepted orders that met a busy radio, from the tool |
| `sent`, `overwritten`, `missed` | gateway: orders that the radio transmitted, that a later one replaced, that the program took too late |
| `boundary` | orders where the busy radio depends on less than the precision of the capture |
| `not_received` | uplinks that a half-duplex gateway did not hear |
| `p_*_ms` | time of the server: arrival of the order minus the round trip |
| `p2_*_ms` | time of the bridge between a refusal and the order for RX2 |
| `rx1_margin_*_ms`, `rx2_margin_*_ms` | margin of the orders for RX1, and of those for RX2 |
| `round_trip_min_ms`, `round_trip_avg_ms`, `round_trip_max_ms` | round trip of the network, measured with `ping` before the run |
| `lead_min_us`, `lead_50_us` | lead time in the log of the gateway minus the one from the capture: smallest value and median |
| `load_average` | load of the computer at the start: 1, 5 and 15 minutes |
| `commit`, `modified` | version of the code. `modified` must be `False` |
| `tries` | number of the attempt that was good. A campaign stops a run after 3 attempts, and the next start of the campaign continues with the next number |
| `p_window` | the orders that give `p`: 1 for RX1, 2 for RX2, 0 for the only order of an uplink |
| `seen_capture`, `seen_mqtt` | the orders with each delay and spreading factor, in the capture and in the messages of the server |
| `second_round_trip_avg_ms` | round trip of the link of the second gateway |

## The columns of `points.csv` and `limits.csv`

`points.csv` has one line for each setting and each class. `mean_pct` and `sd_pct` are the mean and the standard
deviation of the rates of the runs. `wilson_low_pct` and `wilson_high_pct` are the interval of Wilson at 95 % for all
the uplinks of the setting together. This interval supposes that the answers are independent. Near a limit they are not:
the time of the server changes slowly, so the answers of one run are similar, and the real interval is wider. The
columns `predicted_*` are the published prediction and its range for one run, and `runs_as_predicted` counts the runs
whose rate is in this range.

| Column of `limits.csv` | Content |
|---|---|
| `limit_ms` | the delay where the rate of all the runs together crosses 50 %, by interpolation between two measured delays |
| `limit_low_ms`, `limit_high_ms` | 95 % of 2000 random draws of the runs. With five runs for each delay, this interval is too narrow: in simulated campaigns, it contains the true limit in 81 to 90 % of the cases (`tests/bench/test_analyse.py`, class `Interval`) |
| `above_ms`, `below_ms` | the two measured delays around the limit: the rate is 50 % or more at the first one, and less at the second one. Between them, nothing is measured, so the limit has no better precision than this step |
| `predicted_*`, `difference_ms`, `as_predicted` | the published prediction, its range, and the measured limit minus the prediction |
| `p_ms`, `equation_ms`, `equation_difference_ms` | the equation with the `p` of the campaign itself, and the measured limit minus this value. The small times `e`, `k` and `p2` are those of the published prediction |
| `equation_confirmed` | 1 if this difference is 2.5 ms or less, for a limit that moves by 0.5 ms for each ms of `p`, and 1.5 ms or less for a limit that moves by 0.25 ms. These tolerances were published before E1. In `e6/limits.csv`, with fewer runs and larger steps: 4 ms for RX1, and 2 ms for RX1 or RX2 |

So the honest interval of a limit is from the smallest to the largest of these four values: `limit_low_ms`,
`limit_high_ms`, `above_ms` and `below_ms`. In the same simulated campaigns, it contains the true limit in 91 to 100 %
of the cases. In the stored tables, it contains the value of the equation for each limit.

## Computer and versions

- **Laptop:** `e0`, `e1`, `e2`, `e4`, `e17` to `e20`, `e22`, and all the folders without a number. Windows 11, WSL 2 with Debian 13, kernel 6.18.58.1, 8 processors.
- **Server of the university:** `e3`, `e5` to `e16`, and `e21`. Debian 13 in an LXC container on Proxmox VE, AMD EPYC 9554, 4 processors.

The same versions on the two computers:

- ChirpStack 4.20.1, Gateway Bridge 4.1.2, Mosquitto 2, PostgreSQL 14, Redis 7. Each `RUN.json` has the digests of the images.
- `downlinkscope` 0.1.0, and 1.0.0 for E22, with libpcap 1.10.5.
- Queue of the gateway: `sx1302_hal` 2.1.0, without a change (`third_party/semtech`).
