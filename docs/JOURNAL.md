# Lab notebook

One entry for each work day. Each entry gives what was done, the result
with its numbers, and the defects found with their cause.

## 2026-11-26: project skeleton and test bench

### Environment

| Item | Value |
|---|---|
| Bench host | Debian 13.8 in an LXC system container on Proxmox VE, kernel 7.0.2-2-pve, 4 CPUs, 12 GB |
| Docker Engine, Compose | 29.9.2, v5.6.1 |
| Python | 3.13 |
| User account | directory account (large user and group numbers) |

Container images in use (`bench/bench.sh versions`):

| Image | Digest |
|---|---|
| `chirpstack/chirpstack:4.20.1` | `sha256:4ab3485f13f8413159458d9e29286dea35ca0d3ca13168d4660963c8208d3601` |
| `chirpstack/chirpstack-gateway-bridge:4.1.2` | `sha256:cc820a195e739fa653c6d7fd403abe73b9b0c79b5dd4ab0f4bf9c6443470121b` |
| `eclipse-mosquitto:2` | `sha256:fa12172a051310efe5bcb7a6a11b77bd5faacb82cbacd7742aa758bf024fd8e4` |
| `postgres:14-alpine` | `sha256:e7d9e6aac7fe3232f7661da103aebc0ce38b04105b46af5e9edd5ef6bc343f20` |
| `redis:7-alpine` | `sha256:7f7d30b7fdd09467bac58198a1f166dd69789d348d4fe859cccb20e0cf287fbe` |

### Results

| Test | Setting | Result |
|---|---|---|
| Delay of the bench network (`netns.sh verify`, 20 pings) | 100 ms in each direction | round trip min 200.072, avg 200.102, max 200.308 ms, mdev 0.064 ms, 0 packets dropped |
| ChirpStack cold start after `bench.sh reset` | health checks on PostgreSQL and Redis | the two services are healthy in 2.6 s, web interface ready 2 s later |
| Semtech UDP probe from the gateway namespace | delay 0 ms | `PULL_ACK` in 0.3 ms, `PUSH_ACK` in 0.2 to 1.1 ms |
| Provisioning, first run | 1 device | application, device profile, gateway and device created |
| Provisioning, second run | 1 device | all objects exist, 0 created |

### Defects found on the bench host

Each of these defects was invisible in the unit tests and in the lint. A
run on the bench host found each of them.

**1. The first packet had twice the delay.** `netns.sh verify` failed:
average 210.105 ms, maximum 400.209 ms, for a setting of 100 ms. Cause:
the first packet started an ARP exchange, and the ARP messages crossed the
delayed link. Fix: permanent neighbour entries on the four interfaces, and
one unmeasured ping before the measurement (commit `b507c99`). Control
test: 0 ARP frames with the fix, 1 for each link without it.

**2. ChirpStack stopped at the first start.** Log: `Applying schema
migrations`, then `error connecting to server`. Cause: at the first start
PostgreSQL creates its data directory, and ChirpStack started before the
database was ready. The upstream Compose file hides this with an automatic
restart, which the bench does not use. Fix: health checks on PostgreSQL
and Redis, and ChirpStack waits for them (commit `13ea985`). The `up`
command now reports a stopped container immediately (commit `0e9b581`).

**3. `netns.sh exec` could not change to the calling user.** Error:
`sudo: unable to set runas group vector: Invalid argument`. The same error
occurs without a network namespace, so the namespace is not the cause.
`setpriv --init-groups` sets the same user and the same groups without
error. The container maps only two ranges of group numbers (0 to 65535 and
800000000 to 899999999). The exact group number that `sudo` asks for is
not identified. Fix: `setpriv` and not a second `sudo` (commit `2dc5b55`).

### Other notes

- The load average of the bench host includes the load of the Proxmox
  host. It is not a measure of the load of the container.
- The `netem` counters show a small number of extra packets. They are
  IPv6 automatic messages. The capture filter `udp port 1700` removes them.
- The Python libraries are fixed in `bench/requirements.lock` (commit
  `f531885`).

## 2026-12-24: bench on the laptop, first captures, decoders

### Environment

| Item | Value |
|---|---|
| Laptop | Windows 11, WSL 2 with Debian 13, kernel 6.18.58.1, 8 CPUs |
| Docker | a private engine for the bench (`bench/engine.sh`) |
| Images | the same digests as in the entry 2026-11-26 |

### Results

| Test | Setting | Result |
|---|---|---|
| Round trip (`netns.sh verify`, 20 pings) | 100 ms in each direction | min 200.306, avg 200.753, max 201.216 ms, no loss |
| `run.sh smoke`, 10 confirmed uplinks | 0 ms | 10 orders accepted for RX1. The order arrives 325.4 to 367.5 ms after the uplink, median 343.6 ms |
| `run.sh smoke`, 10 confirmed uplinks | 380 ms | 10 RX1 orders refused with `TOO_EARLY`, 10 RX2 orders accepted |
| Clock: capture time minus `tmst` | the two captures, 10.8 s each | stays inside 0.6 ms, no jump |

The two captures are now reference files (`tests/golden/`). The value of `p`
for the predictions comes later, from a longer run at 0 ms.

### Defects found

**1. ChirpStack did not start on the laptop.** Error: `failed to bind host
port 127.0.0.1:1883/tcp: address already in use`. Cause: with the mirrored
network of WSL 2, a port that opens in Linux must also be free in Windows.
Fix: the containers publish no TCP port. They have fixed addresses in
10.10.3.0/24 (commit `5778d8e`).

**2. A refused order could look accepted.** The JSON text
`"\u0000TOO_LATE"` contains a zero byte. The JSON library gives C strings, so
the text looked empty, and an empty text means "accepted". The unit tests and
60 s of fuzzing did not find it: the result was wrong, but no rule was broken.
A review of the code found it. Fix: a text with a hidden zero byte is refused
(commit `dfdd7b7`).

## 2026-12-24: validation of the tool on the bench

`bench/run.sh validate` on the laptop, commit `9bdbba3`, 7 runs of 200 confirmed
uplinks. `bench/validate.py` compared the output of the tool with the log of the
reference gateway (packets, classes, answers, busy radio) and with the events of
ChirpStack. Result: 1400 uplinks, 7213 datagrams, 1266 events, 0 differences.
The files are in `data/validation/`.

| Delay, loss | RX1 | RX2 | LOST | NO_ORDER | Busy radio | Round trip | `p` 50 % |
|---|---|---|---|---|---|---|---|
| 0 ms, 0 % | 200 | 0 | 0 | 0 | 0 | 0.143 ms | 335.540 ms |
| 306 ms, 0 % | 134 | 66 | 0 | 0 | 79 | 612.517 ms | 338.647 ms |
| 360 ms, 0 % | 0 | 200 | 0 | 0 | 100 | 720.978 ms | 344.031 ms |
| 402 ms, 0 % | 0 | 99 | 101 | 0 | 32 | 804.773 ms | 345.205 ms |
| 500 ms, 0 % | 0 | 0 | 200 | 0 | 0 | 1000.872 ms | 346.730 ms |
| 100 ms, 10 % | 159 | 0 | 0 | 41 | 0 | 200.696 ms | 345.646 ms |
| 360 ms, 10 % | 0 | 130 | 34 | 36 | 50 | 720.970 ms | 344.034 ms |

- `p` (time of the server) at 0 ms: min 309.497, 5 % 320.720, 50 % 335.540,
  95 % 359.638, max 420.161 ms.
- `p2` (time of the bridge between a refusal and the next order), 50 %: 1.0 to
  1.9 ms.
- The lead time that the gateway calculates is 0.1 to 2.3 ms smaller than the
  lead time from the capture: the gateway reads its clock after the arrival.

**The first prediction is too optimistic near the limits.** The first version of
`bench/model.py` (commit `c8da8df`) used only `p` at 0 ms. At 306 ms it gives 77.5 % for RX1, and the
measurement 67.0 %. At 402 ms it gives 85.0 % for RX2, and the measurement
49.5 %. In the runs with a delay, the median of `p` is 3 to 11 ms larger than at
0 ms. The gap between two uplinks was also different: 1.2 s at 0 ms, 0.7 s in
the other runs. So these runs do not show the cause.

### Why does `p` change? A second measurement

`bench/run.sh server-time`, commit `8fa296d`, 6 runs of 100 uplinks without
loss. The settings go forward and then back. `validate.py`: 600 uplinks, 0
differences. The files are in `data/server-time/`.

| Run | Delay | Gap | `p` 5 % | `p` 50 % | `p` 95 % |
|---|---|---|---|---|---|
| 1 | 0 ms | 1.2 s | 312.035 ms | 336.959 ms | 357.808 ms |
| 2 | 0 ms | 0.7 s | 327.910 ms | 340.864 ms | 358.605 ms |
| 3 | 402 ms | 0.7 s | 326.103 ms | 343.630 ms | 357.343 ms |
| 4 | 402 ms | 1.2 s | 326.950 ms | 342.775 ms | 356.051 ms |
| 5 | 0 ms | 0.7 s | 324.862 ms | 339.075 ms | 356.180 ms |
| 6 | 0 ms | 1.2 s | 328.773 ms | 342.264 ms | 355.245 ms |

- Runs 1 and 6 have the same settings, and their medians differ by 5.3 ms. So
  the median of one run is not a constant of the server.
- Gap: the mean of the two medians at 0 ms is 339.6 ms with 1.2 s, and 340.0 ms
  with 0.7 s. No effect is visible.
- Delay: 343.2 ms at 402 ms, and 339.8 ms at 0 ms. This difference of 3.4 ms is
  smaller than the difference between runs 1 and 6. An effect of the delay is
  possible, but not proven.

## 2026-12-24, night: campaign e0, the time `p` of the server

`bench/run.sh campaign e0` on the laptop: delays 0, 100 and 200 ms, 20 runs for
each one in random order, 50 confirmed uplinks in each run, 8 devices, gap 2.2 s,
no loss. The files are in `data/e0/`.

- 60 runs, 3000 uplinks, all in RX1. The runs started between 21:31 and 23:52
  UTC. Commit `5ed8583` for 59 runs, `ede5e40` for the last one.
- Load of the computer at the start of a run (1 minute): 0.03 to 1.17.
- 70 attempts. 9 failed, all at 0 ms: the last `PULL_DATA` and its answer were not
  in the capture. `tcpdump` can keep a datagram for 1 s before it writes it, and
  the script stopped it about 0.8 s after the last datagram. The wait is now
  longer (commit `ede5e40`). These two datagrams contain no value of `p`.
- 1 attempt was replaced: the first run, `d0-l0-R1-n8-01`. The code had changes that
  were not committed, and other programs worked during it. Its median was
  337.786 ms. The new run started last, after 23:52, and has the highest median
  of all, 355.256 ms. The load was 1.00 at its start, because tests had just run.
  This is a possible cause, not a proven one. The run passed each check, so it stays.

`p` of all the uplinks: min 310.684, 5 % 319.245, 50 % 341.556, 95 % 358.414,
max 467.609 ms.

Median of one run: lowest 327.652, highest 355.256, mean 341.117, standard
deviation 5.462 ms.

**Does `p` depend on the delay?** Mean of the 20 medians. The standard error is the
standard deviation divided by the square root of 20:

| Delay | Mean of the medians | Standard error |
|---|---|---|
| 0 ms | 342.561 ms | 1.129 ms |
| 100 ms | 339.699 ms | 1.376 ms |
| 200 ms | 341.091 ms | 1.117 ms |
| 200 ms minus 0 ms | -1.470 ms | 1.589 ms |

The difference is smaller than two standard errors: no effect of the delay is
visible.

**Does `p` change with the time? Yes.** Runs in the order of their start:

| Runs | Mean of the medians | Standard error |
|---|---|---|
| first 20 | 343.814 ms | 0.772 ms |
| last 20 | 336.743 ms | 1.353 ms |
| last minus first | -7.071 ms | 1.558 ms |

