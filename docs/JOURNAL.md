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
