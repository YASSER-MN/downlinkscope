# DownlinkScope

Passive measurement of LoRaWAN downlink losses on the link between a gateway and a network server.

**The question.** A LoRaWAN device listens for the answer of its server only two times: 1 s and 2 s after its message (the
windows RX1 and RX2). The order to send this answer crosses an IP link, from the server to the radio gateway. Which part of
the answers is lost, and why, when this link is slow or loses packets?

**The answer**, with ChirpStack 4.20.1, the original queue of the Semtech gateway and a link with a controlled delay. Each delay is
that of one direction, and the limit of a window is the delay where half of the orders come in time:

![Part of the answers in RX1 and in RX2 for each delay of the link, with two settings of the server](figures/delay.svg)

1. **Three regimes.** Up to 307.6 ms, most of the answers go in RX1. Up to 402.8 ms, most of them go in RX2, where
   each answer occupies the radio 28 times longer. Above, they are lost: all of them from 412 ms. The prediction, published in this
   repository before the measurement, was 307.2 and 403.0 ms.
2. **The limits follow the time of the server.** During the project, the server became 27.5 ms faster. The published prediction
   moved the two limits by 14 and 7 ms, and the measurement, in steps of 2 ms, gives 14 and 8 ms. On a second computer, whose
   server needs 310.8 ms, the limit of RX1 is between 320 and 325 ms, and the equation says 323.2 ms.
3. **The place of one program doubles the limit.** With the ChirpStack Gateway Bridge on the gateway, and no other change, it is
   823 ms instead of 411 ms (on the second computer). An exchange in RX2 then crosses the link two times and not four: with 380 ms and 5 % of
   losses in each direction, 8 % of the answers are lost instead of 18 %. With a shorter delay, TCP also has the time to repair a lost
   packet: with 100 ms and 10 % of losses, 0.4 % instead of 17 %.
4. **To measure the round trip is not enough.** The Things Stack 3.37.0 measures it, but its scheduler counts one half of it. With
   an RX1 delay of 1 s, it loses most of the answers between 253 and 514 ms, although RX2 is still possible. Without this
   division by two, 99 % or more of the answers are accepted from 300 to 700 ms, after the first five messages of a run. Near 250 ms, 10 %
   stay lost. The captured traffic alone shows the rule of the server: one line separates 6,996 orders without an exception ([figure](figures/rule.svg)).

Each number comes from `data/`: 1,751 runs, 124,395 messages. The recordings of all the runs are a file on the page "Releases", and
`bench/recheck.py` makes each table again from them.

## Check it in less than 10 minutes

On Debian 13 or Ubuntu 24.04, without Docker. Only the installation of the packages needs root rights.

```sh
sudo apt install build-essential pkg-config libpcap-dev python3-venv jq git
git clone https://github.com/YASSER-MN/downlinkscope && cd downlinkscope
bash bench/second_machine.sh check
build/downlinkscope -r tests/golden/smoke-d380.pcap -s
```

The third command builds the program, starts all the tests, and makes the predictions, the tables and the figures again from
`data/`. Expected: `check: PASS`, and no file of `data/` changes. The last command reads a real capture of the test
bench, with a delay of 380 ms. Expected: 10 confirmed uplinks, and the 10 answers in RX2.

To do an experiment again, see [`bench/README.md`](bench/README.md): it needs Docker, and root rights for the virtual network.

Academic project, course "Administration réseau", M2 GLIA, ISIMA (Université Clermont Auvergne), 2026-2027.

## Requirements

Linux (tested on Debian 13), a C11 compiler, GNU Make, `pkg-config` and
`libpcap-dev`. For `make test` also Python and `jq`, and for `make lint`
`clang-format`, `clang-tidy`, `cppcheck` and `shellcheck`.

```sh
sudo apt install build-essential pkg-config libpcap-dev jq \
  clang clang-tidy clang-format cppcheck shellcheck
```

## Build and test

```sh
make            # build build/downlinkscope
make test       # unit tests, then tests of the program: reference captures, live capture
make asan       # the same tests with AddressSanitizer and UndefinedBehaviorSanitizer
make lint       # clang-format check, cppcheck, clang-tidy, shellcheck, passive program
make verify     # all of the above, the gate of each finished step
make coverage   # the lines and branches of the C code that the tests reach
make fuzz       # random inputs for the decoders and the linker, with clang
make reproduce  # the predictions, tables and figures again from the stored results
make help       # list all targets
```