The difference is 4.5 standard errors. The cause is not known. The order of the
delays is random, so this change does not look like an effect of the delay. But
the runs are not independent values around one constant, and a prediction for
another day can be wrong by several milliseconds.

**Prediction** (`data/prediction-e1.csv`): `e` 0.802 ms and `k` 0.699 ms (medians).
`p2` is not measurable here, because no order went to RX2. The value 1.604 ms comes
from the 13 runs of the evening.

| Fewer than 50 % in time from | 60 runs of e0 | 13 runs of the evening |
|---|---|---|
| RX1 | 307.222 ms (300.372 to 314.174) | 306.715 ms (304.618 to 310.213) |
| RX2 | 403.010 ms (399.585 to 406.486) | 402.764 ms (401.715 to 404.513) |

The interval is the lowest and the highest result of one run. It is wider with
more runs, and with 50 uplinks and not 100 or 200 in each run.

Check with the runs of the validation, which are not in e0 (only `p2` comes from
the evening):

| Delay | Window | Predicted | Measured |
|---|---|---|---|
| 306 ms | RX1 | 59.0 % (24.0 to 94.0) | 67.0 % |
| 402 ms | RX2 | 64.4 % (32.0 to 96.0) | 49.5 %, then 58 % and 61 % |

The measured values are inside the intervals. The intervals are wide, so this is
a weak check near the limits.

### Where the time of the server goes

ChirpStack writes the time of each step in its log. `bench/steps.py` read the log
of the campaign: 3450 uplinks used, 0 not used. These are the 3000 uplinks of
the 60 runs and the 450 uplinks of the 9 attempts that failed. The file
`data/e0/steps.csv` has one line for each of these 3450 uplinks, and the tables
below are calculated from the same values.

`p` = 200 ms of deduplication (the server waits for copies from other gateways)
+ the steps a to e + about 10 ms for the bridge, the broker and the network.
The 10 ms are the rest: median of `p` (341.6 ms) - 200 ms - median of a to e
(131.6 ms).

| Step | Meaning | min | 5 % | 50 % | 95 % | max |
|---|---|---|---|---|---|---|
| a to b | find the device, publish the message, first write to the database | 3.2 ms | 6.0 ms | 17.0 ms | 29.3 ms | 86.6 ms |
| b to c | wait of 100 ms, then the queue of the device | 101.2 ms | 102.5 ms | 106.7 ms | 110.6 ms | 116.1 ms |
| c to d | second write to the database | 1.2 ms | 2.4 ms | 7.3 ms | 11.8 ms | 91.3 ms |
| d to e | send the order to the broker | 0.0 ms | 0.0 ms | 0.1 ms | 0.3 ms | 1.0 ms |
| a to e | all the steps | 107.2 ms | 113.2 ms | 131.6 ms | 146.9 ms | 256.2 ms |
| (a to b) + (c to d) | the two steps with a write | 5.3 ms | 9.9 ms | 24.4 ms | 37.9 ms | 147.0 ms |

The two steps with a write have most of the spread: 28 ms between 5 % and 95 %,
and `p` has 39 ms. The log does not show if the disk is the cause.

Medians of the first and of the last 20 runs, with their failed attempts (1050
and 1250 uplinks):

| Step | First 20 runs | Last 20 runs | Change |
|---|---|---|---|
| a to b | 18.2 ms | 14.6 ms | -3.6 ms |
| b to c | 107.4 ms | 105.6 ms | -1.8 ms |
| c to d | 8.2 ms | 5.9 ms | -2.3 ms |
| d to e | 0.2 ms | 0.1 ms | less than 0.1 ms |
| a to e | 133.6 ms | 127.1 ms | -6.5 ms |
| (a to b) + (c to d) | 26.1 ms | 20.9 ms | -5.2 ms |

The median of each step became smaller. All these steps are inside the server, so
the state of the computer changed, and not the link. The cause of this change is
not known. The steps did not become more regular: the 95 % value of a to b went
from 27.8 to 33.8 ms.

This does not disturb the experiments. The runs of a campaign are in a random
order, so a slow change does not look like an effect of the delay. The analysis
also compares each measured limit with the equation and the `p` of the same
campaign (specification, section 7).

[LAPTOP] The commands. The log itself is not in the repository:

```sh
bench/run.sh server-log results/e0/chirpstack.log 2026-12-24T21:30:00Z
bench/run.sh steps results/e0/chirpstack.log --csv data/e0/steps.csv
bench/run.sh steps results/e0/chirpstack.log --from 2026-12-24T21:31:33Z --to 2026-12-24T22:14:42Z
bench/run.sh steps results/e0/chirpstack.log --from 2026-12-24T23:01:44Z
```

## 2026-12-25: the original queue decides, the live run, a wrong event of the server

The simulated gateway now decides with the original `jitqueue.c` of Semtech. The rule
in words is calculated too, and a difference stops the run: there was none.

**Validation, 7 runs of 200 uplinks** (`data/validation/`). The result: 0 differences between
the tool, the log of the gateway and the events of ChirpStack.

| Delay, loss | RX1 | RX2 | LOST | NO_ORDER | Busy radio | `boundary` |
|---|---|---|---|---|---|---|
| 0 ms, 0 % | 200 | 0 | 0 | 0 | 0 | 0 |
| 306 ms, 0 % | 133 | 67 | 0 | 0 | 90 | 0 |
| 360 ms, 0 % | 0 | 200 | 0 | 0 | 100 | 0 |
| 402 ms, 0 % | 0 | 119 | 81 | 0 | 44 | 0 |
| 500 ms, 0 % | 0 | 0 | 200 | 0 | 0 | 0 |
| 100 ms, 10 % | 156 | 0 | 0 | 44 | 0 | 0 |
| 360 ms, 10 % | 0 | 136 | 28 | 36 | 55 | 0 |

`boundary`: orders where the gateway and the tool decide differently, and both are
correct (specification, section 9).

**This was the second attempt.** The first one had 3 differences, all in the run at 402 ms
and all in the events of ChirpStack. The tool and the log of the gateway were equal for all
the 1400 uplinks. Cause: two open orders had the same token, and the Gateway Bridge gave the
answer of the first one to the second one (fact F16, `data/token/`). The comparison was not
changed. All the 7 runs were measured again.

**Live run** (`data/live/`): the tool captured 484 datagrams at 306 ms, 100 uplinks, and lost
none. Its CSV file and its indicators are equal, byte for byte, to those of the file that it
wrote.

**The wait of the gateway program.** A run of a campaign is refused if the program of the gateway
waited more than 10 ms before it read an order (`bench/README.md`). The limit was fixed from
runs with a largest wait of 3.5 ms. The validation of today, measured at the same time, has
a wait of 9.6 ms in the run at 402 ms. The run is good, but the limit is nearer than expected.

**Pilot of E1**: 5 runs of 10 uplinks, all finished at the first attempt. The result agrees with
the prediction inside its interval. 10 uplinks cannot say more.

## 2026-12-25: the predictions are published before the measurements

This commit publishes the prediction of each experiment, the rules of the
comparison and the program of the analysis (`docs/spec/SPEC.md`, section 7). They
use only the times of the server in `data/e0`. `make predictions` makes the files
again.

Four results were not in the proposal:

- **RX2 does not add 500 ms.** The bridge sends the order for RX2 only after the
  refusal of the first order, so the delay counts four times. The limit goes from
  307 ms to only 403 ms. With `R` = 5 s, RX2 adds nothing: the limit is 2307 ms with
  and without it.
- **A longer RX1 delay needs two settings.** If only the device has `R` = 5 s, ChirpStack
  waits 4 s more before it answers (`uplink/data.rs`), and the link gets no time: the
  limit stays at 307 ms. This was found in the source code, before any
  measurement with `R` = 5 s. E4 now sets the delay in the region and in the devices, and
  E9 was added to measure the other case. A shorter deduplication (`uplink/mod.rs`)
  gives time to the link: E10 was added to measure this (382 ms for RX1).
- **One setting of the server nearly doubles the limit.** With `rx_window = 2`,
  ChirpStack sends only the order for RX2, and directly. The delay counts two
  times, and the limit is 807 ms. Experiment E7 was added to measure this.
- **With many devices, RX2 at SF12 makes the result worse.** In the simulation with
  the original queue of the gateway, 50 devices with a delay of 100 ms get 59 % of
  their acknowledgements. Without RX2 they get 82 %, and with RX2 at SF9 93 %. An
  acknowledgement that collides in RX1 goes to RX2 and blocks the radio for
  1.155 s. Experiment E8 was added to measure this.

## 2026-12-25: experiment E1, the delay from 0 to 1000 ms

**The prediction was right: the two measured limits are 0.4 ms and 0.2 ms from the predicted
ones.** `bench/run.sh campaign e1` on the laptop: 230 runs, 11 500 uplinks, 46 delays with 5 runs
each, `R` = 1 s, 8 devices, no loss. The runs started between 03:46 and 11:56 UTC. All have the
commit `34792d0`. The files are in `data/e1/`.

| Limit | Measured, interval at 95 % | Predicted, interval | Equation with the `p` of `e1` |
|---|---|---|---|
| RX1 | 307.6 ms, 307.2 to 308.4 | 307.2 ms, 300.4 to 314.2 | 307.2 ms, difference 0.3 ms, confirmed (limit 2.5 ms) |
| RX1 or RX2 | 402.8 ms, 402.3 to 403.1 | 403.0 ms, 399.6 to 406.5 | 403.0 ms, difference -0.2 ms, confirmed (limit 1.5 ms) |

- **Rates of the single runs:** 458 of 460 are in their interval. The two others have too many
  RX2: 44 % at 408 ms (`d408-l0-R1-n8-01`, limit 36 %) and 18 % at 410 ms (`d410-l0-R1-n8-03`,
  limit 14 %). The first one has the lowest median `p` of the campaign, 325.8 ms.
- **`p`:** the median of the 230 medians is 341.5 ms, and it was 341.6 ms for all the uplinks of
  `e0`. So the median of the campaign is in the range of the runs of `e0` (327.7 to 355.3 ms,
  rule 6). The medians of the runs go from 325.8 to 347.6 ms. Only one is below the range of `e0`.
- **The delay has no visible effect on `p`:** 1000 ms minus 0 ms gives -0.2 ms, with a standard
  error of 1.3 ms. The last 20 runs are 2.6 ms above the first 20, with a standard error of 1.0 ms.
- **The curve of RX1 ends later than predicted.** From 314 to 320 ms, the mean rate is above the
  predicted one, for example 14.4 % and not 3.3 % at 320 ms. Each run is still in its interval.
  The short values of `p` explain it: 5 % of the uplinks of a run have a `p` below 312.3 to
  316.3 ms in all the runs of `e1`, and below 311.8 to 335.9 ms in the runs of `e0`. The cause of
  this difference between the two nights is not known.
- **Checks:** no difference between the tool, the log of the gateway and the events of ChirpStack
  in the 230 runs. `boundary`, `OVERWRITTEN` and `MISSED` are 0. The longest wait of the gateway
  program is 7.3 ms (limit 10 ms), and 5 runs have more than 5 ms.

**Refused attempts: 1 of 231.** `d310-l0-R1-n8-04`, attempt 1: "an answer to the unknown downlink
3846296109". The client of the events listened too late: it has 49 orders and 50 answers. The first
order left the server about 0.65 s after the first uplink, before the client was ready. The answer
to this order is its first line. The tool and the gateway are not the cause. The run was measured
again and accepted. No run was refused because of two equal tokens (F16).

**A second analysis: how much time does the gateway need?** `bench/secondary.py` does not count the
orders in time. It measures, for each uplink, how much time was left when its order arrived
(`data/e1/secondary.csv`). The equation says that the gateway needs `m` + `k` = 43.20 ms. The capture
gives **43.37 ms near the limit of RX1 and 43.21 ms near the limit of RX1 or RX2**: confirmed for both (rule of
the program: 0.5 ms). The limits of this method are 307.2 ms (306.7 to 307.8) and 402.9 ms (402.5 to
403.3). The program was written while E1 was running, before anybody saw its data. It came into this
repository after the campaign. The published method stays the main result.

