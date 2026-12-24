# DownlinkScope

Passive measurement of LoRaWAN downlink losses on the Semtech UDP link
between a gateway and a network server.

DownlinkScope captures the UDP traffic (port 1700) between a LoRaWAN gateway
and its network server. It links each confirmed uplink to the downlink order
that the server sends, and each order to the result that the gateway reports.
It then measures how many downlinks the gateway cannot send in time, and why,
when the delay and the loss on the gateway-to-server link increase.

Academic project, course "Administration réseau", M2 GLIA, ISIMA
(Université Clermont Auvergne), 2026-2027.

## Status

| Milestone | Content | State |
|---|---|---|
| v0.1 | Project skeleton, build, tests, CI, `tmst` counter arithmetic | done |
| v0.2 | Test bench: network namespaces with `netem`, ChirpStack v4, provisioning | done |
| J1 | First answers from ChirpStack in RX1 and RX2, reference captures | planned |
| J2 | Capture, decoding, linking, timing margin, CSV export, validation | planned |
| J3 | Experiments with `tc netem` and report | planned |

## Requirements

Linux (tested on Debian 13), a C11 compiler, GNU Make, `pkg-config`,
`libpcap-dev` and `libssl-dev`. For `make lint`: `clang-format`,
`clang-tidy`, `cppcheck` and `shellcheck`.

```sh
sudo apt install build-essential pkg-config libpcap-dev libssl-dev \
  clang clang-tidy clang-format cppcheck shellcheck
```

## Build and test

```sh
make            # build build/downlinkscope
make test       # unit tests, then tests of the program: reference captures, live capture
make asan       # the same tests with AddressSanitizer and UndefinedBehaviorSanitizer
make lint       # clang-format check, cppcheck, clang-tidy, shellcheck, passive program
make verify     # all of the above, the gate of each finished step
make help       # list all targets
```

The test of the live capture uses a private network namespace. It needs no
root rights and no network. If the computer does not permit such a namespace,
the test prints `SKIPPED`.

## Use

```sh
build/downlinkscope -r FILE -v              # read a capture file (no root rights)
sudo build/downlinkscope -i gw0 -v          # capture on an interface, stop with Ctrl-C
sudo build/downlinkscope -i gw0 -w FILE -v  # the same, and store the packets in FILE
```

Without `sudo`, give the right to capture one time:
`sudo setcap cap_net_raw+ep build/downlinkscope`.

`-v` writes one line for each radio packet, and one line for each message
without a radio packet. The last line goes to the standard error output.
Example, from `tests/golden/smoke-d380.pcap`: an uplink, its order, and the
answer of the gateway, which refuses the order because it comes too late.

```
   5.507461 PUSH_DATA 10.10.1.2:53781 > 10.10.2.2:1700 token=484d gw=d15c000000000001 tmst=1861599964 freq=868.100000 datr=SF7BW125 codr=4/5 crc=ok size=21 lorawan=CONFIRMED_UP addr=00d15000 fcnt=0 ack=0 port=1
   6.608621 PULL_RESP 10.10.2.2:1700 > 10.10.1.2:53781 token=dcec tmst=1862599964 freq=868.100000 datr=SF7BW125 codr=4/5 size=12 lorawan=UNCONFIRMED_DOWN addr=00d15000 fcnt=2 ack=1 port=none
   6.609598 TX_ACK    10.10.1.2:53781 > 10.10.2.2:1700 token=dcec gw=d15c000000000001 result=TOO_EARLY
```

Section 8 of `docs/spec/SPEC.md` defines each field, each error name and the
exit codes.

Limits:

- The filter `udp port 1700` reads the captured bytes. If another program
  stored so few bytes of a frame that the UDP ports are not in the file, the
  frame is not counted, also not as `TRUNCATED`.
- If `-r` reads a pipe that gives no data, a stop signal has an effect only
  when the next data comes.

## Repository layout

```
src/            tool sources
include/dls/    public headers
tests/unit/     unit tests (Unity)
tests/cli.sh    test of the program from outside: options, files, stop signals
tests/golden/   reference captures and a second reader
bench/          test bench: network, ChirpStack, provisioning (bench/README.md)
docs/           specification (spec/SPEC.md), status (STATUS.md), lab notebook (JOURNAL.md)
third_party/    vendored code, each folder with its licence and version
.github/        continuous integration
```

## Licence

MIT, see `LICENSE`. Third-party code keeps its own licence: Unity (MIT),
see `third_party/unity/`; cJSON (MIT), see `third_party/cjson/`. ChirpStack Docker files (MIT), see
`bench/chirpstack/UPSTREAM.md`.