The test of the live capture uses a private network namespace. It needs no
root rights and no network. If the computer does not permit such a namespace,
the test prints `SKIPPED`, and the last lines of `make test` name the parts that did not run.

## Use

The user manual is in French: [`docs/NOTICE.md`](docs/NOTICE.md).

```sh
build/downlinkscope -r FILE -v              # read a capture file (no root rights)
sudo build/downlinkscope -i gw0 -v          # capture on an interface, stop with Ctrl-C
sudo build/downlinkscope -i gw0 -w FILE -v  # the same, and store the packets in FILE
build/downlinkscope -r FILE -s -o FILE.csv  # indicators, and one CSV line for each uplink
build/downlinkscope -r FILE -d              # round trip of the link, time of the server
build/downlinkscope -r FILE -a              # repeated frames, bursts of joins, transmit time
```

Without `sudo`, give the right to capture one time:
`sudo setcap cap_net_raw+ep build/downlinkscope`. In the two cases, the program gives up its
special right when the capture is open. So with `sudo`, `FILE` belongs to the user who typed
the command, and it must be in a folder where this user can write.

`-v` writes one line for each radio packet, and one line for each message
without a radio packet. The last line goes to the standard error output.
Example, from `tests/golden/smoke-d380.pcap`: an uplink, its order, and the
answer of the gateway, which refuses the order because it comes too late.
The gateway subtracts its clock from the time of the order, as two unsigned 32-bit numbers. If this
time is already in the past, the result is very large, so the late order looks like an
order far in the future: `TOO_EARLY`.

```
   5.507461 PUSH_DATA 10.10.1.2:53781 > 10.10.2.2:1700 token=484d gw=d15c000000000001 tmst=1861599964 freq=868.100000 datr=SF7BW125 codr=4/5 crc=ok size=21 lorawan=CONFIRMED_UP addr=00d15000 fcnt=0 ack=0 port=1
   6.608621 PULL_RESP 10.10.2.2:1700 > 10.10.1.2:53781 token=dcec tmst=1862599964 freq=868.100000 datr=SF7BW125 codr=4/5 size=12 lorawan=UNCONFIRMED_DOWN addr=00d15000 fcnt=2 ack=1 port=none
   6.609598 TX_ACK    10.10.1.2:53781 > 10.10.2.2:1700 token=dcec gw=d15c000000000001 result=TOO_EARLY
```

Section 8 of `docs/spec/SPEC.md` defines each field, each error name and the
exit codes.

### Classes and margin

`-o FILE` writes a CSV file and `-s` writes the indicators, both at the end of
the capture. They also work with `-i`. The server can send two orders for one
uplink: for the receive window RX1, which opens `R` seconds after the uplink,
and for RX2, one second later.

| Class | Meaning |
|---|---|
| `RX1` | the gateway accepted the order for RX1 |
| `RX2` | it did not, but it accepted the order for RX2 |
| `LOST` | there is at least one order, and the capture shows no answer that accepts one |
| `NO_ORDER` | no order for this uplink is in the capture |
| `COPY` | another gateway received the same frame, and its line has the class |

"Accepted" means that the order is in the queue of the gateway. The column
`radio_busy` is 1 if the program calculates that the radio was still busy with
another order: the gateway then drops the order without a message.

The margin says how early the order came: the time from the uplink to the
window, minus `m` (the time that the gateway needs before a transmission),
minus the time from the uplink to the order. Above 0, the order comes in time.
`R` and `m` are not in the packets, so give them to the program if the values
are not the usual ones: `-R SECONDS` (1 to 15, default 1, one value for all the
devices) and `-m MS` (default 42.5).

Example: `build/downlinkscope -r tests/golden/smoke-d380.pcap -o run.csv -s`,
with a delay of 380 ms in each direction. Each order for RX1 comes about 145 ms
too late, and each order for RX2 comes in time. The first two lines of
`run.csv`:

```
time_s,gateway,dev_addr,f_cnt,confirmed,tmst,freq_mhz,datr,size,class,complete,rx1_arrival_ms,rx1_margin_ms,rx1_answer,rx2_arrival_ms,rx2_margin_ms,rx2_answer,radio_busy,m_ms,rx1_delay_s
5.507461,d15c000000000001,00d15000,0,1,1861599964,868.100000,SF7BW125,21,RX2,1,1101.160,-143.660,TOO_EARLY,1863.535,93.965,NONE,0,42.500,1
```

A part of the indicators:

```
Uplinks: 10, confirmed: 10, open at the end: 0

Confirmed uplinks (R = 1 s, m = 42.500 ms)
  RX1                          0    0.0 %
  RX2                         10  100.0 %
  LOST                         0    0.0 %
  NO_ORDER                     0    0.0 %

Margin of the orders in ms
          orders        min        5 %       50 %       95 %        max
  RX1         10   -146.666   -146.666   -144.780   -136.177   -136.177
  RX2         10     89.637     89.637     93.302    101.484    101.484

Sign of the margin equal to the answer: 20 of 20
```

If a gateway sends its status reports (`stat`), `-s` also compares the orders that it accepted
with the packets that it says it transmitted (`txnb`). The difference is the number of answers
that the server counts and the antenna never sent.

An uplink is "open" if the capture ends before its window RX2 and its class can
still change: no order is accepted, and the order for RX2 is not refused. The
rates do not count it. If the last lines do not say that
the sign of each margin is equal to the answer, `m` or `R` is wrong, or the gateway refused
an order for another reason. If they say it, this is a proof only near a limit (`docs/NOTICE.md`,
section 6). Sections 9 to 11 of `docs/spec/SPEC.md` define each rule and each
column.

### Where the time goes

`-d` divides the arrival of the orders into the time of the link and the time of the server.
The server program answers each `PUSH_DATA` at once with a `PUSH_ACK`, so the capture shows the
round trip. The same capture gives:

```
Gateway d15c000000000001: 10 uplinks, 10 with a round trip, 10 with an order
                           min        5 %       50 %       95 %        max
  Round trip in ms     761.008    761.008    762.316    762.472    762.472
  Server in ms         331.227    331.227    339.095    342.526    342.526
  RX1 in time up to a round trip of 618.405 ms, RX2 up to 809.202 ms

```

The round trip is 762 ms, and the limit for RX1 is 618 ms: each answer goes to RX2. If several
gateways receive the frames, two more lines say how many lost answers would be in time through
another gateway. Section 13 of `docs/spec/SPEC.md` defines the calculation and its limits.

### Alarms

The Semtech UDP protocol does not authenticate the gateway. `-a` writes one line for each of these signs:

| Alarm | Sign |
|---|---|
| `REPLAY` | an older frame of a device comes again. A device that gets no answer repeats only its newest frame, and this gives no alarm |
| `JOIN_BURST` | 10 join requests through one gateway in less than 10 s |
| `TX_TIME` | in one hour, the gateway transmitted longer than the law permits in this band (36 s or 360 s) |

An alarm is not always an attack: after a power cut, many devices join at the same time. With `-s`, the last
lines give the number of alarms and the highest transmit time of each band. Section 12 of
`docs/spec/SPEC.md` defines the rules and their limits.

Limits:

- An uplink that two gateways receive gives two lines, one for each gateway. One of them has the
  class `COPY`, and the indicators count the frame one time.
- The program keeps all the uplinks and orders in memory until the end, only
  with `-o`, `-s`, `-d` or `-a`: about 100 MB for 139 000 uplinks with their answers.
  Above two million uplinks, the results end, but `-v` and the first two alarms go on.
- With a wrong `-R`, each order searches all the uplinks of the last 35.8
  minutes: if 100 000 uplinks come in this time, the program needs 24 s, and 1.3 s with the correct value.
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
tests/coverage.py  table of the coverage, for make coverage
bench/          test bench: network, ChirpStack, provisioning (bench/README.md)
docs/           specification (spec/SPEC.md), status (STATUS.md), lab notebook (JOURNAL.md)
CHANGELOG.md    what changed for the user of the program
third_party/    vendored code, each folder with its licence and version
.github/        continuous integration
```

## Licence

MIT, see `LICENSE`. Third-party code keeps its own licence: Unity (MIT),
see `third_party/unity/`; cJSON (MIT), see `third_party/cjson/`. ChirpStack Docker files (MIT), see
`bench/chirpstack/UPSTREAM.md`.