**The answers of the gateway** (`bench/causes.py`, `data/e1/causes.csv`). All the lost orders came too
late, but the gateway gives two different codes. For RX1, nearly all the refused orders have `TOO_LATE` from
290 to 320 ms, and all have `TOO_EARLY` from 350 ms. For RX2, the same change is between 412 ms (178 `TOO_LATE`, 72
`TOO_EARLY`) and 450 ms (only `TOO_EARLY`). `TOO_LATE` needs a lead time between 0 and 42.5 ms. Below 0, the
gateway subtracts two unsigned 32-bit numbers, and the late order looks like one far in the future.
No order had a collision, a busy radio or no answer.

## 2026-12-25: one more validation of `p`, with the log of the server

**The tool and the log of ChirpStack agree about `p` for each uplink.** `p` is the time of the
server. The tool gets it from the capture at the gateway: arrival of the order, minus the uplink,
minus the round trip. The log of ChirpStack gives four steps of the same work (`data/e0/steps.csv`).
The two sources have different clocks and do not know each other.

[LAPTOP] `bench/run.sh steps --compare data/e0`:

| Uplinks with their line in the log | Correlation | `p` minus the four steps: 5 % | 50 % | 95 % |
|---|---|---|---|---|
| 3000 of 3000 | 0.977 | 203.7 ms | 209.3 ms | 213.8 ms |

- **Correlation:** 1 means that the two values always change together. As a control, each uplink
  was paired with the line of the next one: the correlation is then 0.18.
- **The difference is expected.** The four steps start after the deduplication, which is a wait of
  200 ms. The other 9 ms are the gateway bridge and the MQTT broker, which are not in this log.
- **The method:** in each run, one constant between the two clocks. It is the one with the smallest sum
  of the distances between the uplinks and their lines.

## 2026-12-25: the settings of the server are parameters of a run

A campaign now gives the server the settings of each run and checks them in the run
(`bench/README.md`). One short run for each new setting, 10 uplinks each, or 60 s with random times.
They are not results, only a test of the bench:

| Setting | Classes | Median of `p` |
|---|---|---|
| `R` = 5 s in the region and in the devices, 500 ms | 10 RX1 | 333.3 ms |
| the same, 2250 ms | 10 RX1 | 336.6 ms |
| the same, 2400 ms | 10 LOST | 346.4 ms |
| `R` = 5 s only in the devices, 500 ms | 10 LOST | 4347.4 ms |
| deduplication of 50 ms, 350 ms | 10 RX1 | 185.0 ms |
| `rx_window` = 2, 500 ms | 10 RX2 | 340.7 ms |
| RX2 at SF9, 380 ms | 10 RX2 | 340.9 ms |
| `m` = 32.5 ms, 311 ms | 9 RX1, 1 RX2 | 335.9 ms |
| 10 devices, 60 s, 100 ms | 29 RX1, 1 RX2 | 338.9 ms |
| 50 devices, 60 s, 380 ms | 123 RX2, 27 LOST | 335.2 ms |

The wait of 4 s with `R` = 5 s only in the devices (F14) was known only from the source code. This is
its first measurement.

**The test with a wrong setting found a weak check.** The server used only RX2, and the run needed
both windows. The run was refused because of the orders of the server and of `p`, but the capture gave no
reason: an order for RX2 is normal with both windows. Now an order for RX2 without a refused order
for RX1 is also a reason. The test was repeated: the capture alone shows the wrong setting.

## 2026-12-25: ChirpStack informs the application if the gateway refuses both orders

The specification said that ChirpStack sends no event to the application for an answer that contains only
an ACK (F6). This is true only for an accepted answer. [LAPTOP] `bench/run.sh refused`, 5 uplinks at 500 ms and 5
at 412 ms, all the answers are only an ACK (12 bytes, no port), MQTT topic
`application/+/device/+/event/log`:

| Delay | Answer to the order for RX1 | Answer to the order for RX2 | Event of the application |
|---|---|---|---|
| 500 ms | 5 `TOO_EARLY` | 5 `TOO_EARLY` | 5 `ERROR`, `DOWNLINK_GATEWAY`, `TOO_EARLY` |
| 412 ms | 5 `TOO_EARLY` | 1 `TOO_EARLY`, 4 `TOO_LATE` | the same code, 1 `TOO_EARLY`, 4 `TOO_LATE` |

- **The event has the text of the last refusal**, the one of RX2. The delay of 412 ms was added because it
  gives two different texts.
- **Use:** an application can see that an answer is lost. It cannot see how late the order was.

## 2026-12-25: repairs of the campaign program before the first long night

A review of the code found four faults. None of them changed a stored result:

- **The note of the settings could be wrong.** If a campaign is killed and somebody starts the server again,
  `results/server.json` has settings that the server does not have. Each run would be refused, and the
  campaign would stop after 3 runs. Now a campaign applies all the settings at its start, and again after a run that
  shows a wrong one.
- **The end of the terminal** left the server with the settings of the experiment. Now it gives the default ones back.
- **A run with a wrong `m` was accepted**, because the check read the value of the list and not the value that the
  tool used. The 230 runs of E1 and the 10 short runs were checked again: all have the correct `m` and `R`.
- **The log of ChirpStack disappeared at the end** of a campaign that changes a setting. Now it is stored.

## 2026-12-26: the port of the relay was not free

The run with the Gateway Bridge on the gateway failed three times: `bench/relay.py` could not open
10.10.2.2:1883, `Address already in use`. No program in Linux listened on this port. It is the defect 1 of
2026-12-24 again: with the mirrored network of WSL 2, a port that opens in Linux must also be free in Windows.
Which program of Windows has it was not checked. The relay now uses the port 21883, and only the bridge of the
bench connects to it. The next attempt was good (commit `e6db227`).

## 2026-12-26: does `p` change because the computer is quiet?

`p` had a median of 341 ms in the 230 runs of E1, with a load near 0.5. On 26 December, by day and with a load near 2,
it was 313 to 316 ms. Two hypotheses: on a quiet computer, the processor or the disk goes into a sleep state between two
uplinks, and needs some milliseconds to wake up. Then a program that keeps it busy makes `p` smaller.

[LAPTOP] `bench/run.sh server-load`, commit `7162c22`, 9 runs of 50 uplinks at 0 ms. `validate.py`: 450 uplinks, 0
differences. "Writes" is the median of the two steps of the server with a write to the database. The files are in
`data/server-load/`.

| Run | Background | Load before, after | `p` 50 % | Writes 50 % |
|---|---|---|---|---|
| 1 | quiet | 3.00, 2.26 | 315.074 ms | 9.661 ms |
| 2 | processor | 2.26, 3.19 | 314.637 ms | 9.466 ms |
| 3 | disk | 3.19, 2.29 | 311.602 ms | 6.413 ms |
| 4 | disk | 2.29, 2.29 | 311.515 ms | 6.399 ms |
| 5 | processor | 2.29, 2.78 | 314.157 ms | 9.083 ms |
| 6 | quiet | 2.78, 2.37 | 314.794 ms | 9.525 ms |
| 7 | quiet | 2.37, 2.15 | 314.764 ms | 9.789 ms |
| 8 | processor | 2.15, 2.73 | 314.761 ms | 9.396 ms |
| 9 | disk | 2.73, 2.76 | 311.391 ms | 6.327 ms |

| Background | Mean of the 3 medians of `p` | Minus quiet | Writes | Minus quiet |
|---|---|---|---|---|
| quiet | 314.877 ms | | 9.658 ms | |
| processor | 314.518 ms | -0.359 ms | 9.315 ms | -0.343 ms |
| disk | 311.503 ms | -3.374 ms | 6.380 ms | -3.278 ms |

**Conclusion: neither hypothesis explains the 26 ms.** A busy disk makes `p` 3.4 ms smaller, and the writes to
the database explain this difference. This is only a small part of the 26 ms.

- **Disk:** the effect is real in these conditions: each of the three runs is below each of the six others, early and late.
  The measurement does not show that a sleep state is the cause.
- **Processor:** no visible effect. But another project worked on the computer, so the load was above 2 also in the
  runs "quiet", and the processor was perhaps never asleep. So this hypothesis is **not tested** for a quiet computer.
- **Open:** the same nine runs with a load below 0.5. The runs "quiet" must then be near 341 ms, or the load is not the
  cause of the difference.

## 2026-12-26: one hour of random inputs for each fuzz program

[LAPTOP] The two programs of `make fuzz` with a limit of 3600 s, commit `a0b38a3`, built with the sanitizers for memory
and for undefined behaviour. They worked at the same time and not one after the other. The numbers are in `data/fuzz.csv`.

| Program | Inputs | Coverage | Findings |
|---|---|---|---|
| decoders, one datagram | 12 769 970 | 517 of 3141 | 0 |
| linker and report, a sequence of datagrams | 12 598 390 | 1028 of 3228 | 0 |

Coverage is the number of places in the code that at least one input reached. The total also has the code of the other
source files and of cJSON, which are in the same program. "No finding" is not a proof that there is no error: it
says that these inputs found none.

## 2026-12-26: a review of the bench scripts, and other computers

A review of the scripts and tests on other computers found these faults. None of them changed a stored result:

- **Programs and delays that stayed.** SIGTERM to `run.sh` or to `link.py` only did not stop the simulated gateway, or the
  emulator and its capture. After an error in `run.sh smoke`, the delay of 380 ms stayed. In a folder with a special
  character in its path, `run.sh` waited for ever for the DNS server or for the bridge.
- **Language.** In French, `awk` writes `3,4` and reads `2.2` as 2, so the captures were too short. The results come from a
  computer in English.
- **Ubuntu 24.04** permits no network namespace to a normal user: three new tests are skipped there, and `elora.sh` gives the
  cause and the command.
- **A folder with a space in its path:** two tests failed. The program and the scripts were right.

The new stop functions were then checked on the real bench: `run.sh diagnose` and `run.sh smoke` are good. A run at 600 ms with the
bridge on the gateway gave 10 uplinks in RX2, as in the trial, and no program stayed. `run.sh refused` passed. At 412 ms it had
5 `TOO_LATE` for RX2, and on 25 December 4 and 1 `TOO_EARLY`: this delay is near the limit between the two texts.

## 2026-12-26: a trial of each setting that was new for the bench

[LAPTOP] `bench/run.sh campaign pilot6`, commit `17d7b45`: 12 short runs, each one good at the first attempt. It is not a
result: 10 uplinks, or one minute with random times. The load was near 2, and `p` was 314 to 316 ms (320 ms in the run with
random delays), not the 341.6 ms of the predictions. So "expected" is the equation with the `p` of the run. For the runs with random times, and for the
losses, it is the published rate.

| Run | Expected | Measured | `p` 50 % |
|---|---|---|---|
| 50 ; 150 ms, better signal on the slow link | RX1 | 10 RX1 | 314.9 ms |
| 250 ; 460 ms, better signal on the slow link | RX1, by the fast link | 10 RX1 | 314.7 ms |
| 290 ; 470 ms, equal signal | half RX1, half `LOST` | 6 RX1, 4 `LOST` | 314.0 ms |
| 290 ; 470 ms, equal signal, priority 100 and 1 | 99 % RX1 | 10 RX1 | 315.3 ms |
| 100 ms up, 510 ms down | RX1 | 10 RX1 | 314.8 ms |
| 510 ms up, 100 ms down | RX1 | 10 RX1 | 315.4 ms |
| 400 ms, random with 40 ms | 68 % RX2, else `LOST` | 8 RX2, 2 `LOST` | 320.0 ms |
| 500 ms, each frame two times | `LOST`, then no order | 10 `LOST`, 10 without an order | 315.9 ms |
| 100 ms, loss 5 % | 90 % RX1, else no order | 10 RX1 | 313.8 ms |
| 100 ms, 10 devices, only RX1 | 95.9 % accepted | 29 of 30 | 315.3 ms |
| 100 ms, 50 devices, SF9, half duplex | not received 22.6 %, accepted 74.8 %, transmitted 74.8 % | 24.0, 73.3 and 73.3 % of 150 | 315.0 ms |
| 380 ms, 50 devices, SF12, half duplex | not received 52.4 %, accepted 38.0 %, transmitted 17.3 % | 50.7, 38.7 and 17.3 % of 150 | 314.3 ms |

- **Losses:** in the trial, no datagram was lost, so it did not show that the loss works. The same setting with 50 uplinks
  (`run.sh one`): 46 in RX1 (92 %) and 4 without an order (8 %), predicted 90.2 and 9.8 %. 7 uplinks have no `PUSH_ACK`.
- **Two directions:** `-d` gives a round trip of 610.5 ms for both runs (median). The prediction is 610.8 ms.
- **Reports of the gateway:** between the two reports of each run, `rxnb` and `txnb` are exactly the numbers of the
  tool: 39 and 11 at SF12, 55 and 52 at SF9. At SF12, the gateway accepted 16 more orders than it transmitted, and the
  tool names the same 16.
- **Alarms:** the repeated frames give no alarm. This is correct: a device that sends its newest frame again is normal
  (specification, section 12). The transmit time of `-a -s` is that of the log of the gateway, 30.032 s. No capture of
  the bench has shown an alarm.
- **Analysis:** `analyse.py` and `causes.py` read real files of E2, E8 and E11 to E16 (`bench/trial.py`, with the
  runs of `pilot2` and `pilot6`).

With `p` near 315 ms, E12 gives 100 % in RX1, and the published range ends at 96 %. This is a property of `p`, and the
prediction does not change.

**One correction before E14.** `campaign.py` refuses a run if the median of `p` is not in 300 to 400 ms. With random delays,
`p` also contains them, and the median of 50 uplinks has a standard error of 10 ms. With `p` = 315 ms, 7 % of the good
runs would be refused, and always those with the shorter delays. The range is now 3 standard errors wider for these runs
only: 269 to 431 ms. No run was refused for this reason.

## 2026-12-27: the first 119 runs of experiment E4, and a faster server

**The prediction of E4 is wrong by 15 ms, because the server is faster than in `e0`. The equation is right.** [LAPTOP]
`bench/run.sh campaign e4`, `R` = 5 s in the region and in the devices: 119 of its 170 runs, 5950 uplinks. One run is from 26
December, 06:35 UTC, the others from the next night, between 23:35 and 04:10 UTC. The other 51 runs follow, with the same list.
The files are in `data/e4/`.

| Limit | Measured, interval at 95 % | Predicted, interval | Equation with the `p` of these runs |
|---|---|---|---|
| RX1 | 2322.1 ms, 2321.9 to 2322.3 | 2307.2 ms, 2300.4 to 2314.2: **not in the interval** | 2320.3 ms, difference 1.8 ms, confirmed (limit 2.5 ms) |

- **`p`:** the median is 315.4 ms, and it was 341.6 ms in `e0`. The medians of the runs go from 314.2 to 316.1 ms, much more
  equal than in `e0` (327.7 to 355.3 ms). So `p` is not in the range of `e0` (rule 6).
- **The 1.8 ms** come mainly from the steps of 5 ms between the delays. With the `p` of these runs in the equation, and the same
  interpolation between 2320 and 2325 ms, this effect alone is 1.2 ms.
- **RX2 never helps** with `R` = 5 s in the region and in the devices, as predicted: 0 of 5950 uplinks.

**The two states of the server.** `p` was near 341 ms from 24 December, 21:06 UTC, to 25 December, 11:56 UTC (`e0`, `e1`). Since
26 December, 06:35 UTC, it is between 311 and 320 ms in each measurement (`server-load`, `pilot6`, `e4`, and the first runs of
`e2` and `e3`). Between these two moments there is no measurement. What is known:

- **Not the load.** On 26 December, this question was open: a load below 0.5 was missing. On 27 December, the first runs of `e2`
  and `e3` had a load of 0.0 to 0.4, and their `p` was 312 to 315 ms. So a quiet computer does not make `p` longer.
- **Not a restart, and not the versions.** `p` is the same before and after a restart of the computer on 27 December. The kernel
  and the images of the server are the same in `e1` and in `e4`. The scripts of the bench changed between the two, but the
  network alone is faster too (next point). The log of Windows shows no change of the power supply or of the energy plan between
  the two states.
- **Each step of the server is faster**, not only the writes to the disk. The medians of `data/e0/steps.csv` and of the three
  quiet runs of `data/server-load/`: from a to b 17.0 and 6.5 ms, from b to c 106.7 and 102.4 ms (with a wait of 100 ms), from c
  to d 7.3 and 3.1 ms, from d to e 0.15 and 0.05 ms. The round trip of the network at 0 ms is also shorter: 0.18 ms in `e0` and
  0.04 ms in `e4`.
- **The cause is not known.** The computer or its virtual machine is faster, not only ChirpStack.

**Consequence.** The other experiments with ChirpStack get a second set of predictions, from these 119 runs: section 19 of the
specification and `data/p-315/`. No run of their campaigns exists at this time. The delays near the limits also moved in their
lists, else the new limits would be outside the small steps. For E12, the sum of the two directions is now 642 ms: with 610 ms,
all the uplinks would be in RX1. The published predictions stay as they are. A new experiment, E20, is E1 again near its two limits: the
same computer with another `p`. The equation says that its limits move by 13.7 and 7.3 ms.

## 2026-12-27: the time of the second server, campaign e0-tts

[LAPTOP] `bench/run.sh campaign e0-tts`, commit `0418a16`: 6 runs of 55 uplinks with The Things Stack 3.37.0, at 0 and 100 ms, between
17:20 and 17:35 UTC. Each run was good at the first attempt, and all the 330 uplinks got their order in RX1. The files are in
`data/e0-tts/`.

- **`p`**, without the first 5 uplinks of each run: 300 values from 404.4 to 505.9 ms, median 453.4 ms. The medians of the runs
  go from 450.6 to 459.5 ms.
- **The distribution is flat**, as the source code says (F26): the server looks at its timers each 100 ms. In five equal parts of
  this range, there are 62, 61, 60, 62 and 55 values. The first trial on another computer had 408 to 509 ms.
- **`e`** is 0.28 ms and **`k`** 0.18 ms, near the values of `e4`.

So the predictions of E17 and E19 are ready: the sections 15 and 17 of the specification. The table of E18 (section 16) does not
change: it comes from trial runs with the emulator, and `p` has the same range here.

## 2026-12-27: the clock of the laptop, and a clone on a network share

**The clock.** [LAPTOP] Between 15:40 and 16:23 UTC, the check of the clock refused each run. The clock ran 2.8 % too fast and
jumped back by 0.5 to 1 s, each 32 s. All the distributions of WSL share one clock. A second distribution (Ubuntu 24.04) was
running, and its service `systemd-timesyncd` set the clock to the time of the internet. WSL set it to the time of Windows, which
was 0.42 s ahead. After the stop of this distribution, a test of 45 s found no jump and a speed error of 1 ppm. No stored run is
concerned: the campaign measures these runs again.

**The network share.** On a server of the school, `bench/second_machine.sh measure` stopped at its first capture: `tcpdump:
Permission denied`. The home folder is on a network share, where root has no right to write, and `tcpdump` makes its file as
root. With a clone on a local disk of the same server, the measurement started. The script now checks this before the build.

## 2026-12-27: the second method for all the limits

`bench/secondary.py` measures how much time was left for each uplink when its order arrived. Until now it was used for E1 only. The
new option `--experiment NAME` uses it for each experiment about the delay: the runs at most 21 ms from the measured limit, and
the value of `k` of the state of the server (0.70 ms in `e0` and `e1`, 0.14 ms since 26 December). For E1 the result is the same
file, byte for byte. For E4 (`data/e4/secondary.csv`):

- the gateway needs 42.79 ms, and `m` + `k` is 42.64 ms: confirmed;
- the limit of RX1 is **2320.84 ms** (2320.68 to 2320.99). The equation with the `p` of these runs gives 2320.3 ms. With their `e` and
  `k` too (0.20 and 0.14 ms), it gives 2320.9 ms.

So the equation is right to 0.1 ms if each of its values comes from the same runs. The published method has a difference of 1.8 ms: 1.2 ms
come from its steps of 5 ms (it draws a straight line between 2320 and 2325 ms), and 0.6 ms from the older `e` and `k` in the
prediction. The published method stays the main result.

## 2026-12-27: why the server has two speeds

**The server is fast when the computer is already awake. When the computer rests, each program needs more time.** The two states
of the server, 341 and 315 ms, are both in E1. The histogram of the 11 500 values of `p` in E1 has two peaks: 315 ms, with 17.5 % of
the uplinks below 320 ms, and 345 ms. In E4, 95.7 % are below 320 ms.

**The fast answers of E1 have a rhythm** (`bench/rhythm.py data/e1`, `data/e1/rhythm.csv`): they come back every **12.51 s, for
about 2.2 s**. The times of all the uplinks, put into one period:

| Moment in the period | `p`, median | below 320 ms | `k`, median |
|---|---|---|---|
| in the middle of the fast part | 314.9 ms | 92.8 % | 0.17 ms |
| 3 s before or later, and farther | 344 to 346 ms | 1 to 3 % | 0.86 to 0.91 ms |

- **It is not ChirpStack.** `k` is the time of the gateway program, another program, which does not wait for the server. The search
  for the rhythm does not use it. It is five times shorter at the same moments, and then it has the value of E4 (0.14 ms).
- **The rhythm is not made by the uplinks.** They come every 2.2 s. In the validation runs, with one uplink every 0.7 s, two or three
  fast answers follow each other, and the period is the same: 12.5 s.
- **Another program worked at these moments.** The rhythm starts on 24 December at 23:28 UTC, during `e0`. Before, 1.2 % of the
  uplinks are fast and the load of the computer is 0.24. After it, 20 % are fast and the load is 0.46, as in E1 (0.48). A load that is 0.24
  higher is a program that works about 3 s in each period of 12.5 s. Its name is not known.
- **All the steps are slower at rest**, also those without the disk (entry above: 17.0 and 6.5 ms, 0.15 and 0.05 ms). The most
  probable reason is the energy saving of the processor, which slows down when nothing runs.

**What this explains.** (1) The end of the curve RX1 in E1: at 320 ms, 14 % of the answers were still in RX1, and the prediction
was 3 %. These are the fast answers. There were fewer in `e0` (5.5 %), which gave the prediction. (2) The new state since 26 December:
now something keeps the computer awake the whole time. The load of Linux can be 0, so it is outside of this distribution.

**What is not known:** which program keeps the computer awake since 26 December. The round trip of a `ping` on the bench shows the state
in some seconds: 0.18 ms at rest, 0.04 ms awake.

**For a real server:** a server with little work can answer later than a busy one. On this laptop the difference is 30 ms, and it
costs 15 ms of the delay that the link can have.

## 2026-12-27: the second computer, experiment E6

[SCHOOL] A server of the university: Debian 13 in an LXC container on Proxmox VE, processor AMD EPYC 9554, 4 CPUs, version `0418a16` in a new
clone. `bench/second_machine.sh check`: PASS (build, tests, then the predictions, the tables and the figures again. The 1027 files of
`data/` are all equal). Then `bench/second_machine.sh measure`: 84 runs, 4200 uplinks, from 16:04 to 18:59 UTC.

| Window | Measured limit | Equation with the `p` of this computer | Difference | Permitted (section 18) |
|---|---|---|---|---|
| RX1 | 322.5 ms | 322.6 ms | -0.1 ms | 4.0 ms |
| RX1 or RX2 | 412.5 ms | 410.7 ms | +1.8 ms | 2.0 ms |

- **The time of the server is another one, and the equation is right again.** `p` is 310.8 ms here (medians of the runs: 310.3 to 311.2 ms),
  and 341.5 ms in E1. The limits of E1 are 307.6 and 402.8 ms.
- **The change is sharp.** 150 of 150 uplinks are in RX1 at 320 ms, and 0 of 150 at 325 ms. 149 of 150 are in RX2 at 410 ms, and 0 at 415 ms.
  So the limits of this table are not more precise than the steps of 5 ms. With the other times of this computer too (`e` 0.13, `k` 0.20 and
  `p2` 0.41 ms) the equation gives 323.2 and 411.5 ms, between the two delays of each step.
- **It confirms where the width of the curves in E1 comes from.** On this computer 90 % of the values of `p` are between 309.3 and
  312.2 ms, and in E1 they are between 314.1 and 357.9 ms. The rate of RX1 needs 29 ms of delay in E1 to go from 90 to 10 %, and less than
  5 ms here.
- The second method (`secondary.py`) cannot say more: no order had a time between 41.3 and 46.6 ms, and the gateway needs 42.6 ms. The
  program says this now. Before, it said "NOT confirmed" for such data.

## 2026-12-27: two more hours of random inputs

The two programs of `make fuzz` again, with the version that is on GitHub (`cba9219`), on another computer with another version of clang, 7000 s
for each one. 12 248 728 inputs for the decoders and 14 133 557 for the linker and the report: no finding. With the hour of 26 December, this is
51.7 million inputs. The numbers are in `data/fuzz.csv`.

## 2026-12-27: the other experiments move to the second computer

**Decision.** E3, E5 and E7 to E16 are measured on the server of the school, and not on the laptop. The laptop travels, and the speed of its
server changes (entry above). The server of the school measures day and night, and its times are more equal: in E6, 90 % of the values of
`p` are in an interval of 2.9 ms. E1, E2, E4, E20 and the experiments with the other servers (E17 to E19) stay on the laptop.

**Consequence.** `p` is 310.8 ms there, so there is a third set of predictions, from the 84 runs of E6: section 20 of the specification
and `data/p-311/`. No run of E5, E7, E9 to E15 and E21 exists at this time. As before, `bench/analyse.py` compares a campaign with the set
whose `p` is nearer to its own. E3, E8 and E16 keep their predictions: their delays are not near a limit.

- **E21** is new: E1 again near its two limits, with the list of E20. It is the reference for the limits of E5, E7, E9, E10 and E13,
  which must come from the same computer.
- **E12:** the sum of the two directions is now 646 ms. With 642 ms, nearly all the uplinks would be in RX1 for the three settings, and the
  experiment would show nothing.
- **E3** had started on the laptop: 5 of its 30 runs. All its runs are measured again on the server of the school.

## 2026-12-27: the laptop is slower again, for 20 minutes

[LAPTOP] At 19:22 UTC, `p` changed from 315 to 334 ms, at the same minute as the start of a VPN on this computer. It stayed high
until the end of the measurements at 19:40: seven runs, five of E4 (321 to 334 ms) and two of E2 (317 and 333 ms). It is not proven that the VPN is the cause.

- **No check of a run saw it.** They compare the packets, the log of the gateway and the events of the server, and a slower server breaks none of them.
- **The five runs of E4 are measured again**, because a limit needs one value of `p`. They are complete, and they are not deleted:
  `data/refused.csv` has their numbers. Each one agrees with the equation. With `p` = 321.4 ms, for example, the limit is 2317.9 ms, and at
  2310 ms 43 of 50 orders were in time.
- **The two runs of E2 stay.** At 100 and 380 ms, the rate does not depend on `p`.

**Two protections since 23:43 UTC.** (1) `bench/background.py processor`, a loop with the lowest priority, keeps the processor of the laptop
awake during its measurements. `data/speed.csv` has the time of a fixed calculation each 15 s. (2) In an experiment near a limit, a run whose median of `p`
is more than 3 ms from the median of the other runs is measured again on the laptop. The normal difference is much smaller: 1.2 ms at the most in 142 runs of E4.

With the loop, `p` is 314.1 ms (35 runs, 313.7 to 315.3 ms). Before, it was 315.2 ms. So the loop makes the server 1.1 ms faster, and the limit of RX1 moves by 0.6 ms.

## 2026-12-28: short trials on the second computer, before the long measurements

[SCHOOL] The settings of E5 and E7 to E15 had their trials on the laptop only. 35 hours of measurements start now on the other computer, so
each setting ran there one time first: 19 runs (lists `pilot2`, `pilot6` and `check`). All of them finished at the first attempt, and each
result is the calculated one: a gateway that is deaf while it transmits, the bridge on the gateway, two gateways with both priorities, two different directions, a random delay,
repeated frames, losses, only RX2, `R` = 5 s.

## 2026-12-28: results of E2, E3, E4 and E16

**E4, `R` = 5 s, complete:** 170 runs, 8500 uplinks. No answer is lost from 0 to 1000 ms. The limit is 2322.2 ms. The prediction with the old `p` was
2307.2 ms, so it is wrong by 15 ms, and the equation with the new `p` (315.2 ms) gives 2320.4 ms. The second method gives 2320.95 ms: the difference comes mostly from
the step of 5 ms between two delays.

**E2, losses:** 40 runs, 2000 uplinks. All the nine independent rates have the prediction in their Wilson interval.

| Delay | Loss in each direction | Accepted, measured | Accepted, model |
|---|---|---|---|
| 100 ms | 1, 5, 10 % | 96.8, 90.4, 83.2 % | 98.0, 90.2, 81.0 % |
| 380 ms | 1, 5, 10 % | 94.4, 81.6, 61.2 % | 96.1, 81.5, 65.6 % |

**E3, several devices, on the second computer:** 30 runs, 9150 uplinks. The six rates of the transmitted answers are in the interval of the simulation, in each run.

| Delay | Devices | Accepted by the gateway | Transmitted, measured | Transmitted, simulation |
|---|---|---|---|---|
| 100 ms | 1, 10, 50 | 100, 98.8, 80.5 % | 100, 97.2, 59.0 % | 100, 97.9, 59.0 % |
| 380 ms | 1, 10, 50 | 100, 92.1, 73.4 % | 100, 63.7, 24.7 % | 99.8, 63.1, 24.6 % |

- **Where the answers go**, with 50 devices and 380 ms: of 3750 answers, the gateway refuses 997 (`COLLISION_PACKET`), it accepts 1825 and then drops them
  without a message because the radio is busy, and it transmits 928.
- **The rate of the accepted orders depends on `p`**, and it has no published interval. The file of the prediction says 79.1 % for 50 devices and 380 ms, with `p` = 341.6 ms. The same
  simulation with the `p` of the second computer (`bench/load.py data/e6/runs`) says 74.0 %, and 73.4 % are measured. The rate of the transmitted answers does not depend on `p`: 24.6 and 24.5 %.

**E16, a frame that comes two times:** 4 runs, 80 frames. The repeated frame never gets an order, also when the first answer was lost: 12 of 12 rates as predicted.

## 2026-12-28: results of E20 and E21, the direct test of the equation

The same experiment as E1 near its two limits, two times: on the laptop, whose server is faster since 26 December, and on the second computer.
80 runs and 4000 uplinks each.

| Experiment | Window | Published prediction | Measured, interval at 95 % | Equation with the `p` of the experiment | Second method |
|---|---|---|---|---|---|
| E20, `p` = 314.0 ms | RX1 | 320.9 ms (318.4 to 323.4) | 321.3 ms (321.2 to 321.4) | 321.6 ms | 321.50 ms |
| | RX1 or RX2 | 410.3 ms (408.8 to 411.8) | 410.9 ms (410.8 to 411.0) | 410.6 ms | 410.60 ms |
| E21, `p` = 310.9 ms | RX1 | 323.2 ms (320.7 to 325.7) | 323.0 ms (323.0 to 323.0) | 323.1 ms | 323.05 ms |
| | RX1 or RX2 | 411.5 ms (410.0 to 413.0) | 411.0 ms (411.0 to 411.0) | 411.5 ms | 411.42 ms |

- **The limits moved as the equation says.** Section 19 announced 13.7 ms more for RX1 and 7.3 ms more for RX1 or RX2. The limits of E20 are 13.7 and 8.1 ms above those of E1.
- **The four limits are in their intervals.** In E21, all the 160 rates are too. In E20, 154 of 160 are: the six others are at 322 and 410 ms, the last delays before the two limits.
  There, `p` = 314.0 ms and not 315.4 ms as in the prediction is enough to change a rate from 6.5 to 27.6 %.
- **The interval of E21 has no width.** The passage is shorter than the step of 2 ms: 99.2 % in RX1 at 322 ms, and 2.4 % at 324 ms. The second method does not depend on the step.

**One attempt of E21 failed before its first packet, and the next one was good.** `bench.sh up` said that the address of the bench did not exist, and it existed.
The check was `ip ... | grep -q`: `grep -q` ends when it finds the line, and if `ip` still writes, the system stops it with an error (SIGPIPE). With `pipefail`,
the check then fails. With 13 addresses, 5 of 3000 checks failed. No result is concerned, because the check comes before the measurement. Three scripts had this
error, and two tests now have a long list of addresses.

## 2026-12-28: result of E13, the bridge on the gateway

| Experiment | Window | Published prediction | Measured, interval at 95 % | Equation with the `p` of the experiment | Second method |
|---|---|---|---|---|---|
| E13, `p` = 311.1 ms | RX1 or RX2 | 823.0 ms (820.5 to 825.5) | 822.6 ms (822.2 to 823.2) | 822.9 ms | 822.94 ms |

- **The place of one program doubles the delay that the link can have.** E21 and E13 have the same computer, the same server, the same gateway and the same RX1 delay.
  With the bridge near the server, the limit is 411.0 ms. With the bridge on the gateway, the refusal does not cross the link, and the limit is 822.6 ms.
- 80 runs, 4000 uplinks, no refused attempt. 159 of 160 rates of a run are in their interval. The other one is at 823 ms, the delay of the limit: 12 answers of 50
  in time, and the interval begins at 28 %. Its `p` is 311.5 ms, the largest of the five runs of this delay. There, 0.7 ms more changes the count from 24 to 12.

## 2026-12-28: results of E17 and E19, the server The Things Stack

| Experiment | Window | Published prediction | Measured, interval at 95 % | Equation with the `p` of the experiment | Second method |
|---|---|---|---|---|---|
| E17 | end of RX1 | 251.8 ms (247.1 to 255.7) | 252.8 ms (251.4 to 254.2) | 252.8 ms |  |
|  | start of RX2 | 513.9 ms (504.5 to 521.8) | 514.4 ms (513.1 to 515.8) | 515.9 ms |  |
|  | end of RX2 | 751.8 ms (747.1 to 755.7) | 752.1 ms (751.4 to 753.0) | 752.8 ms |  |

- **E17**: 140 runs, 7700 uplinks, 0 refused attempts, `p` = 451.4 ms (runs: 444.4 to 460.7). 535 of 560 rates of a run are in their interval, and 107 of 112 settings have all their runs in it.

**E19**: 45 runs, 2475 uplinks, 0 refused attempts, `p` = 451.5 ms (runs: 445.0 to 457.6). 160 of 180 rates of a run are in their interval, and 32 of 36 settings have all their runs in it. Measured rate, and in parentheses the published prediction or its interval:

| Delay | RX1 | RX2 | LOST | No order | Lost, RX2 was possible |
|---|---|---|---|---|---|
| 200 ms | 100.0 % (100.0) | 0.0 % (0.0) | 0.0 % (0.0) | 0.0 % (0.0) | 0.0 % (0.0) |
| 250 ms | 56.8 % (45.2 to 61.6) | 33.6 % (27.6 to 45.6) | 9.6 % (5.6 to 14.8) | 0.0 % (0.0) | 9.6 % (9.3) |
| 300 ms | 0.0 % (0.0) | 100.0 % (100.0) | 0.0 % (0.0) | 0.0 % (0.0) | 0.0 % (0.0) |
| 350 ms | 0.0 % (0.0) | 100.0 % (100.0) | 0.0 % (0.0) | 0.0 % (0.0) | 0.0 % (0.0) |
| 400 ms | 0.0 % (0.0) | 100.0 % (100.0) | 0.0 % (0.0) | 0.0 % (0.0) | 0.0 % (0.0) |
| 450 ms | 0.0 % (0.0) | 99.2 % (100.0) | 0.0 % (0.0) | 0.8 % (0.0) | 0.0 % (0.0) |
| 500 ms | 0.0 % (0.0) | 99.6 % (100.0) | 0.0 % (0.0) | 0.4 % (0.0) | 0.0 % (0.0) |
| 600 ms | 0.0 % (0.0) | 100.0 % (100.0) | 0.0 % (0.0) | 0.0 % (0.0) | 0.0 % (0.0) |
| 700 ms | 0.0 % (0.0) | 100.0 % (100.0) | 0.0 % (0.0) | 0.0 % (0.0) | 0.0 % (0.0) |

- **The model of the second server is right.** Its three limits are in their intervals, 0.3 to 1.0 ms from the published prediction. From 253 to 514 ms, the server loses
  most of the answers although RX2 was possible.
- **One line is the cause.** With the complete round trip in the scheduler and not one half (`bench/tts/full-rtt.patch`), the gateway refuses no order between 300 and 700 ms.
- The first five uplinks of each run do not count in the table and in the limits, as published before: the server uses the round trip only with five values (F26).

**Seven uplinks of 10,175 got no order, and the model does not predict this.** Their delays are 350, 450 (two), 500, 650, 775 and 850 ms, and the tool and the log of the
gateway agree. `p` of this server has a cycle: it grows by 12 ms from one uplink to the next, and after 100 ms it starts again (F26). All the seven are where the cycle starts again.
The uplink before has a `p` of 31 to 46 ms more than the median of its run, and the one after of 33 to 45 ms less. The source code explains it (new fact F30): if Redis answers less
than 1 ms before the time of an order, the server asks for one more wait below 1 ms. `go-redis` 9.18.0 writes this wait as 0, and for Redis 0 has no end. The order then waits for
the next uplink. The library corrected this on 13 November 2026 (pull request 4292, version 9.24.0), and the server still asks for 9.18.0. No conclusion changes: the effect is
0.07 % of the uplinks, and it does not depend on the delay of the link.

## 2026-12-28: result of E15, a gateway that cannot receive while it transmits

**E15**: 40 runs, 18000 uplinks, 0 refused attempts, `p` = 310.7 ms (runs: 310.3 to 311.2). 115 of 120 rates of a run are in their interval, and 23 of 24 settings have all their runs in it. Means outside: 380 ; 50 ; 9 not_received 24.5 % and not 24.9 to 27.5 %. Measured rate, and in parentheses the published prediction or its interval:

| Delay | Devices | SF of RX2 | Uplinks not received | Accepted | Transmitted |
|---|---|---|---|---|---|
| 100 ms | 10 | 9 | 5.2 % (3.1 to 6.3) | 94.5 % (93.6 to 96.8) | 94.5 % (93.6 to 96.8) |
| 100 ms | 10 | 12 | 7.5 % (4.7 to 8.2) | 91.6 % (91.3 to 95.0) | 90.9 % (90.3 to 94.4) |
| 100 ms | 50 | 9 | 22.5 % (21.6 to 23.7) | 74.9 % (73.8 to 75.9) | 74.9 % (73.8 to 75.9) |
| 100 ms | 50 | 12 | 37.9 % (35.6 to 38.7) | 55.7 % (55.0 to 58.0) | 49.3 % (48.0 to 51.5) |
| 380 ms | 10 | 9 | 6.7 % (6.2 to 10.0) | 86.3 % (83.9 to 88.4) | 83.9 % (82.0 to 86.6) |
| 380 ms | 10 | 12 | 27.9 % (25.8 to 31.3) | 67.5 % (64.2 to 69.6) | 49.7 % (46.2 to 50.0) |
| 380 ms | 50 | 9 | 24.5 % (24.9 to 27.5) | 56.9 % (55.3 to 57.3) | 52.3 % (50.8 to 52.8) |
| 380 ms | 50 | 12 | 51.5 % (50.8 to 54.2) | 36.0 % (34.7 to 37.0) | 17.5 % (16.9 to 17.7) |

- 115 of 120 rates of a run are in their interval, and 23 of 24 means. The mean outside is 24.5 % of uplinks not received, and its interval begins at 24.9 %
  (50 devices, 380 ms, RX2 with SF9). With 24 comparisons at 95 %, at least one outside happens in 71 % of the cases.
- **A slow link also costs uplinks.** With 50 devices at 380 ms, the gateway does not receive 51.5 % of them if RX2 uses SF12, the default, and 24.5 % if it uses SF9.

## 2026-12-28: results of E18, the emulator of another team

**E18**: 12 runs, 960 uplinks, 0 refused attempts, `p` = 452.0 ms (runs: 445.4 to 461.0).

| Added delay | Runs | Uplinks | RX1 | RX2 | Lost | No order | Lost, RX2 was possible | Orders with the right sign of the margin | Waiting time in the gateway, median ; maximum |
|---|---|---|---|---|---|---|---|---|---|
| 0 ms | 3 | 232 | 99.6 % | 0.4 % | 0.0 % | 0.0 % | 0.0 % | 232 of 232 | 4.9 ; 10.0 ms |
| 250 ms | 3 | 220 | 48.6 % | 2.3 % | 48.6 % | 0.5 % | 48.6 % | 198 of 219 | 5.3 ; 61.1 ms |
| 350 ms | 3 | 258 | 0.0 % | 0.4 % | 99.6 % | 0.0 % | 99.6 % | 258 of 258 | 4.4 ; 17.8 ms |
| 600 ms | 3 | 250 | 0.0 % | 70.8 % | 6.4 % | 22.8 % | 6.4 % | 193 of 193 | 5.4 ; 85.5 ms |

- **All the rates are in the ranges of section 16**, and also the statements about the wait in the gateway. The two results that show a wrong
  explanation did not come: no order for RX1 was accepted at 350 ms, and the margin minus the wait of a refused order is 4.5 ms at the most.
- At 250 ms, the gateway refused 21 orders with a positive margin, up to 31.5 ms. With the margin minus the wait, one limit separates all the 902
  orders: the refused ones up to 4.5 ms, the accepted ones from 5.8 ms.
- **The 57 uplinks without an order at 600 ms:** the answer before still occupies the radio. If the window RX2 of an uplink opens less than 1.26 s after
  the start of another answer, there is never an order. After 2.0 s, there is always one. Between them, it depends on the length of that answer. 232
  uplinks have an answer before them, and all agree.
- At 600 ms, 15 of the 16 lost answers are among the first five uplinks of a run. The other one (`d600-r2`, uplink 42) comes from the wait in
  the gateway: the next uplink waited 85 ms there, so the clock of the server was late by 85 ms more than usual, and the server took RX1.
- One uplink at 250 ms got no order (`d250-r2`, uplink 15). Its cause is not known: no other answer is near, and the cause of section C.7 of the report
  does not agree with the uplink after it.

## 2026-12-28: how does The Things Stack choose the window? The answer of the traffic alone

This analysis is new. It was written after the measurements, so it has no published prediction (`bench/tts/rule.py`, `data/rule.csv`,
`figures/rule.svg`). For each order, the capture gives the window and the time that was left before RX1 when the order left the server.

| Experiment | Orders after five round trips | Factor of the round trip, nothing known | Constant, with the factor of the source code |
|---|---|---|---|
| E17, the official server | 6996 | 0.498 to 0.508 | 32.55 to 32.74 ms (factor 1/2) |
| E19, one line changed | 2247 | 0.634 to 9.7 (the two windows exist at one delay only) | 32.52 to 32.83 ms (factor 1) |
| E18, the traffic of another team | 841 | 0.256 or more | 22.13 to 42.23 ms (factor 1/2) |

- **One line separates all the 6996 orders of E17**, and its factor is one half of the round trip. The source code says one half plus 32.5 ms (F24). The round
  trip of the server contains also the time of the gateway program, which can explain the 0.05 to 0.24 ms.
- **The rule of E17 gives the orders of the two others.** E19 needs the complete round trip and the same constant, so the change of the server changed the factor
  and nothing else. In E18, 834 of 841 orders follow the rule. The 7 others are for RX2, because an older answer occupies the radio at the start of RX1.
- E18 shows also that the clock of the server comes from the last uplink that arrived (F23): with the own uplink of each order, one order is wrong.

## 2026-12-28: results of E8, load and windows

**E8**: 30 runs, 13500 uplinks, 2 refused attempts, `p` = 310.6 ms (runs: 310.3 to 311.2). 30 of 30 rates of a run are in their interval, and 6 of 6 settings have all their runs in it. Measured rate, and in parentheses the published prediction or its interval:

| Delay | Devices | `rx_window` | SF of RX2 | Accepted | Transmitted |
|---|---|---|---|---|---|
| 100 ms | 10 | 0 | 9 | 99.6 % (99.9) | 99.6 % (99.6 to 100.0) |
| 100 ms | 10 | 1 | 12 | 95.2 % (95.9) | 95.2 % (94.5 to 97.3) |
| 100 ms | 50 | 0 | 9 | 93.0 % (93.0) | 93.0 % (92.1 to 93.9) |
| 100 ms | 50 | 1 | 12 | 81.5 % (82.1) | 81.5 % (81.1 to 83.1) |
| 380 ms | 10 | 0 | 9 | 92.5 % (95.1) | 89.9 % (88.8 to 93.1) |
| 380 ms | 50 | 0 | 9 | 73.1 % (79.1) | 65.9 % (65.8 to 67.6) |

- 30 of 30 rates of a run are in their interval. With RX2 at SF9, 50 devices at 380 ms get 65.9 % of their answers, and 24.7 % with SF12 (E3).
- Without RX2, 50 devices at 100 ms get 81.5 % of their answers, and 59.0 % with RX2 at SF12 (E3): a long answer in RX2 costs more answers than it saves.
- The accepted orders have no published interval. At 380 ms, the bridge accepts 73.1 %, and the file of the prediction says 79.1 % for the older `p`
  of 341.6 ms. The entry about E3 explains it: this rate depends on `p`, and the transmitted rate does not.
- Two attempts were refused and measured again: the server used an older token (F16).

## 2026-12-29: results of E5, E7, E9 and E10, the settings of an operator

| Experiment | Window | Published prediction | Measured, interval at 95 % | Equation with the `p` of the experiment | Second method |
|---|---|---|---|---|---|
| E5 | RX1 | 328.2 ms (325.7 to 330.7) | 328.5 ms (328.3 to 328.7) | 328.2 ms | 328.14 ms |
|  | RX1 or RX2 | 414.0 ms (412.5 to 415.5) | 413.9 ms (413.6 to 414.3) | 414.0 ms | 413.95 ms |
| E7 | RX2 | 823.2 ms (820.7 to 825.7) | 823.0 ms (823.0 to 823.0) | 823.1 ms | 823.09 ms |
| E9 | RX1 | 323.2 ms (320.7 to 325.7) | 322.6 ms (322.5 to 322.6) | 323.2 ms | 323.14 ms |
|  | RX1 or RX2 | 411.5 ms (410.0 to 413.0) | 412.4 ms (412.4 to 412.5) | 411.5 ms | 411.45 ms |
| E10 | RX1 | 398.2 ms (395.7 to 400.7) | 398.6 ms (398.5 to 398.7) | 398.1 ms | 398.09 ms |
|  | RX1 or RX2 | 449.0 ms (447.5 to 450.5) | 449.0 ms (449.0 to 449.0) | 449.0 ms | 449.03 ms |

- **E5**: 115 runs, 5750 uplinks, 1 refused attempt, `p` = 310.8 ms (runs: 310.3 to 311.3). 230 of 230 rates of a run are in their interval, and 46 of 46 settings have all their runs in it.
- **E7**: 125 runs, 6250 uplinks, 0 refused attempts, `p` = 311.0 ms (runs: 310.4 to 311.6). 249 of 250 rates of a run are in their interval, and 49 of 50 settings have all their runs in it.
- **E9**: 100 runs, 5000 uplinks, 0 refused attempts, `p` = 4310.9 ms (runs: 4310.4 to 4311.4). 200 of 200 rates of a run are in their interval, and 40 of 40 settings have all their runs in it.
- **E10**: 115 runs, 5750 uplinks, 0 refused attempts, `p` = 160.9 ms (runs: 160.5 to 161.5). 230 of 230 rates of a run are in their interval, and 46 of 46 settings have all their runs in it.

- **The seven limits are in their intervals.** The reference is E21, with the same computer: 323.0 ms and 411.0 ms.
- **E5:** a gateway that needs the order 10 ms later moves the two limits by 5.5 ms and 2.9 ms. The equations say 5.1 and 2.5 ms, with the `p` of the two
  experiments. This change has the size of an error of measurement in other methods, so it needs steps of 1 or 2 ms.
- **E7:** without the attempt in RX1, the limit is 823.0 ms, 2.0 times the limit of E21. At 816 ms, one uplink of 250 is lost: for this one message, the server needed
  16 ms more than the median, and the margin was 15 ms.
- **E9:** an RX1 delay of 5 s in the devices only changes nothing for the link, because the server waits 4 s more: `p` is 4310.9 ms.
- **E10:** 150 ms less in the server move the limits by 75.6 ms and 38.0 ms: one half and one quarter of 150 ms, as the equations say (75.0 and 37.5 ms).

## 2026-12-29: results of E11, E12 and E14, two gateways, unequal delays and random delays

**E11**: 85 runs, 4250 uplinks, 1 refused attempt, `p` = 311.1 ms (runs: 310.4 to 311.7). 255 of 255 rates of a run are in their interval, and 51 of 51 settings have all their runs in it. Measured rate, and in parentheses the published prediction or its interval:

| Delay | Delay of the second gateway | Better signal, or priorities | RX1 | RX2 | LOST |
|---|---|---|---|---|---|
| 50 ms | 150 ms | slow | 100.0 % (100.0) | 0.0 % (0.0) | 0.0 % (0.0) |
| 50 ms | 240 ms | slow | 100.0 % (100.0) | 0.0 % (0.0) | 0.0 % (0.0) |
| 50 ms | 260 ms | slow | 100.0 % (100.0) | 0.0 % (0.0) | 0.0 % (0.0) |
| 250 ms | 350 ms | slow | 100.0 % (100.0) | 0.0 % (0.0) | 0.0 % (0.0) |
| 250 ms | 380 ms | slow | 100.0 % (100.0) | 0.0 % (0.0) | 0.0 % (0.0) |
| 250 ms | 440 ms | slow | 0.0 % (0.0) | 100.0 % (100.0) | 0.0 % (0.0) |
| 250 ms | 460 ms | slow | 100.0 % (100.0) | 0.0 % (0.0) | 0.0 % (0.0) |
| 290 ms |  | alone | 100.0 % (100.0) | 0.0 % (0.0) | 0.0 % (0.0) |
| 290 ms | 330 ms | slow | 100.0 % (100.0) | 0.0 % (0.0) | 0.0 % (0.0) |
| 290 ms | 400 ms | slow | 0.0 % (0.0) | 100.0 % (100.0) | 0.0 % (0.0) |
| 290 ms | 430 ms | slow | 0.0 % (0.0) | 100.0 % (100.0) | 0.0 % (0.0) |
| 290 ms | 440 ms | slow | 0.0 % (0.0) | 100.0 % (100.0) | 0.0 % (0.0) |
| 290 ms | 455 ms | slow | 0.0 % (0.0) | 0.0 % (0.0) | 100.0 % (100.0) |
| 290 ms | 470 ms | priority | 98.0 % (97.6 to 100.0) | 0.0 % (0.0) | 2.0 % (0.0 to 2.4) |
| 290 ms | 470 ms | random | 52.4 % (43.6 to 56.0) | 0.0 % (0.0) | 47.6 % (44.0 to 56.4) |
| 290 ms | 480 ms | slow | 0.0 % (0.0) | 0.0 % (0.0) | 100.0 % (100.0) |
| 290 ms | 500 ms | slow | 100.0 % (100.0) | 0.0 % (0.0) | 0.0 % (0.0) |

**E12**: 15 runs, 750 uplinks, 0 refused attempts, `p` = 310.8 ms (runs: 310.6 to 311.2). 45 of 45 rates of a run are in their interval, and 9 of 9 settings have all their runs in it. Measured rate, and in parentheses the published prediction or its interval:

| To the server | Back | RX1 | RX2 | LOST |
|---|---|---|---|---|
| 100 ms | 546 ms | 63.6 % (46.0 to 86.0) | 36.4 % (14.0 to 54.0) | 0.0 % (0.0) |
| 323 ms | 323 ms | 61.6 % (46.0 to 86.0) | 38.4 % (14.0 to 54.0) | 0.0 % (0.0) |
| 546 ms | 100 ms | 61.2 % (46.0 to 86.0) | 38.8 % (14.0 to 54.0) | 0.0 % (0.0) |

**E14**: 20 runs, 1000 uplinks, 0 refused attempts, `p` = 310.6 ms (runs: 289.7 to 327.6). 50 of 60 rates of a run are in their interval, and 10 of 12 settings have all their runs in it. Means outside: 343 ; 40 RX1 18.0 % and not 18.8 to 29.6 %, 343 ; 40 RX2 82.0 % and not 70.4 to 81.2 %. Measured rate, and in parentheses the published prediction or its interval:

| Delay | Standard deviation | RX1 | RX2 | LOST |
|---|---|---|---|---|
| 300 ms | 40 ms | 82.0 % (74.4 to 84.0) | 18.0 % (16.0 to 25.6) | 0.0 % (0.0) |
| 343 ms | 0 ms | 0.0 % (0.0) | 100.0 % (100.0) | 0.0 % (0.0) |
| 343 ms | 40 ms | 18.0 % (18.8 to 29.6) | 82.0 % (70.4 to 81.2) | 0.0 % (0.0 to 0.4) |
| 400 ms | 40 ms | 0.0 % (0.0 to 1.2) | 71.2 % (65.6 to 76.8) | 28.8 % (22.8 to 34.0) |

- **E11: the slow gateway can remove all the answers of the fast one** (290 and 455 ms, 290 and 480 ms). With 500 ms, its copy arrives after the 200 ms of the server, so the
  server does not see it, and all the answers are accepted again. The priority of the gateways repairs the network when the two signals are good: 98.0 % and not 52.4 %.
- **E12: only the sum of the two directions counts.** The sum is 646 ms, near the limit of RX1. The three ways to divide it give 63.6, 61.6 and 61.2 % in RX1 (published: 66.3 %, 46 to 86).
  These three rates do not differ (chi-square: 0.35 with 2 degrees of freedom). The round trip, measured with `ping` before each run, is 646.1 ms
  for the three settings: a program at the gateway cannot see which direction is slow, and it does not need to know it.
- **E14: at 343 ms, the mean is just outside its range.** RX1 has 18.0 % of the answers, and the range is 18.8 to 29.6 %. The network drew delays that are on average 7.8 ms
  longer than the setting for these 250 messages (standard error: 3.5 ms). With these longer delays, a normal distribution gives 20 % and not 24 %, so chance explains most of the difference.
  Over the 750 messages of the three settings, the delays are 1.2 ms longer (standard error: 2.1 ms). The two other settings are in their ranges. No run was repeated, and the
  prediction did not change.
- A random delay makes the limits soft: at 300 ms, 18.0 % of the answers use RX2, and at 400 ms, 28.8 % are lost. With a constant delay on the same computer, the two rates are 0 (E6: 150 of 150 in RX1 at 300 ms, 150 of 150 in RX2 at 400 ms).

## 2026-12-29: the bridge on the gateway, and a link that loses packets (E22)

E13 shows that the bridge on the gateway doubles the limit for the delay, so it is the first recommendation of this project. But E13 has no losses, and
the question of the project has two parts: the delay and the losses. With this place of the bridge, the link carries TCP. Section 14 of the specification
already says that TCP can wait. Nobody measured how long.

**Prediction.** `bench/tcp_link.py` gives two network namespaces a link with a constant delay and independent losses, and lets the TCP of Linux work on it. The
messages are those of a run: an uplink, the order after the time `p`, the report of the bridge. 200 runs of 50 uplinks for each setting:

- At 100 ms, TCP repairs nearly all: 1.1 % of the answers are lost with 10 % of losses in each direction, and 19.0 % with the bridge near the server.
- At 380 ms, one repair is already too late: 23.5 % with 10 % of losses, and 34.4 % with the bridge near the server.
- At 600 ms, 4.1, 22.2 and 42.4 % for 1, 5 and 10 % of losses. With the bridge near the server, all are lost.

With 600 ms and 10 %, the connection of the bridge needs more than 11 s in 1 of 100 cases. The campaign then repeats the run. In 2400 trials of `tcp_link.py`, the
subscription was always ready before the first uplink.

**Changes in the bench.** `run.sh` waits 15 s more before the first uplink of such a run, and 10 s more after the last one. The other runs do not change. `analyse.py`
compares the five runs of a setting together with the range of the prediction, as for E14.

## 2026-12-29: results of E22, losses with the bridge on the gateway

45 runs on the laptop, 2250 uplinks, and one attempt that a check refused wrongly (below), from 19:00 to 21:03 UTC. The prediction was on GitHub at 18:53 UTC. `p` = 314.8 ms (runs: 313.7 to 512.6).
Measured rate, and in parentheses the published range for the mean of five runs. The last column is E2, with the bridge near the server:

| Delay `d` | Loss `q` | RX1 | RX2 | LOST | Lost in E2 |
|---|---|---|---|---|---|
| 100 ms | 1 % | 99.6 % (99.2 to 100) | 0.4 % (0 to 0.8) | 0.0 % (0 to 0) | 3.2 % |
| 100 ms | 5 % | 96.0 % (92.4 to 98) | 3.6 % (2 to 7.6) | 0.4 % (0 to 0.4) | 9.6 % |
| 100 ms | 10 % | 87.6 % (82 to 91.2) | 12.0 % (8 to 16.8) | 0.4 % (0 to 3.6) | 16.8 % |
| 380 ms | 1 % | 0.0 % (0 to 0) | 97.6 % (96 to 99.6) | 2.4 % (0.4 to 4) | 5.6 % |
| 380 ms | 5 % | 0.0 % (0 to 0) | 91.6 % (85.2 to 93.2) | 8.4 % (6.8 to 14.8) | 18.4 % |
| 380 ms | 10 % | 0.0 % (0 to 0) | 80.0 % (70 to 82) | 20.0 % (17.6 to 30) | 38.8 % |
| 600 ms | 1 % | 0.0 % (0 to 0) | 96.4 % (92.8 to 98.8) | 3.6 % (1.2 to 7.2) | 100.0 % (E1) |
| 600 ms | 5 % | 0.0 % (0 to 0) | 85.6 % (70.4 to 84.8) | 14.4 % (15.2 to 29.6) | 100.0 % (E1) |
| 600 ms | 10 % | 0.0 % (0 to 0) | 62.4 % (48 to 66.8) | 37.6 % (33.2 to 52) | 100.0 % (E1) |

- **8 of the 9 rates of lost answers are in the published range**, and 25 of the 27 rates in all. Outside: 600 ms and 5 %, RX2: 85.6 %, range 70.4 to 84.8; 600 ms and 5 %, LOST: 14.4 %, range 15.2 to 29.6.
- **The bridge on the gateway is better at each of the six settings that the two experiments share.** At 100 ms, TCP has the time to repair a loss. At 380 ms, a repaired packet comes too
  late for RX2 (the limit of a repair is about 360 ms), but the exchange crosses the link two times and not four times. At 600 ms, the other place of the bridge gives no answer at all.
- **No uplink is without an order.** With TCP, each order arrives, but some of them too late. So the gateway answers `TOO_EARLY` or `TOO_LATE`, and the operator sees a code. In E2, a lost order gives no code.
- **The repairs are visible in the recording.** 328 of the 2250 orders came more than 200 ms later than usual: 83 at 100 ms, 96 at 380 ms and 149 at 600 ms. At 100 ms, the shortest wait is
  403 ms. The rule of Linux, one round trip and 200 ms, gives 400 ms. 126 of these orders came directly after another late one: TCP gives the data in their order, so a loss
  also delays the next messages.
- **One run was measured two times, and its first attempt counts.** `campaign.py` refuses a run if its median of `p` is not between 300 and 400 ms: this shows a wrong setting of the server. In the run
  `d600-l10-R1-n8-igateway-05`, more than half of the orders waited for a repair, so this median was 513 ms. But its lowest 5 % of `p` are normal (313.1 ms), and each other check is good. A rule that
  refuses the runs with the most losses makes the result look better than it is: 35.6 % of lost answers with the second attempt, and 37.6 % with the first one. The plan says one run, so the first one is in
  `data/e22/`, and the second one in `data/refused.csv` with its result. In this case, `campaign.py` now looks at the lowest 5 %.
- 5 of the 6 rates of lost answers at 380 and 600 ms are below the middle value of the prediction. The cause is not known, and chance is possible.
- What E22 does not show: a link that loses several packets together, and more than one message at a time.

## 2026-12-29: a complete reading of the program, the tables and the texts

Before the version 1.0.0, I read all the files again with one question: which sentence says more than the data? No raw result and no published
prediction changed.

**The program.** Wrong only in rare cases, and each case has a test now (`tests/golden/rare.pcap`, `tests/cli.sh`, unit tests):

- If the clock of the capture goes back near its end, old uplinks were open again and did not count. Now each later datagram counts, not only the last one.
- A gateway that sends a refusal and a warning together, or the text `NO_TX_ACK`, gave an unclear answer in the CSV file.
- `SIGHUP`, the end of a terminal, stopped the program without its results. With `sudo`, the program kept the rights of root for the whole capture.
- `-o` and `-w` could destroy an older file although the capture did not start.
- With a wrong `-R`, all the uplinks were `NO_ORDER` without an explanation. Now the program names the value that the orders show.

**The tables.** All the recordings of the experiments, read again with the new program: each published table comes again, byte for byte (`bench/recheck.py`), and
the option `-a` finds no alarm in them. So the corrections change no result. All the tests together execute 98.6 % of the lines and 95.4 % of the branches of the program.

- `limits.csv` has two new columns, the two measured delays around each limit. The interval from random draws of the runs was too narrow: in simulated
  campaigns with a known limit, it contains this limit in 81 to 90 % of the cases. Together with the two measured delays: 91 to 100 %.
- `refused.csv` has now the five complete runs of E3 on the laptop that are not used, because this experiment moved to the second computer.
- `secondary.csv` of E10 says "unknown" for the need of the gateway in RX2: no answer was near enough to this value.

**A direct test of the equation.** The limits test the sum of all the times. The recordings also show how the arrival of an order moves with the delay, without a
model: on the second computer, one more ms of delay makes the order for RX1 2.000 ms later, and the order for RX2 3.999 ms later (E21, each ± 0.002 ms).
With the bridge on the gateway, the order for RX2 comes 2.000 ms later (E13). So the delay counts two times, four times, and two times.

**The model with the times of each campaign.** With `p`, `e`, `k` and `p2` of the campaign itself, the model is in the measured interval for each of the 15 limits, and the
largest difference is 1.2 ms (E4). For the second computer in E6, it gives 323.2 and 411.5 ms, and the measurement 322.5 and 412.5 ms.

## 2026-12-30: a red CI, and its cause

The CI of the commit `b782fea` stopped in the step "Unit tests with sanitizers". The error is in the test, not in the program. In the CI, the live captures
of the tests run with `sudo`, and since this version the program then gives up the rights of root. On Ubuntu (`fs.suid_dumpable` = 2), no program can trace a process
after this step. The leak check of the sanitizer needs to trace it, so it stopped with an error. On Debian, and for a normal user, the same tests pass.

Now the tests start the program without the two variables of `sudo`. One test has them, without the leak check: it looks at the rights of the process,
and it compares the two files that the program opened before this step.

## 2026-12-30: the program again, and a test with a RAW socket

One more complete reading of the program and of all the sentences about the results. No raw result, no published prediction and no published table changed:
the new program reads the 1,751 recordings again, and each table is equal, byte for byte.

**The program.** Each point has a test now (`tests/cli.sh`, `tests/unit/`):

- With `sudo` and a user number of ten digits, or with a wrong `SUDO_UID`, the program stayed root and said nothing. Now it takes each correct number, and a wrong one is an error.
- After `setcap`, the program kept the right to capture until its end. Now it gives it up as soon as the capture is open.
- With `sudo`, the files of `-o` and `-w` belonged to root. Now the program gives up its rights before it opens them, so they belong to the user who typed the command.
- A signal during the reading of a file gave the exit code 0 and no message, although the results were not complete.
- With `-R` one second too short, all the answers looked like RX2, and the program gave no hint. Now it says it.
- If one of the lists was full (two million elements), the whole program stopped. So a hostile sender could stop the alarms. Now only the results end.
- A burst of join requests with a clock that goes back could give a wrong alarm.

**A RAW socket.** The live test used an ordinary UDP socket, and the kernel then writes correct headers. `tests/golden/raw_replay.py` builds complete Ethernet frames and sends them byte for
byte with a RAW socket (`AF_PACKET`), in a private network namespace: the reference captures again, also the fragments, the wrong lengths and the unknown versions. The live output of
the program is equal to the 675 lines of the reference texts. With one error in the program (fragments accepted), this test fails. All the tests together now execute 98.8 % of the lines and 96.0 % of
the branches of the program.

**Which sentences said more than the data?**

- *One rule for the equation.* The entry of 29 December compares the limits with the equation and all the times of each campaign: 1.2 ms at the most. This calculation was made after the
  measurements. The published rule changes only `p`, and its largest difference is 1.8 ms (E4). The two are below the published tolerance of 2.5 ms. The report and the README now use only the
  published rule, as `data/*/limits.csv`.
- *The interval of a limit.* The published rule had only the random draws. This interval contains the equation for 4 of the 15 limits. With the two measured delays around the
  limit, a rule that came after E1, it contains it for all of them.
- *The published criterion of E19* says: one lost uplink between 300 and 700 ms, after the first five, shows that the explanation of E17 is wrong. This happened three times, of 1750. The gateway
  refused no order: these three uplinks got none, as four uplinks of E17. The cause is another defect, the wait without an end in the queue of Redis (entry of 28 December), and not the
  choice of the window. So the explanation stays, and the report says it.
- *The first five messages of each run* of E17 and E19: the server has no round trip yet and takes RX1 each time. From 300 to 700 ms, all the 475 answers are lost.
- *The Things Stack forgets a round trip after 30 minutes*, and not after 3 (`pkg/gatewayserver/io`, and its documentation "Gateway Round Trip Times").
- *Attempts and runs.* `refused.csv` has 41 lines: 10 attempts of E0, and 31 of the experiments. Of these 31, 25 were replaced (for 18 runs), 5 are the runs of E3 on the laptop, and one is
  the second attempt of E22 that does not count.

## 2026-12-30: wrong programs, and the tests that must see them

A test is useful only if it fails with a wrong program. So this reading had one question for each requirement of the tool: which wrong program passes all the tests?
There were ten. Each of them fails now:

| Wrong program | The test that sees it |
|---|---|
| it always says `0 dropped by the kernel` | the program stops for a moment, and 100,000 frames come. The received and the dropped ones are together 100,000 |
| it sends one frame on the interface | the number of frames that leave the interface of a live capture is 0. The list of the forbidden functions also has those that give the descriptor of the capture |
| a second Ctrl-C cuts the results | a stop signal while the program writes the CSV file |
| the file of `-w` has one packet too many | traffic that goes on after the stop |
| with `sudo`, it keeps the group of root | the groups of the process |
| only one of the four lists has a limit | 257 orders, then two messages with 510 uplinks |
| the rule for a wrong `-R` looks only at the last uplink | a unit test with two gateways |
| the text for a wrong `-R` has no end | the complete text is compared |
| the filter also takes TCP on port 1700 | two more frames in `malformed.pcap` |
| the radio is never busy | a third real capture, `busy.pcap`: 10 orders with a busy radio, equal to the log of the gateway |

The live tests also pass in a virtual machine with the kernel of Ubuntu 24.04. This machine is slow, and it showed two tests that depended on the speed of the computer. They
do not any more. The random traffic for the alarms had an error in its own truth: a very old frame that the program has forgotten looks new, and then the frame before it is an
older one. With the correction, 301 random captures are equal.

**The program.**

- *Many uplinks at the same time.* The search for the copies of a frame compared each uplink with all those of the last `R` + 1 s, and no signal could stop it. A sender can invent such
  a burst. Now the uplinks are sorted. 300,000 uplinks with one time need 0.5 s, and they needed more than 30 s before. With the four lists full, the complete program needs 32 s and
  0.81 GB.
- *No memory for a JSON text.* The datagram counted as malformed. Now the program says it, and stops.
- *The groups.* With `sudo`, the program kept only the main group of the user, so it could not write in the folder of another group. And with a file that is set-user-ID root, it stayed root.
- *Missing packets.* If the kernel dropped packets, one more line says that some classes can be wrong.

**The rule for a JSON text.** The program and the second reader did not agree about a text that is not UTF-8, which a gateway can send in the description of its status. The rule is in section 8
of the specification now, and both programs follow it: 400,000 random datagrams without a difference.

**What the specification did not say.** An answer goes to the wrong order if an order gets no answer and the same token comes again in 10 s. One value of `R` is for all the devices. After `R` + 1 s, a
very late order can still change `NO_ORDER` to `LOST`. One unknown packet hides the others of its message. The program does not count the join accepts in the transmit time. The symbol `k` of the
equation is the sum of two times.

**The numbers.** No raw result, no published prediction and no published table changed: the new program reads the 1,751 recordings again, each table is equal, and `-a` finds no alarm.

- *The load, run by run.* The published range of E3, E8 and E15 is for five random runs. But the seed of a run is its repetition, and the bench and the simulation draw the moments of the uplinks in
  the same way. So each run has simulated runs with the same moments, and the comparison can be much sharper (`bench/load.py --pairs`, `data/load-pairs.csv`). The mean part of the transmitted
  answers differs by 0.16 points at the most, and the part that the gateway did not hear by 0.13 points. This also gives the cause of the one rate of E15 below its range (24.5 %, and the range starts at 24.9 %): with
  the moments of these five runs, the simulation gives 24.6 %.
- *The loss of the link in E2.* The bench did not store the counters of `netem`. The recordings have the answer: without a loss, each `PUSH_DATA` has its `PUSH_ACK`. For 1, 5 and 10 %, the real
  loss was 0.9, 5.0 and 10.6 % in each direction (`data/link-loss.csv`, made and checked by `bench/recheck.py`).
- *E6.* The table of the second computer has 322.6 and 410.7 ms for the equation, because the published rule changes only `p`. With all the times of this computer, it gives 323.2 and 411.5 ms. The
  measurement gives 322.5 and 412.5 ms, in steps of 5 ms. The README and the state of the project now say which value is which.
- *The set of predictions of a campaign.* The analysis takes the set whose `p` is nearer to the measured one. This looks like a choice after the result. A new test shows that it is not: for each stored
  campaign, the rule gives the last set that was on GitHub for its computer before its first run.
- *The random tests again.* One more hour for each of the two programs with this version: 13.8 million inputs, no finding. The total is 103.7 million inputs (`data/fuzz.csv`).
- *The time of the commands.* `bench/second_machine.sh check` needed 8 minutes on a virtual machine with two processors, and `make reproduce` 4 minutes. The README says "less than 10 minutes" now.
- *The figure of the two servers* (`figures/servers.pdf`) is clear without the report now: the titles say which round trip the server uses, and the line says that the prediction came first.
