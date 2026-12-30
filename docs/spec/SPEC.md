# Specification

This file says what the project must do. A requirement is done when its test
passes and, for the bench requirements, when a run on the bench host confirms
it. A change of this file is a separate commit.

## 1. Question

A LoRaWAN server must answer a confirmed uplink in a fixed time. When the
delay between the gateway and the server grows, which answers move from the
first receive window (RX1) to the second (RX2), and which are lost?

## 2. Timing model

| Symbol | Meaning | Value on the bench |
|---|---|---|
| `d` | one-way delay between gateway and server | set with `tc netem`, checked with `ping` |
| `p` | time from the arrival of the uplink at the server to the departure of the order | measured at `d = 0`; at least 300 ms |
| `m` | lead time that the gateway needs before a transmission | 42.5 ms (`sx1302_hal`), 32.5 ms (`packet_forwarder`) |
| `R` | delay of RX1 after the end of the uplink | 1 s |

| Event | Condition | Limit for `d` |
|---|---|---|
| RX1 accepted | `2d + p + m < R` | `(R - p - m) / 2` |
| RX1 refused with `TOO_LATE` | `R - m <= 2d + p <= R` | up to `(R - p) / 2` |
| RX1 refused with `TOO_EARLY` | `2d + p > R` | above `(R - p) / 2` |
| RX2 accepted after a refused RX1 | `4d + p + m < R + 1 s` | `(R + 1 s - p - m) / 4` |

`TOO_EARLY` for a late order is not an error of this table. The gateway
compares unsigned 32-bit counters, so an order in the past looks like an order
far in the future. This text is known since 2017: `packet_forwarder`, issue 47,
"TOO_EARLY when TOO_LATE". The project did not find it. It measures it.

**Small terms.** The bench shows three more times, each one shorter than 2 ms.
The predictions of section 7 contain them.

| Symbol | Meaning |
|---|---|
| `e` | round trip that `ping` measures, minus `2d` |
| `k` | two small times of the gateway: from the value `tmst` of an uplink to the departure of its datagram, and from the arrival of an order at the interface to the decision |
| `p2` | time of the bridge between the refusal and the order for RX2 |

- RX1: `2d + e + p + k + m < R`
- RX2 after a refused RX1: `4d + 2e + p + p2 + k + m < R + 1 s`

**When RX2 does not help.** RX2 gives a longer limit for `d` than RX1 only if
`R < 1 s + p + m + k - p2`, about 1.4 s. `R` is a whole number of seconds. So for
`R` of 2 s or more, RX2 never saves an order that is too late for RX1: the refusal
and the second order need one more round trip, and it is longer than the second
between the two windows.

**Setting of the server.** The setting `rx_window` of ChirpStack (F12) changes the
condition:

| `rx_window` | Orders | Limit for `d` |
|---|---|---|
| 0, default | RX1, then RX2 after a refusal | `(R + 1 s - 2e - p - p2 - k - m) / 4`, or the limit of RX1 if it is longer |
| 1 | only RX1 | `(R - e - p - k - m) / 2` |
| 2 | only RX2, sent directly | `(R + 1 s - e - p - k - m) / 2` |

**Waiting times of the server.** Most of `p` is not calculation. It is waiting, and
the configuration decides it (F1, F14):

| Setting | Effect |
|---|---|
| `deduplication_delay`, 200 ms by default | a part of `p`. 150 ms less gives 75 ms more for `d` in RX1. The server needs this time only if several gateways receive the same uplink |
| `rx1_delay` of the region and the RX1 delay of the device, both 5 s | `R` = 5 s, and `p` does not change: the limit grows by 2 s |
| only the RX1 delay of the device, 5 s | `R` = 5 s, but the server waits 4 s more: `p` grows by the same time, and the limit for `d` does not change |

## 3. Facts from the source code

Versions: ChirpStack 4.20.1, Gateway Bridge 4.1.2, `sx1302_hal` 2.1.0.
F23 to F26 and F30 are about another server, The Things Stack 3.37.0 (commit 0bfcfcd2e). F28 and
F29 are about the emulator ELoRa 0.3.0 (commit f4c19837), on ns-3.49.

| # | Fact | Source |
|---|---|---|
| F1 | The server waits 200 ms, then 100 ms, before it builds the answer | `uplink/mod.rs`, `uplink/data.rs` |
| F2 | One answer contains two items, RX1 then RX2 | `downlink/data.rs`, `set_tx_info` |
| F3 | The bridge sends the RX2 item only after a `TX_ACK` with an error, with the same token | `semtechudp/backend.go`, `handleTXACK` |
| F4 | The bridge needs a `PULL_DATA` at least each minute | `cmd/root.go`, `connection_timeout_duration` |
| F5 | The gateway refuses an order when the lead time is 42 500 us or less | `jitqueue.c`, `jit_enqueue` |
| F6 | ChirpStack sends no application event for an accepted answer that contains only an ACK. If the gateway refuses both orders, ChirpStack sends an error event to the application, also for such an answer: code `DOWNLINK_GATEWAY`, with the text of the last refusal | `downlink/tx_ack.rs`, `is_application_payload`, `log_tx_ack_error`, `is_mac_only_downlink`; observed: `bench/run.sh refused` |
| F7 | The bridge publishes the result of each item on `eu868/gateway/<EUI>/event/ack` | `forwarder.go`; message `gw.DownlinkTxAck` |
| F8 | With the default configuration, each answer to a device that does not answer network commands contains three `NewChannelReq` in the payload, FPort 0 | observed: 31 bytes and not 12; `downlink/data.rs`, `set_phy_payloads` |
| F9 | The gateway sends `TX_ACK` without error when the order enters the queue. It takes the order from the queue 30 to 40 ms before the start. If the radio still transmits another frame at that moment, the gateway drops the order and informs only its local log | `lora_pkt_fwd.c`, `thread_jit`, `TX_EMITTING`; `jitqueue.c`, `TX_JIT_DELAY` |
| F10 | `COLLISION_PACKET` also means that the queue of the gateway is full | `lora_pkt_fwd.c`, `send_tx_ack`, `JIT_ERROR_FULL` |
| F11 | The gateway does not answer an order with a format error, for example a wrong data rate. It informs only its local log | `lora_pkt_fwd.c`, `thread_down`, "TX aborted" |
| F12 | The setting `rx_window` of a region selects the orders of an answer: 0 for RX1 and RX2, 1 for RX1, 2 for RX2. ChirpStack does not measure the round trip to the gateway. Its configuration file only says that the round trip must be less than the first window | `downlink/data.rs`, `set_tx_info`; `cmd/configfile.rs`, `deduplication_delay` |
| F13 | The European rules limit the transmit time of a gateway that does not listen first: in one hour, 1 % (36 s) in 865 to 868 MHz and in 868.0 to 868.6 MHz (RX1), and 10 % (360 s) in 869.4 to 869.65 MHz (RX2). The Semtech program does not apply this limit. ChirpStack only stores the values that its own gateway program sends | ERC Recommendation 70-03, annex 1 (h1.4, h1.5, h1.7) and appendix 5; no such code in `packet_forwarder/src`; `uplink/stats.rs`, `gw.proto` ("Concentratord only") |
| F14 | Before the answer, the server waits `get_downlink_data_delay`, and also the difference if the RX1 delay of the device is longer than `rx1_delay` of the region. The purpose is more time for the application, not for the link | `uplink/data.rs`, `start_downlink_data_flow`, `rx1_delay_increase` |
| F15 | `jit_peek()` reads outside of its array when it drops the only order of the queue. The answer is correct in each case: there is no order to take. A look that drops an order also does not see the first order that stays in the queue. The next look takes it, 10 ms later, and no acceptance changes | `jitqueue.c`, `jit_peek`, index -1, and `i = 0; continue;` before the `i++` of the loop. The adapter of the bench puts one node before the queue (`bench/gateway/queue.c`) |
| F16 | The Gateway Bridge connects a `TX_ACK` to an order by the 16-bit token only. Two open orders with the same token give a wrong event | `semtechudp/backend.go`, line 178 (`token := uint16(frame.DownlinkId)`), lines 181 to 183, and `handleTXACK`, lines 357, 369 and 381. `DownlinkId` is a random 32-bit number: `downlink/data.rs`, line 65. One case: `data/token/` |
| F17 | The server keeps the copies of a frame that arrive in `deduplication_delay` (200 ms) after the first one. It ignores a copy that comes later, up to 400 ms after the first one, because of a lock (2 x `deduplication_delay`). After that time, the frame counter decides (F21). The gateway for the answer is one of the kept copies: a random one of those with a link margin of 10 dB or more (`gateway_prefer_min_margin`), with the `downlink_priority` of the gateway as its weight, else the one with the best margin. The delay of the link is not used | `uplink/mod.rs`, `_deduplicate_uplink`, lines 157 to 214 (lock: lines 178 to 191); `downlink/helpers.rs`, `select_downlink_gateway`, lines 111 to 149; `config.rs`, line 714 |
| F18 | The Gateway Bridge answers a `PUSH_DATA` with a `PUSH_ACK` at once, before it treats the packets | `semtechudp/backend.go`, `handlePushData`, lines 451 to 463 |
| F19 | The answers of ChirpStack contain both orders. The bridge keeps the second one, and sends it after a refusal (F3). The documentation recommends to install the bridge on the gateway: then the refusal does not cross the slow link | `semtechudp/backend.go`, `sendDownlinkFrame`, lines 180 to 183, and `handleTXACK`, lines 407 to 411; ChirpStack documentation, `backends/semtech-udp.md`, "Deployment" |
| F20 | The gateway reports `txnb`, the number of packets that it transmitted since the last report, in each `stat` (each 30 s by default). The program adds one only after the test of the busy radio (F9). While the gateway is connected, the bridge replaces this number by its own count of accepted orders, so ChirpStack does not get it | `lora_pkt_fwd.c`, `thread_jit`, lines 3288 and 3318, and lines 80, 1773 and 1788; `PROTOCOL.md`, line 231; `semtechudp/backend.go`, `handleTXACK`, line 434, and `handleStats`, line 491 |
| F21 | A confirmed uplink with the last counter that the server already saw is a "retransmission". The server writes a warning and stops: there is no second answer. So if the answer is lost, the repetitions of the device cannot help. Exception: a device with `skip_fcnt_check`, as all the devices of the bench, gets a new answer | `uplink/data.rs`, `handle_retransmission_reset`, lines 487 to 543, before `start_downlink_data_flow`; `storage/device.rs`, lines 479 to 487 |
| F22 | ChirpStack asks for a radio CRC on the answers (`no_crc: false`), and the bridge never sends `ncrc`. LoRaWAN puts no CRC on a downlink. An ACK at SF12 lasts 1155 ms with it, and 991 ms without it | `downlink/helpers.rs`, `set_tx_info_data_rate`, line 175; `packets/pull_resp.go`, `GetPullRespPacket`, lines 83 to 157; times: calculation of section 9 |
| F23 | The Things Stack: the server knows the time of the gateway from the uplink: `tmst` = the time when the `PUSH_DATA` arrived. So its estimate is late by the delay `d` of the uplink. It is not corrected with the round trip | `scheduling/clock.go`, `Sync`, `FromServerTime`; `io/io.go`, `HandleUp` (the correction exists there, but only for the text of the metadata) |
| F24 | The Things Stack: the server refuses a window if less than `RTT/2 + 32.5 ms` remains, with the 90th percentile of the last 20 round trips of the last 30 minutes (before 5 round trips: 132.5 ms). RX1 first, then RX2, on one gateway. It sends one order, and it does not try again after a refusal. The captured traffic of E17 alone gives the same rule: a factor from 0.498 to 0.508, and for one half a constant from 32.55 to 32.74 ms (`data/rule.csv`, added after the measurement) | `scheduling/scheduler.go`, `ScheduleAt`; `io/io.go`, `ScheduleDown` |
| F25 | The Things Stack: the right test with the estimate of F23 is `RTT + m`: one `d` for the late estimate, one `d` for the order. Until v3.8 the line was `np + QueueDelay`. A change of 4 August 2020 made it `np/2 + QueueDelay`, in all versions since v3.9.0, also in the branch `v3.38` on 27 December 2026 | `scheduling/scheduler.go`, commits dea69047 and b9295565; `CHANGELOG.md`, version 3.9.0 (6 August 2020), list "Fixed": "RTT usage for calculating downlink delta"; issue 3014 and pull request 3019 |
| F26 | The Things Stack: an order leaves the server 200 ms (deduplication) + 200 ms (`nsScheduleWindow`) after the first copy of the uplink, and then waits for the task queue. The queue is a blocking read of Redis, and an idle Redis (`hz` 10) looks at its timers each 100 ms. So `p` is not constant: 408 to 509 ms, equally distributed. One exception: until the first `TX_ACK` of a gateway, the server keeps each order and sends it 800 ms before its transmission | `networkserver/config.go`, `utils.go`, `downlink.go`; `pkg/redis/redis.go`, `dispatchTask`; `gatewayserver/io/udp/udp.go`, `receivedTxAck`; `udp/config.go`, `ScheduleLateTime`; `p`: observed on 25 December 2026 with this version on another computer. On the bench, 404 to 506 ms (`data/e0-tts`, 27 December) |
| F27 | After each `PUSH_DATA`, the gateway waits for the `PUSH_ACK`, two times 50 ms at the most, before it reads its radio again. So with a round trip above 100 ms, its status has `ackr` = 0 %, although no datagram is lost. A frame that the radio receives during this wait goes to the server up to 100 ms later. Its orders then have a smaller margin than the capture shows, because the tool does not see this wait | `lora_pkt_fwd.c`, `thread_up`, lines 2013 and 2457 to 2485; the time: lines 81, 165 and 1997; `ackr`: lines 1760 to 1764 |
| F28 | ELoRa has the queue of the old `packet_forwarder`: an order must arrive 32.5 ms before its transmission (30 + 1.5 + 1 ms), and not 42.5 ms. It reads its radio every 10 ms, and after each packet it waits for the `PUSH_ACK`, 2 x 50 ms at the most (as in F27). Its example puts 2 ms between the gateways and the outside, in each direction. So an order needs a margin of about 5 ms plus the wait of its uplink, and not 0 | `third-party/packet_forwarder/jitqueue.cc`, lines 35 to 39 and 162; `model/app/udp-forwarder.h`, lines 54 and 59, `udp-forwarder.cc`, `ThreadUp`; `examples/elora-tts-example.cc`, line 208 |
| F29 | It asks The Things Stack for RX1 after 1 s, and for the plan `EU_863_870`, whose RX2 uses SF12. An ACK then needs 1.2 s on the radio, and 2.3 s if it contains the first MAC commands. During this time the gateway cannot send another answer, and the server sends no order for it | `helper/the-things-stack-helper.cc`, lines 302, 311 and 405 |
| F30 | The Things Stack: the server asks Redis to wait until the time of its next order (`XREADGROUP` with `BLOCK`, in ms). If Redis answers less than 1 ms before this time, the server asks for a wait below 1 ms. `go-redis` 9.18.0 writes it as 0, and for Redis 0 has no end. The order then stays in the queue until the next uplink, and it is too late: `NO_ORDER`. It does not depend on `d`, and it is rare: Redis must answer at the end of its cycle of 100 ms (F26). `go-redis` 9.24.0 writes 1 ms (pull request 4292, 13 November 2026). The server still asks for 9.18.0, also in its development branch on 28 December 2026 | `pkg/redis/redis.go`, `dispatchTask`; `go.mod`, `replace`; `go-redis` 9.18.0, `stream_commands.go`, `XReadGroup`. Observed in `data/e17` and `data/e19`: each uplink without an order is where `p` starts again after its longest value |

F6 and F7 decide the second ground truth (requirement V2). F8 is the reason
for `mac_commands_disabled` in the bench configuration. F9 means that the
server can count an ACK as sent although the gateway never transmitted it. F13
means that E3 and E8 show what the programs do, not an operation that the law
permits: 873 answers in one hour at SF7 in RX1, 311 at SF12 and 2493 at SF9 in RX2.

## 4. Requirements

The column "Proposal" gives the section or the table of the project proposal
(version 3, 17 November 2026) that promises the item. A requirement with a
number in this column cannot be removed.

### Tool `downlinkscope`

| ID | Requirement | Proposal | Test |
|---|---|---|---|
| T1 | Read a capture file (`-r FILE`). Root rights are not necessary | 4.1 | golden capture |
| T2 | Decode the six Semtech message types; count and report each malformed datagram | 4.2, module 2 | unit, golden capture |
| T3 | Link an order to its uplink with `txpk.tmst - rxpk.tmst` equal to `R` or `R + 1 s`, and the device address (section 9) | 4.2, module 4 | unit, random traffic with the truth |
| T4 | Link a `TX_ACK` to its order with the token and the order of arrival (F3, section 9) | 4.2, module 4 | unit: two orders with one token |
| T5 | Compute the margin: `cap(PUSH_DATA) + (txpk.tmst - rxpk.tmst) - m - cap(PULL_RESP)` | 4.3 | unit, with a wrap of the 32-bit counter |
| T6 | Give one class to each uplink: `RX1`, `RX2`, `LOST`, `NO_ORDER` | 4.4 | golden capture |
| T7 | Export CSV (`-o FILE`, section 10): one line for each uplink, with the text of the `TX_ACK` (31 bytes at most) in its own column | 4.2, module 6 | golden CSV, equal byte for byte |
| T8 | Live capture on an interface (`-i IF`) with the filter `udp port 1700`. It gives the same CSV as the capture file of the same traffic. A stop signal loses no packet (D6). With `sudo`, the program gives up the rights of root before it reads the first packet (section 8) | 4.1, module 1 | live test; bench: comparison of the two CSV files |
| T9 | Mark an accepted order as `radio_busy` if the radio still transmits another order when the gateway needs it (F9, section 9) | | unit, golden capture |
| T10 | Decode the fields of the LoRaWAN frame that are not encrypted: message type, `DevAddr`, ACK bit, `FCnt`. Nothing is decrypted | 4.2, module 3; 4.5 | unit: known frame; comparison with another decoder |
| T11 | Display each decoded packet, one line for each packet (`-v`, section 8) | 6.1, part 3 | golden text |
| T12 | Display the indicators of a run (`-s`, section 11): rates of the four classes, number of orders for each `TX_ACK` code of the protocol, distribution of the margin | table 6, table 3 | golden text |
| T13 | Stay passive: the program contains no function that sends a packet | 4.1 | check in `make lint`; live test: 0 frames leave the interface |
| T14 | Write the packets of a live capture to a file (`-w FILE`, only with `-i`). This file gives the same result with `-r` (D7) | | live test |
| T15 | Put the copies of a frame together that several gateways received (section 13). One copy has the class of the frame, the others have the class `COPY` | | unit, random traffic with the truth |
| T16 | Display the round trip of the link and the time of the server for each gateway (`-d`, section 13), and the lost frames that are in time through another gateway | | unit, random traffic with a second implementation |
| T17 | Write one line for each repeated frame, each burst of join requests and each transmit time above the legal limit (`-a`, section 12) | part 9; F13 | unit, second implementation, random traffic with the truth |

### Bench

| ID | Requirement | Proposal | Test |
|---|---|---|---|
| B1 | Simulated ABP devices and one simulated gateway, which builds the Semtech packets byte by byte. MIC with AES-CMAC | 4.6, table 11 (TP 2) | RFC 4493 vectors, one known frame, answers of ChirpStack |
| B2 | The gateway decides with the original Semtech `jitqueue.c`, loaded without a change. The rule written in `refsim.py` is calculated too; a difference stops the run | | 42 500 us refused, 42 501 us accepted, same result across the counter wrap |
| B3 | An accepted order is dropped if the radio still transmits (F9), and the log shows it | | unit with a simulated clock |
| B4 | RX1 delay `R` and number of devices `N` are parameters | table 5 | dry run |
| B5 | The gateway writes a log of all packets that it sends and receives | 4.8 | comparison with the capture |
| B6 | One script starts each experiment and stores the parameters, the environment and the round trip measured with `ping` | 4.7, table 11 (TP 1) | content of a results folder |
| B7 | A diagnosis separates a failure of the name resolution from a failure of the connection to the server | table 11 (TP 4) | wrong name, wrong port, correct server |

### Validation and experiments

Each point has five repetitions. `points.csv` has the mean, the dispersion,
and the Wilson interval at 95 %. This interval is correct if the uplinks are independent, as for the
losses of E2. Near a limit they are not, so the interval of a limit comes from complete runs
(`limits.csv`, `data/README.md`).

| ID | Requirement | Proposal | Evidence |
|---|---|---|---|
| V1 | The classes of the tool are equal to the log of the simulated gateway: 4 delays, 200 uplinks or more, 100 % | 4.8, phase 1 | comparison table |
| V2 | The classes of the tool are equal to the gateway events of the bridge (F7), same runs | | comparison table |
| V3 | `p` is measured at `d = 0`, and the two limits are written in the journal before the campaign | table 2, 3.4 | journal entry with an earlier date |
| E1 | Delay `d`: 0 to 1000 ms, steps of 50 ms, and steps of 2 ms from 290 to 320 ms and from 392 to 412 ms, where the prediction puts the two limits. `R` = 1 s | table 5 | figure, data |
| E2 | Loss `q`: 0, 1, 5 and 10 %, at `d` = 100 and 380 ms | table 5 | figure, data |
| E3 | Devices `N`: 1, 10 and 50, at `d` = 100 and 380 ms. Collisions of orders, and orders accepted but not transmitted | table 5 | figure, data |
| E4 | RX1 delay `R` = 5 s, in the region and in the devices (F14): `d` from 0 to 1000 ms, steps of 50 ms, then 2200 ms, 2250 ms, steps of 5 ms from 2285 to 2330 ms, and 2400 ms | table 5, 3.4 | figure, data |
| E5 | Maximum delay: the value of `d` where the rate of RX1 goes below 50 %, with its uncertainty, compared with `(R - p - m) / 2`. From E1, and for the older gateway (`m` = 32.5 ms) from a sweep in steps of 2 ms from 306 to 332 ms and from 402 to 418 ms (*) | table 6 | table |
| E6 | `make reproduce` builds each figure again from the raw data in a new clone, on a second machine. The same machine measures a short E1: 28 delays, 3 runs for each one (section 18) | 8, method | log of the second machine, table |
| E7 | Only RX2 (`rx_window = 2`), `R` = 1 s: `d` from 0 to 1000 ms, steps of 100 ms, and steps of 2 ms from 802 to 828 ms (*) | | figure, data |
| E8 | Load and window: 10 and 50 devices with only RX1 at 100 ms, and with RX2 at SF9 (`rx2_dr = 3`) at 100 and 380 ms, compared with E3 | | figure, data |
| E9 | RX1 delay `R` = 5 s only in the devices (F14): `d` = 250, 350 and 500 ms, and steps of 3 ms from 303 to 330 ms and from 399 to 417 ms (*) | | table |
| E10 | A shorter time of the server: `deduplication_delay` = 50 ms, steps of 2 ms from 376 to 402 ms and from 436 to 452 ms (*). With E1, E4 and E5, each quantity of the equation changes alone one time | | table |

(*) These delays changed on 27 December 2026, before the first run of each experiment, because the server was faster (section 19).
The experiments E11 to E22 are in the sections 14 to 21.

## 5. Out of scope

Radio channel and collisions on air, duty-cycle enforcement, OTAA, Class B
and C, a real gateway (phase 2 of the proposal: no gateway
is available).

The detection of a repeated frame and of a burst of join requests (part 9 of
the proposal), and of a transmit time above the legal limit (F13), was optional.
It is now the requirement T17, and section 12 defines it.

## 6. Decisions

| # | Decision | Reason |
|---|---|---|
| D1 | Capture file and live capture use the same code after the opening of the source | tests are repeatable, no root rights, one capture can be analysed again |
| D2 | The simulated gateway uses the original Semtech acceptance code, from Python, through a small adapter | no doubt about a wrong copy, and no second simulator to maintain |
| D3 | The capture point is `gw0`, on the gateway side | no impairment there, so capture time is gateway time |
| D4 | `m` is a parameter, written with each result | two gateway generations have two values |
| D5 | The class comes from the accepted order, and the error text is only reported | `TOO_EARLY` and `TOO_LATE` can both mean a late order |
| D6 | After a stop signal, the program waits for the current block of the kernel, then reads the packets that were captured before the signal | the kernel gives the packets in blocks, up to 100 ms later. Test with a stop directly after the last packet: 0 of 44 packets read without this step, 44 of 44 with it. A later packet ends the program: else, it never stops while the traffic is faster than the output |
| D7 | The live mode can write the packets that it receives, and `-r` reads this file | two programs that capture the same traffic have time stamps that differ by 1 us, so only this file can give an equal result |
| D8 | A second implementation in Python (`tests/golden/reader.py`, `linker.py`) gives the expected texts of the reference captures | two programs from one specification, without common code: a common error is improbable |
| D9 | An answer closes the older orders without an answer | the gateway answers in the order of arrival. Unit tests have the difficult cases (two orders with one token, a lost answer). In 150 random captures whose truth is known (`tests/golden/compare_links.py build/downlinkscope 150`), 0 of 79,800 uplinks get a wrong class. This traffic does not contain the one case where the rule fails: section 9, "Answers", limit |
| D10 | An uplink whose window is not over at the end of the capture does not count in the rates | its class can still change. A rate with such uplinks depends on the moment of the stop |

## 7. Predictions, published before the measurements

This section is on GitHub before the first run of E1, and it does not change
after that. The run of the CI for this commit has the date of GitHub, and each
experiment has its dates in `runs.csv`. An older version of 22 December used
`p` = 314 ms, from a test without the bench.

### Measured values

| Value | Result | Source |
|---|---|---|
| `p` | median 341.6 ms, 5 %: 319.2 ms, 95 %: 358.4 ms. Median of one run: 327.7 to 355.3 ms | campaign `e0`: 60 runs, 3000 uplinks, `d` = 0, 100 and 200 ms (`data/e0`) |
| `p` in the time | mean of the medians: 343.8 ms for the first 20 runs, 336.7 ms for the last 20 | `e0`. The delay has no visible effect (`docs/JOURNAL.md`) |
| `e` | 0.80 ms | `e0` |
| `k` | 0.70 ms | `e0`: time in the log of the gateway, compared with the capture |
| `p2` | 1.60 ms | `data/validation`, `data/server-time`. In `e0`, no order goes to RX2 |
| `m` | 42.5 ms | F5 |

### Limits

The limit is the first delay where fewer than half of the uplinks get their
order in time. The interval is the same calculation with the values of `p` of each
run alone: the lowest and the highest limit.

| Experiment | Window | Limit for `d` | Interval |
|---|---|---|---|
| E1: `R` = 1 s | RX1 | 307.2 ms | 300.4 to 314.2 ms |
| | RX1 or RX2 | 403.0 ms | 399.6 to 406.5 ms |
| E5: `m` = 32.5 ms, the older gateway | RX1 | 312.2 ms | 305.4 to 319.2 ms |
| | RX1 or RX2 | 405.5 ms | 402.1 to 409.0 ms |
| E4: `R` = 5 s in the region and in the devices | RX1, and RX2 never helps | 2307.2 ms | 2300.4 to 2314.2 ms |
| E7: only RX2, `R` = 1 s | RX2 | 807.2 ms | 800.4 to 814.2 ms |
| E9: `R` = 5 s only in the devices, `p` + 4 s (F14) | RX1 | 307.2 ms | 300.4 to 314.2 ms |
| | RX1 or RX2 | 403.0 ms | 399.6 to 406.5 ms |
| E10: `p` - 150 ms (`deduplication_delay` = 50 ms) | RX1 | 382.2 ms | 375.4 to 389.2 ms |
| | RX1 or RX2 | 440.5 ms | 437.1 to 444.0 ms |

`data/prediction-e1.csv`, `-e4.csv`, `-e5.csv`, `-e7.csv`, `-e9.csv` and `-e10.csv` have
the rate of each class for each delay, with its interval (`bench/model.py`).

### Loss (E2)

`q` is the loss in each direction. A capture at the gateway sees each uplink, so
the class depends on the packets that come back.

| `q` | `d` = 100 ms: RX1 | NO_ORDER | `d` = 380 ms: RX2 | LOST | NO_ORDER |
|---|---|---|---|---|---|
| 0 % | 100.0 % | 0.0 % | 100.0 % | 0.0 % | 0.0 % |
| 1 % | 98.0 % | 2.0 % | 96.1 % | 2.0 % | 2.0 % |
| 5 % | 90.2 % | 9.8 % | 81.5 % | 8.8 % | 9.8 % |
| 10 % | 81.0 % | 19.0 % | 65.6 % | 15.4 % | 19.0 % |

- RX1 at 100 ms: `(1 - q)^2`. The uplink and the order cross the link.
- RX2 at 380 ms: `(1 - q)^4`. The uplink, the first order, its refusal and the
  second order cross the link.

### Load (E3 and E8)

Each device sends one confirmed uplink in each period of 20 s, at a random time.
The values come from a simulation (`bench/load.py`) with the original queue of the
gateway (F5) and the measured values of `p`: 40 runs of 300 s for each line.
"Accepted" is the part of the uplinks with an accepted order, "transmitted" the
part whose order leaves the antenna (F9). The range contains the mean of five runs
in 95 % of the cases. The table is also in `data/prediction-load.csv`.

| Setting | Devices | `d` | Accepted | Transmitted | Range | Radio transmits |
|---|---|---|---|---|---|---|
| E3: RX1, then RX2 at SF12 | 1 | 100 ms | 100.0 % | 100.0 % | 100.0 % | 0 % |
| E3: RX1, then RX2 at SF12 | 10 | 100 ms | 99.3 % | 97.9 % | 96.6 to 99.2 % | 4 % |
| E3: RX1, then RX2 at SF12 | 50 | 100 ms | 81.4 % | 59.0 % | 56.6 to 61.4 % | 45 % |
| E3: RX1, then RX2 at SF12 | 1 | 380 ms | 99.8 % | 99.8 % | 98.9 to 100.0 % | 6 % |
| E3: RX1, then RX2 at SF12 | 10 | 380 ms | 95.1 % | 63.1 % | 61.0 to 65.2 % | 36 % |
| E3: RX1, then RX2 at SF12 | 50 | 380 ms | 79.1 % | 24.6 % | 24.2 to 25.0 % | 71 % |
| E8: only RX1 | 10 | 100 ms | 95.9 % | 95.9 % | 94.5 to 97.3 % | 2 % |
| E8: only RX1 | 50 | 100 ms | 82.1 % | 82.1 % | 81.1 to 83.1 % | 8 % |
| E8: RX1, then RX2 at SF9 | 10 | 100 ms | 99.9 % | 99.9 % | 99.6 to 100.0 % | 2 % |
| E8: RX1, then RX2 at SF9 | 50 | 100 ms | 93.0 % | 93.0 % | 92.1 to 93.9 % | 16 % |
| E8: RX1, then RX2 at SF9 | 10 | 380 ms | 95.1 % | 91.0 % | 88.8 to 93.1 % | 7 % |
| E8: RX1, then RX2 at SF9 | 50 | 380 ms | 79.1 % | 66.7 % | 65.8 to 67.6 % | 24 % |

- An ACK needs 1.155 s of radio at SF12, 0.144 s at SF9 and 0.041 s at SF7. At
  380 ms, each ACK goes to RX2. The part that is transmitted is then near
  `1 / (1 + N T / 20 s)`, with `T` the time on air.
- With 50 devices, RX2 at SF12 makes the result worse and not better: an order that
  is refused because of a collision in RX1 goes to RX2, where it blocks the radio
  for 1.155 s.
- The bench does not apply the legal limit of the transmit time (F13). The last
  column shows where a gateway that respects the law must transmit less: the limit is
  1 % for RX1 and 10 % for RX2.

### Rules of the comparison

The program `bench/analyse.py` applies these rules. It is published with them.

1. Limits (E1, E4, E5, E7, E9, E10). The rate of a delay is the rate of its five runs
   together. A rate can only decrease with the delay, so neighbours in the wrong
   order get their mean. Then the limit is the delay where the rate crosses 50 %, by
   linear interpolation. The prediction is correct if this limit is in the interval.
   The limit gets its own interval at 95 % from 2000 random draws of the runs.
2. The equation. `p` moves by some milliseconds from one hour to the next, so the
   interval of the prediction is wide, and a limit inside it does not prove much. A
   second comparison is stricter: the equation of section 2 is calculated again with
   the median `p` of the campaign itself. The equation is confirmed if the measured
   limit differs by 2.5 ms or less (RX1, or only RX2), or by 1.5 ms or less (RX1 or
   RX2). In 300 simulated campaigns with the runs of `e0`, a correct equation passed in
   97 % of the cases or more.
3. Each run of these experiments is compared with the interval of its delay. The
   interval goes from the lowest to the highest of the 60 runs of `e0`, so a new run
   is in it with a probability of 59/61 = 97 % if nothing else changes.
4. E2: the predicted rate is compared with the Wilson interval at 95 % of all the
   uplinks of a point. One point of 20 can be outside by chance.
5. E3 and E8: the mean of the five runs is compared with the range.
6. If the median `p` of a campaign, without the change of E9 and E10, is not in the
   range of the runs of `e0`, the report says it.

A difference between a prediction and a measurement is a result. The report
gives its cause, or says that the cause is not known.

## 8. Text of the option `-v`

### Lines

The program writes one line for each radio packet (`rxpk`, `txpk`), and one
line for each message without a radio packet. One space separates the parts.

    TIME NAME SOURCE > DESTINATION token=ABCD [gw=0123456789abcdef] [FIELDS]

| Part | Form |
|---|---|
| `TIME` | seconds after the first datagram, 6 decimals, right-aligned on 11 characters. It is negative if the capture is not in the order of time |
| `NAME` | name of the message, left-aligned on 9 characters |
| `SOURCE`, `DESTINATION` | `10.10.1.2:40000` or `[2001:db8::2]:40000` |
| `token` | the 2 bytes as received |
| `gw` | identifier of the gateway: `PUSH_DATA`, `PULL_DATA`, `TX_ACK` |

| Message | Fields, in this order |
|---|---|
| `PUSH_DATA`, one line for each `rxpk` | `tmst` `freq` `datr` `codr` `crc` `size`, then the LoRaWAN part |
| `PUSH_DATA` without a packet | `rxpk=0` |
| `PULL_RESP` | `tmst` `[imme=1]` `freq` `datr` `codr` `[ncrc=1]` `size`, then the LoRaWAN part |
| `TX_ACK` | `result` `[warning]` `[text]` |
| `PUSH_ACK`, `PULL_DATA`, `PULL_ACK` | none |

| Field | Form |
|---|---|
| `tmst` | number, or `none` for an order without a counter value |
| `freq` | MHz with 6 decimals: `freq=868.100000` |
| `datr` | `datr=SF7BW125`, or `datr=FSK50000` (bits for each second) |
| `codr` | `4/5`, `4/6`, `4/7` or `4/8`; `?` if it is not known |
| `crc` | `ok`, `bad`, or `none` (no CRC, or not known) |
| `ncrc` | `ncrc=1` if the order asks for a transmission without a CRC |
| `size` | the JSON field `size` |
| LoRaWAN part | data frame: `lorawan=CONFIRMED_UP addr=00d15000 fcnt=0 ack=0 port=1`, with `port=none` if the frame has no port, and ` opts=2` at the end if it has 2 bytes of options. Other frames: only the type |
| | bad packet: `payload=BAD_BASE64`, `payload=BAD_SIZE`, `lorawan=SHORT` or `lorawan=BAD_OPTIONS` |
| `result`, `warning` | `ACCEPTED`, a code of the protocol, or `UNKNOWN`. `warning` appears only if there is one |
| `text` | only if one of the two is `UNKNOWN`: its text (if the two are unknown, the text of the refusal), 31 bytes at most, between quotation marks. The bytes `"`, `\`, and each byte outside 0x20 to 0x7e become `\x0a`: a message must not control the terminal |

The LoRaWAN types are `JOIN_REQUEST`, `JOIN_ACCEPT`, `UNCONFIRMED_UP`,
`UNCONFIRMED_DOWN`, `CONFIRMED_UP`, `CONFIRMED_DOWN`, `REJOIN_REQUEST` and
`PROPRIETARY`. An FSK packet can also carry LoRaWAN (EU868 data rate 7). The type is in the three
highest bits of the first byte. The two lowest bits are the version (`Major`), which is 0 in all the
versions of LoRaWAN until now: the program does not check them.

### Malformed datagrams

    TIME MALFORMED error=FRAGMENT bytes=199
    TIME MALFORMED SOURCE > DESTINATION error=BAD_JSON bytes=156

The first form is for the network headers, with the captured bytes of the
frame. The second form is for the message, with the bytes of the datagram.

| Error of the network headers | Meaning |
|---|---|
| `TRUNCATED` | the capture kept fewer bytes than the headers announce |
| `NOT_UDP` | not IPv4 or IPv6 with UDP directly after it |
| `FRAGMENT` | the first part of an IPv4 datagram. The program does not join the parts |
| `BAD_HEADER` | lengths that do not agree |

The errors of a message are the names in `include/dls/semtech.h`. The bytes after the
header of a `PUSH_ACK`, a `PULL_DATA` or a `PULL_ACK` have no meaning, and the program
ignores them.

A malformed datagram is refused as a whole. So one `rxpk` that the program does not know, for example
with the modulation `LR-FHSS`, hides the other uplinks of the same `PUSH_DATA`, and their orders then count as
orders without an uplink. The number of malformed datagrams of the last line shows it.

The JSON text follows RFC 8259. The program also accepts what hides nothing: a text that is not UTF-8 (a gateway
can send one in the field `desc` of its status), a TAB, a CR or an LF in a text, a byte order mark at the start, and
the numbers `01`, `1.` and `-.5`. It refuses, with `BAD_JSON`: the other control bytes, the escape `\u0000`, one half
of a character that needs two `\u`, and more than 16 levels. If a name comes two times in one object, the first
one counts.

The filter of the capture is `udp port 1700`. So the later parts of an IPv4 datagram,
all the parts of an IPv6 datagram, and in a file the frames with a VLAN tag (802.1Q) do not
come to the program, and it does not count them.

### Last line and exit code

The last line goes to the standard error output, after the other lines:

    downlinkscope: 44 datagrams, 0 malformed; 20 packets, 0 malformed

A number that is not 0 is explained, in the order of the tables and of the
header files: `19 malformed (FRAGMENT 1, SHORT 2)`. The errors of a packet are
`BAD_BASE64`, `BAD_SIZE`, `LORAWAN_SHORT` and `LORAWAN_BAD_OPTIONS`. The packets
of a malformed datagram do not count. With `-i`, `; 0 dropped by the kernel`
follows.

If the kernel dropped packets, and if the program gives classes or indicators (each option but `-v` and `-w`), one
more line comes before the last one, because a lost order gives a wrong class:

    downlinkscope: 12 packets are missing: some classes can be wrong

| Exit code | Meaning |
|---|---|
| 0 | end of the file, or a stop signal after the start of a live capture |
| 1 | the source or the output failed, a stop signal came before the end of a file, a list is full (section 9), or there is no memory. The packets before it are in the output, and one line of the standard error output gives the reason |
| 2 | wrong options |

The stop signals are `SIGINT`, `SIGTERM` and `SIGHUP`, which comes at the end of a terminal. If the
caller ignores `SIGHUP` (`nohup`), the program continues. After the last packet, these signals have no
effect any more: a second Ctrl-C must not cut the results.

### Files, and the rights of root

The program opens the source, gives up its special rights, then opens the file of `-o`, then the
file of `-w`. If one of these steps fails, an older file of `-o` keeps its content. The file of `-o` or
`-w` cannot be the standard output too, if this is a normal file. In a pipe or a terminal, the texts
of the two are mixed.

Only the opening of a live capture needs the right `CAP_NET_RAW`:

- After `setcap`, a normal user has this right. The program gives it up, with `capset`.
- With `sudo`, the program takes the user and the group of `SUDO_UID` and `SUDO_GID`, and the other groups of
  this user. If this is not possible, or if one of the two is not a number of a user, it stops. The files of `-o`
  and `-w` then belong to this user, and it can write them only where this user can.
- If its file is set-user-ID root, the program takes the user and the group of the person who started it.
- In a shell of root, without `SUDO_UID`, it stays root.

## 9. Linking and classes

### Uplinks

An uplink is an `rxpk` with a LoRaWAN data frame that goes up
(`UNCONFIRMED_UP`, `CONFIRMED_UP`) and a CRC that is not bad. Each uplink gives
one line of the CSV file, in the order of the capture. The other `rxpk` are
only counted.

### Orders

Each `txpk` is an order, also one with a payload that is not correct. But a malformed `PULL_RESP`
(section 8), for example with the data rate `SF13BW125`, is not an order: it counts only as malformed.
An order belongs to an uplink if the four conditions are true:

1. its frame is a data frame that goes down, with the same device address, and
   it is not immediate: the gateway ignores the `tmst` of an order with `imme`;
2. `txpk.tmst - rxpk.tmst`, modulo 2^32, is exactly `R` (window RX1) or
   `R + 1 s` (window RX2);
3. the uplink is before the order in the capture;
4. the order was captured 2^31 us (35.8 min) after the uplink at the latest.
   After that time, the value of the counter is ambiguous.

If more than one uplink is possible, the last one counts. If an uplink gets
several orders for the same window, the first accepted one counts, and without
an accepted one the last one. "First" and "last" are positions in the capture,
for the datagrams of all the sections.

The conditions do not name the gateway. If two gateways receive a frame at the same
value of their 32-bit counters, an order can go to the wrong copy. The two counters
start at different times, so the probability is 1/2^32 for each frame.

### Answers

The gateway answers the orders one after the other, and the RX2 order has the
token of the RX1 order (F3). So a `TX_ACK` answers the oldest order without an
answer that has the same token, has the same two addresses (IP address and port)
in the other direction, and was captured 10 s before at the most. The orders
between the same two addresses that are older than this one and have no answer
are then closed: they never get one.

Limit. If an order gets no answer (F11, or a lost datagram), and a newer order of the same gateway has the same
token less than 10 s later, the answer of the newer order goes to the older one. The two classes can then be
wrong. A token is a random number of 16 bits, so each newer order in these 10 s has a probability of 1/65,536. The
random traffic of the tests does not contain this case. If the network doubles a `TX_ACK`, the second one has
no order any more: it counts in "0 TX_ACK without an order" of section 11.

### Values of an order

| Value | Calculation |
|---|---|
| lead | `txpk.tmst - rxpk.tmst`: `R` or `R + 1 s` |
| arrival | `cap(PULL_RESP) - cap(PUSH_DATA)` |
| margin | `lead - m - arrival`. Above 0, the order comes in time |

### Classes

| Class | Condition |
|---|---|
| `RX1` | the order for RX1 was accepted |
| `RX2` | else, the order for RX2 was accepted |
| `LOST` | else, there was at least one order |
| `NO_ORDER` | there was no order |

An order is accepted if its `TX_ACK` has no error, with or without a warning. An
order without a `TX_ACK` was not accepted: the gateway does not answer an order
with a format error (F11).

An uplink of the class `LOST` or `NO_ORDER` is open at the end of the capture if no
later datagram, correct or not, has a time of `R + 1 s` or more after it, and if its
order for RX2 (the one that counts) was not refused. Its class can still change, so
the indicators do not count it. If the clock of the capture goes back, the last datagram
does not have the largest time: so each later datagram counts, and not only the last one.

After this time, only one change is still possible: `NO_ORDER` becomes `LOST` if a very late order comes. This needs a
delay `d` above `(R + 1 s - p) / 2`, 845 ms for `R` = 1 s on the bench, and a capture that ends less than
`2d + p` after the uplink. The device gets no answer in the two cases.

### A wrong value of `R`

If `-R` is not the value of the network, the orders belong to no uplink or to the wrong window. So the
program looks for two signs, and writes the first one that it finds on the standard error output.

1. There are orders for RX2, and none for RX1. Then `R` is one second too short, or the server uses only
   RX2. The number is that of the orders for RX2:

       downlinkscope: 50 orders come 2 s after an uplink of their device, and R is 1 s: check -R, or the server uses only RX2

2. Orders without an uplink come 1 to 16 whole seconds after an uplink of their device (the last uplink
   that gives a whole number: with two gateways, it is often not the last one). The text has the most
   frequent number of seconds:

       downlinkscope: 50 orders come 5 s after an uplink of their device, and R is 1 s: check -R

The program uses one value of `R` for all the devices. In LoRaWAN, each device can have its own RX1 delay. If some
devices of the network have another value, their answers get the wrong class, and there is no line if the orders
of the other devices are correct. So start the program one time for each value, and use only the devices with this
value in its CSV file.

### Longest capture

The linking keeps each uplink, each order, each `PUSH_DATA` and each report of a gateway until the end. This is
0.3 kilobytes for each uplink with its order. The lists have free places, and the calculation of the results needs
more: measured, 97 megabytes in total for 139,000 uplinks with their orders (0.7 kilobytes for each one). Each of
these four lists has 2,097,152 elements at the most. If one of them is full, the results end there, and the exit code
is 1. The lines of `-v` and the first two alarms of `-a`
go on, because they do not need the lists: who sends many messages must not stop the alarms. All the lists together
need 0.7 gigabytes at the most, also if a hostile sender invents uplinks. With the calculation of the results, the
program needed 0.81 gigabytes for an artificial capture that fills the four lists (8.4 million datagrams).

The time has no such limit. An order without an uplink makes the program look at each uplink of the last 35.8
minutes: with 100,000 uplinks, this needs about 0.4 ms. So a hostile sender of many uplinks and many orders can make
a live capture lose packets, and the last line then has their number. After the last packet, the program sorts the
uplinks to find the copies of a frame (section 13), so many uplinks at the same time are not a problem: it needed
32 s in total for the artificial capture above, with one time for all the uplinks.

### Busy radio (T9)

The gateway takes an accepted order from its queue 30 to 40 ms before the
start, and drops it if the radio still transmits (F9). The program replays this
for each gateway (the `gateway` of the uplink), because each one has its own
radio. It takes the accepted orders that count, sorted by their start
`cap(PUSH_DATA) + lead`; with the same start, the order that was captured first
comes first. If `start - 35 ms` is before the end of the last transmitted order,
the radio is busy, and the order is not transmitted. Else it is transmitted,
and its end is `start + time on air`.

The gateway looks at its queue each 10 ms, so it takes an order at an unknown moment
between 40 and 30 ms before the start, and the program uses 35 ms. If a frame ends in
this interval, the two can decide differently, and each one is correct with its own last
frame. The validation counts such an order as `boundary` and not as a difference.

Limit. An order without an uplink (a join accept, an immediate order, an order with a GPS time) is not
in this calculation. The start of an immediate order and of an order with a GPS time is not known. The start of a join
accept could be calculated from its join request, but the program does not do it. So the radio can be busy more
often.

The time on air is the calculation of the gateway (`loragw_aux.c`), in whole
microseconds:

- LoRa: `T = 1000 * 2^SF / BW` (BW in kHz). Payload symbols:
  `n = ceil(max(0, 8*size - 4*SF + 16*crc + 8*(SF >= 7) + 20) / (4*(SF - 2*low))) * (cr + 4)`,
  with `low = 1` for SF11 and SF12, else 0; `cr = 1` for 4/5 to `cr = 4` for 4/8,
  and 1 if it is not known; `crc = 0` if the order has `"ncrc": true`, else 1.
  Time: `(8 + 4.25 + 8 + n) * T`, with 6.25 and not 4.25 for SF5 and SF6.
- FSK: `(9 + size + 2*crc) * 8 * 10^6 / datr`.

The divisions by `BW`, by 4 and by `datr` are integer divisions.

## 10. CSV file (`-o FILE`)

One line with the names of the columns, then one line for each uplink. The
separator is a comma, a line ends with LF, and no column has quotation marks.

| Column | Content |
|---|---|
| `time_s` | time of the uplink, as `TIME` in section 8, without spaces |
| `gateway`, `dev_addr`, `f_cnt` | the uplink. `gateway` and `dev_addr` in hexadecimal |
| `confirmed` | 1 or 0 |
| `tmst`, `freq_mhz`, `datr`, `size` | same forms as in section 8 |
| `class` | section 9, or `COPY` (section 13) |
| `complete` | 0 if the uplink is open, else 1 |
| `rx1_arrival_ms`, `rx1_margin_ms`, `rx1_answer` | the order for RX1. Three empty columns if there is none |
| `rx2_arrival_ms`, `rx2_margin_ms`, `rx2_answer` | the same for RX2 |
| `radio_busy` | 1 if the order that gives the class RX1 or RX2 met a busy radio, else 0 |
| `m_ms`, `rx1_delay_s` | the parameters `m` and `R` of this run of the program |

The values in milliseconds have 3 decimals.

`answer` is `NONE` for an accepted order, `warn:` and the text of the warning for an
accepted order with a warning, `NO_TX_ACK` if there is no answer, and else the text of the
refusal. The text has 31 bytes at the most, as in section 8. If a gateway really sends the
text `NO_TX_ACK`, the column is `\x4eO_TX_ACK`. In a text, each byte that is not a letter, a digit, a space, `_` or
`.` becomes `\x2c`: the text cannot end a column, and it cannot start a formula
in a spreadsheet program.

## 11. Indicators (`-s`)

The program writes this text to the standard output, directly after the lines of
`-v`, if any. If the capture has copies of a frame (section 13) or reports of a
gateway (`txnb`, at the end of this section), the text has more lines.
Example: `smoke-d380.pcap`, a real capture of the bench.

    Uplinks: 10, confirmed: 10, open at the end: 0

    Confirmed uplinks (R = 1 s, m = 42.500 ms)
      RX1                          0    0.0 %
      RX2                         10  100.0 %
      LOST                         0    0.0 %
      NO_ORDER                     0    0.0 %

    Answers to the orders
      NONE                        10
      NONE with a warning          0
      TOO_LATE                     0
      TOO_EARLY                   10
      COLLISION_PACKET             0
      COLLISION_BEACON             0
      TX_FREQ                      0
      TX_POWER                     0
      GPS_UNLOCKED                 0
      another text                 0
      no TX_ACK                    0

    Margin of the orders in ms
              orders        min        5 %       50 %       95 %        max
      RX1         10   -146.666   -146.666   -144.780   -136.177   -136.177
      RX2         10     89.637     89.637     93.302    101.484    101.484

    Sign of the margin equal to the answer: 20 of 20
    Accepted orders with a busy radio: 0
    Not used: 0 packets with a bad CRC, 0 packets that are not uplink data, 0 orders without an uplink, 0 TX_ACK without an order

- The first four spaces of each line above belong to this document, not to the
  text. Formats of `printf`: `"  %-22s%8lu %6s %%\n"` for a class, with the rate
  as text; `"  %-22s%8lu\n"` for an answer; `"  %-4s%10lu%11s%11s%11s%11s%11s\n"`
  for a margin. The line of the names has the same widths:
  `"  %-4s%10s%11s%11s%11s%11s%11s\n"`.
- "Open at the end" counts the confirmed uplinks that are open (section 9). The
  four classes and their rates count the other confirmed uplinks. One decimal, a
  half is rounded up. Without such an uplink, the rate is `-`.
- The answers count all orders of the capture, also those without an uplink.
- "Not used": a packet with a bad CRC counts only as such. Each other `rxpk` that
  is not an uplink is a packet that is not uplink data.
- The margins use the orders that count, of all uplinks. The value for `q` % is the
  value at the position `ceil(q * n / 100)` of the sorted list of `n` values.
  Without an order, the five values are `-`.
- "Sign of the margin": the same orders, if their answer is `NONE` (with or
  without a warning), `TOO_LATE` or `TOO_EARLY`. The sign is equal if the order was
  accepted and the margin is above 0, or if it was refused and the margin is 0
  or less. A difference shows that `m` is not the value of this gateway.
- "Accepted orders with a busy radio" counts the orders, not the uplinks.

### Orders that the gateway transmitted (`txnb`)

A gateway sends a status each 30 s: the object `stat` of a `PUSH_DATA`. Its field `txnb` is the
number of packets that it transmitted since the last status (F20). An accepted order that the
gateway drops because its radio is busy (F9) is not in this number. So the capture of a real
gateway shows how many answers the server counts and the antenna never sent, without the
calculation of T9.

If one gateway or more has a line, this text comes after `Not used`, after one empty line:

    Orders that the gateway transmitted (txnb)
      gateway             reports     period_s  accepted      txnb  difference
      d15c000000000001         20   570.012345       120       113           7

- Formats: `"  %-16s%11s%13s%10s%10s%12s\n"` for the names, and the same widths for the values.
- One line for each gateway (EUI) with two reports or more, in the order of the EUI. A report is a
  `PUSH_DATA` that is not malformed and has a `stat`, alone or together with packets.
- `txnb` must be an integer from 0 to 2^32 - 1, as the other integers of a message. If one report of a
  gateway has no such `txnb`, this gateway has no line, because its sum would be too small. The
  datagram stays correct.
- `period_s`: from the first to the last report of this gateway in the capture, in the form of
  `TIME` (section 8). `txnb`: the sum of all its reports after the first one.
- `accepted`: the accepted orders of this gateway (the EUI of the `TX_ACK`), if their time is after the
  first report and not after the last one. The time of an order that belongs to an uplink is
  `cap(PUSH_DATA) + lead - 35 ms`: the gateway counts a packet when it takes it from its queue. Each
  accepted order counts, also if it is not the one that counts for its window. The time of an order
  without an uplink, for example a join accept, is the time of its `TX_ACK`, because its start is not
  known.
- `difference`: `accepted - txnb`. It can be negative.
- Limits: the gateway reads its counter some milliseconds before it sends the report, so one order at
  each end of the period can be on the wrong side. A beacon counts in `txnb`. If the capture does not
  have all the reports of the period, the sum is too small.

## 12. Alarms (`-a`)

With `-a`, the program writes one line for each sign that needs the attention of the
administrator. The first two show an attack that the Semtech UDP protocol permits: it
does not authenticate the gateway, so each program that can reach the UDP port of the
server can send a frame that it captured before, or many join requests. The third one
shows a gateway that transmits longer than the law permits:

    TIME ALARM REPLAY gw=EUI addr=ADDR fcnt=N first=TIME newest=N
    TIME ALARM JOIN_BURST gw=EUI joins=10 window=10s
    TIME ALARM TX_TIME gw=EUI band=LOW-HIGH used=SECONDS limit=SECONDS

    106.750000 ALARM REPLAY gw=d15c000000000002 addr=00d15001 fcnt=4 first=41.200000 newest=9

- `TIME` and the fields have the forms of section 8. `first` has the form of
  `TIME`, without spaces. With `-v`, the line comes directly after the line of its
  packet. `TX_TIME` needs the complete capture: its lines come after the last packet.
  With `-s`, the indicators end with five lines more, see "Transmit time".
- The first two rules use the packets (`rxpk`) of the correct `PUSH_DATA` messages, if
  the packet is not malformed and its CRC is not bad.

### Repeated frames

Two uplink data frames are the same frame if they have the same device address, the
same counter and the same MIC (the last 4 bytes). A repeated frame is often normal:

- A device that gets no answer to a confirmed uplink sends the same frame again.
- Two gateways can receive the same frame.

So the order decides. For each device address, the program keeps the last 64
different frames, in the order of their first arrival. The last one is the newest.

| Frame | Meaning |
|---|---|
| not in the list | new: it becomes the newest one |
| equal to the newest one | normal, no alarm |
| equal to an older one | `REPLAY`: a device that sent a newer frame never goes back |

`first` is the time of the first arrival, and `newest` the counter of the newest
frame. A replay does not change the list.

Limits. A device that starts again from an old counter with the same keys and the
same data sends the same bytes: nobody can see the difference. LoRaWAN 1.0.4 forbids
this. If the links of two gateways have very different delays, a late copy can come
after the next frame of the device, and it gives a false alarm. A frame that is older than the
last 64 frames of its device looks new, and gives no alarm.

### Bursts of join requests

The rule counts the frames `JOIN_REQUEST` of each gateway. A burst is present if the
last 10 of them, with the present one, came in less than 10 s: the largest of the 10 times minus the
smallest one, because the clock of the capture can go back. The first join request
of a burst that fulfils this gives one alarm. The next alarm of this gateway is
possible after a join request that does not fulfil it.

A burst is not always an attack: after a power cut, many devices join at the same
time.

### Transmit time

F13 gives the limit. No program of the bench applies it, and the server does not
calculate it. The program adds the time on air (section 9) of the orders that the
gateway transmits: the order counts for its uplink (section 9), the gateway accepted
it, and its radio was not busy (T9). The sums are separate for each gateway (the EUI
of the uplink) and each band:

| Frequency of the order in MHz | Name in the text | Limit in one hour |
|---|---|---|
| 865.0 or more, below 868.0 | `865.0-868.0` | 36 s |
| 868.0 to 868.6 | `868.0-868.6` | 36 s |
| 869.4 to 869.65 | `869.4-869.65` | 360 s |

An order in no band does not count. The start of a transmission is the one of
section 9 (T9), its end is the start plus the time on air. For each transmission, the
value `used` is the sum of the times on air of this one and of the earlier ones that
start less than 3600 s before its end. "Earlier" is the order of the starts; two equal
starts keep the order of the capture.

One alarm is written if `used` is above the limit and the value of the transmission
before it, in the same gateway and band, was not. `TIME` is the end of the
transmission. The lines are in the order of `TIME`, then of the gateway, then of the
band. `used` has three decimals (milliseconds, a half is rounded up):

    3600.107000 ALARM TX_TIME gw=d15c000000000002 band=869.4-869.65 used=360.382s limit=360s

With `-s`, the indicators end with an empty line, then these lines. They come after the
block of `txnb` (section 11), if there is one, and before the text of `-d` (section 13).
The value is the highest `used` of all gateways, or 0:

    Alarms: REPLAY 1, JOIN_BURST 0, TX_TIME 0
    Highest transmit time in one hour
      865.0-868.0 MHz      0.000 s of  36 s
      868.0-868.6 MHz     30.912 s of  36 s
      869.4-869.65 MHz   213.688 s of 360 s

Formats of `printf`: `"  %-16s%10s s of %3d s\n"`, the value as text.

Limits. The law also permits a longer time to a gateway that listens before it
transmits (LBT with a change of the frequency). The capture does not show this. An order without an
uplink, for example a join accept, is not in the sum, so `used` can be too small: the line "Not used" of `-s` has
the number of these orders.

### Memory

A hostile sender can invent addresses, so the lists of the alarms have a limit: 4096 device
addresses and 256 gateways. A new one replaces the one whose last frame is the
oldest. `TX_TIME` also needs the lists of the linking (section 9).

## 13. Several gateways, and where the time goes

### Copies of a frame (T15)

Several gateways can receive the same frame. Each one sends its own `PUSH_DATA`, with its
own `tmst`. The server gives the answer to one of them (F17), so the other copies get no
order. That is normal, and it is not a loss.

The program takes the uplinks (section 9) in the order of the capture, and puts copies
together. An uplink is compared with the last frame that has the same device address,
the same frame counter (`FCnt`) and the same MIC (the last 4 bytes). It is one more copy
of this frame if two conditions are true. Else it is a new frame, for example a repetition.

1. It was captured less than `R + 1 s` after the first copy of the frame: a device sends
   nothing before the end of its second window.
2. If the frame already has a copy of the same gateway (EUI), the `tmst` of the uplink and of the
   first such copy differ by less than 100 ms, in one direction or the other, modulo 2^32. A
   gateway can receive one transmission two times, for example with two antennas, and its
   counter then has almost the same value.

The class of a frame is the best class of its copies, in the order `RX1`, `RX2`, `LOST`,
`NO_ORDER`. The copy that has this class keeps it; if there are several, the first one
in the capture. All the other copies get the class `COPY`. So each frame has exactly one
line with one of the four classes. The other columns of a `COPY` have the values that they
have without this rule: `complete` and `radio_busy` use the class of section 9, and not `COPY`.

The indicators of `-s` count frames: an uplink of the class `COPY` counts in "Uplinks" and
nowhere in "confirmed", "open at the end", the four classes and the rates. If there is one
or more confirmed uplink of the class `COPY`, a line with their number comes directly after
`NO_ORDER`, with the format of an answer:

      COPY                        50

"Answers to the orders", "Margin of the orders" and "Busy radio" count orders. They do
not change. Without a copy, each output is the same as before.

### Where the time goes (`-d`, T16)

The arrival of an order has two parts: the time of the link, there and back, and the
time of the server. The capture shows both, because the server program that receives a
`PUSH_DATA` answers it at once with a `PUSH_ACK` (F18).

- A `PUSH_ACK` answers the last `PUSH_DATA` before it that is not malformed (section 8), has the
  same token, the same two addresses (IP address and port) in the other direction and no
  `PUSH_ACK` yet, and was captured 10 s before at the most.
- Round trip of an uplink: `cap(PUSH_ACK) - cap(PUSH_DATA)` of its datagram.
- Time of the server for an uplink: the arrival (section 9) of the first order in the capture
  that belongs to this uplink, for RX1 or for RX2, also if this order does not count, minus the
  round trip. An uplink without a round trip or without an order has none.
- If two `PUSH_DATA` with one token wait at the same time, their round trips can be
  exchanged. A time of the server below 0 shows this.

With `-d`, the program writes this text to the standard output, after the text of `-s`, if any.
It has one block for each gateway that has an uplink, in the order of the EUI, and an empty line
after each block. If there is also a text of `-s`, one empty line separates the two. Without an
uplink, `-d` writes nothing, also not this empty line. All uplinks count, also those that are not
confirmed and the class `COPY`.

    Gateway d15c000000000001: 50 uplinks, 50 with a round trip, 26 with an order
                               min        5 %       50 %       95 %        max
      Round trip in ms     580.402    580.455    580.801    581.300    582.013
      Server in ms         311.204    319.330    341.556    358.402    363.118
      RX1 in time up to a round trip of 615.944 ms, RX2 up to 807.972 ms

- The first four spaces of each line above belong to this document.
- First line: `"Gateway %s: %lu uplinks, %lu with a round trip, %lu with an order\n"`. The last number
  counts the uplinks with one order or more, also without a round trip. The words stay the same for
  the number 1.
- Lines 2 to 4: `"  %-17s%11s%11s%11s%11s%11s\n"`, with an empty first text for the names of the
  columns. The value for `q` % is the one of section 11. Without a value, the five texts are `-`.
- Last line: `S` is the value for 50 % of the time of the server. An order for RX1 is in time if
  `round trip + S + m < R`: the limit is `R - m - S`. After a refusal, the refusal and the
  order for RX2 need one more round trip: the limit is `(R + 1 s - m - S) / 2`, rounded down to
  1 us, but not less than the limit of RX1. A limit below 0 is `0.000`. If no uplink has a time of
  the server, the line is `  No time of the server: no limit`.
- The two limits are valid for a server that sends the order for RX2 only after a refusal,
  as ChirpStack does with its default setting.

If one frame or more has copies from two different gateways (EUI), two lines come at the end, after
the last empty line:

    Frames of several gateways: 50, answer through d15c000000000001: 26, d15c000000000002: 24
    LOST: 24, in time through another gateway: 24

- The first line counts the frames with copies from two gateways or more. "Answer through" gives, for
  each gateway that has a block, in the same order, the number of these frames whose copy with the
  class (not `COPY`) belongs to this gateway and has an order.
- "LOST" counts the frames of the first line that have the class `LOST`, if the copy with the class is
  not open (section 9). For each one, the program calculates if the same answer would be in time
  through another gateway. The first order of the copy with the class leaves the server at
  `cap(first order) - round trip / 2`, with the round trip of the same copy, and needs half of the
  other round trip to the other gateway. So its arrival there is
  `A = cap(first order) - round trip / 2 + other round trip / 2 - cap(other PUSH_DATA)`, each
  half rounded down to 1 us (towards minus infinity). The answer is in time if `A + m < lead` of this
  order, or, if it is an order for RX1, if `A + other round trip + m < R + 1 s` (RX2, after a refusal
  of RX1). The frame counts in the second number if this is true for one copy or more of another
  gateway (EUI). A copy without a round trip gives no result, and neither does a frame whose copy
  with the class has no round trip.

Limits. The second line assumes that the two directions of a link have the same delay, and
that all the gateways are captured with one clock. For gateways in different places,
`mergecap` makes one file of several captures; their clocks must agree to one millisecond.

## 14. Predictions of E11 to E16, published before their first run

This section is on GitHub since 26 December 2026, before the first run of E11, and it does not change after that.
It uses the values of section 7, without a change: `p`, `e`, `k` and `p2` of that section, `m` = 42.5 ms.
The limits of E1 were known at this time, but no value of E1 is in this section. The tables here have
rounded ranges. The comparison uses the files `data/prediction-e11.csv` to `-e15.csv` and
`data/prediction-limits-2.csv`.

### Two gateways (E11)

`d1` is the delay of the fast gateway, `d2` the delay of the slow one. The slow gateway has the better
signal, so the server takes it for the answer (F17), if its copy arrives in the 200 ms after the first one:

- `d2 - d1 < 200 ms`: the answer goes by the slow gateway. RX1 if `d1 + d2 + e + p + k + m < R`, else RX2
  if `d1 + 3 d2 + 2 e + p + p2 + k + m < R + 1 s`, else `LOST`.
- `d2 - d1 > 200 ms`: the server ignores the late copy, and the answer goes by the fast gateway, as in E1.

| `d1` ; `d2` | RX1 | RX2 | LOST |
|---|---|---|---|
| 50 ; 150, 50 ; 240 and 50 ; 260 | 100.0 % | 0.0 % | 0.0 % |
| 250 ; 350 | 91.8 % (50 to 100) | 8.2 % (0 to 50) | 0.0 % |
| 250 ; 380 | 11.2 % (0 to 42) | 88.8 % (58 to 100) | 0.0 % |
| 250 ; 440 | 0.0 % | 99.5 % (86 to 100) | 0.5 % (0 to 14) |
| **250 ; 460** | **100.0 %** (98 to 100) | 0.0 % (0 to 2) | 0.0 % |
| 290 ; 330 | 32.7 % (6 to 74) | 67.3 % (26 to 94) | 0.0 % |
| 290 ; 400 | 0.0 % | 100.0 % (98 to 100) | 0.0 % (0 to 2) |
| 290 ; 430 | 0.0 % | 98.7 % (74 to 100) | 1.3 % (0 to 26) |
| 290 ; 440 | 0.0 % | 57.2 % (24 to 94) | 42.8 % (6 to 76) |
| **290 ; 455 and 290 ; 480** | 0.0 % | 0.0 % | **100.0 %** |
| **290 ; 500** | **99.0 %** (76 to 100) | 1.0 % (0 to 24) | 0.0 % |
| 290 alone | 99.0 % (76 to 100) | 1.0 % (0 to 24) | 0.0 % |
| 290 ; 470, equal signal: one of the two at random | 49.5 % (43 to 56) | 0.5 % (0 to 3) | 50.0 % (44 to 56) |
| 290 ; 470, equal signal, priority 100 for the fast one and 1 for the slow one | 98.1 % (93 to 100) | 1.0 % (0 to 6) | 1.0 % (0 to 2) |

- With the better signal on the slow link, the second gateway can remove all the answers. A slower link
  repairs the network: the server does not see its copy any more.
- All the answers can be lost only if the fast link is slow too: `d1` above 253 ms.
- For the last two lines, the choice is random: 250 uplinks give 50 % with a standard deviation of 3.2 %,
  and 1 % with 0.6 %. So the range of these two lines is the range of a campaign, as in E14.

What shows that a fact is wrong: `LOST` at 290 ; 500 (the server keeps a later copy), or RX1 at 290 ; 455
(it uses the delay, or not the signal).

### Two directions (E12)

One gateway, and a different delay in each direction. For RX1, only the sum counts. The three settings have
the same sum, 610 ms: to the server and back 100 ; 510, 305 ; 305 and 510 ; 100. Each one gives 65.9 % in
RX1 (32 to 96) and 34.1 % in RX2 (4 to 68). With other values of `p` from run to run, the three rates can
differ by up to 24 points (95 % of the cases). The option `-d` gives the same round trip for the three
settings, 610.8 ms: a program at the gateway cannot see which direction is slow, and it does not need to
know it.

### The bridge on the gateway (E13)

The refusal of the order for RX1 does not cross the link. RX1 as in E1. RX2 if
`2 d + e + p + p2 + k + m < R + 1 s`.

| Window | Limit for `d` | Interval |
|---|---|---|
| RX1 | 307.2 ms | 300.4 to 314.2 ms |
| RX1 or RX2 | 806.4 ms | 799.6 to 813.4 ms |

The runs have the steps of 4 ms only at the second limit, so only this one is measured. At 300 ms: 91.8 % in RX1.
At 400 and 600 ms: 100.0 % in RX2. At 780 ms: 99.7 % in RX2 (90 to 100). `data/prediction-e13.csv` has each delay. The
prediction assumes that the connection of the bridge to the broker (MQTT, TCP) needs the same time as the
`PUSH_DATA` and the `PULL_RESP` in E1. If a packet of TCP waits for an acknowledgement, the limit is lower.

### Random delay (E14)

Each packet has its own delay: normal distribution, mean `d`, standard deviation 40 ms in each direction.
The range contains the result of one campaign of five runs in 95 % of the cases.

| Setting | RX1 | RX2 | LOST |
|---|---|---|---|
| 300 ms, 40 ms | 60.3 % (54 to 67) | 39.7 % (33 to 46) | 0.0 % |
| 343 ms, 40 ms: the satellite link of Stiri et al. (2026) | 11.0 % (7 to 15) | 88.8 % (84 to 93) | 0.2 % (0 to 1) |
| 400 ms, 40 ms | 0.1 % (0 to 0.4) | 56.1 % (50 to 62) | 43.8 % (37 to 50) |
| 343 ms, constant | 0.0 % | 100.0 % | 0.0 % |

### A gateway that does not receive while it transmits (E15)

The same simulation as in section 7, with one more rule: an uplink that is on the air during a transmission
of the gateway is not received. 200 runs of 300 s for each line. The range contains the mean of five runs in
95 % of the cases.

| RX2 | Devices | `d` | Not received | Accepted | Transmitted |
|---|---|---|---|---|---|
| SF12 | 10 | 100 ms | 6.4 % (5 to 8) | 93.2 % (91 to 95) | 92.4 % (90 to 94) |
| SF12 | 10 | 380 ms | 28.5 % (26 to 31) | 67.9 % (65 to 71) | 48.1 % (46 to 50) |
| SF12 | 50 | 100 ms | 36.9 % (35 to 38) | 56.9 % (55 to 58) | 49.9 % (48 to 52) |
| SF12 | 50 | 380 ms | 52.4 % (51 to 54) | 38.0 % (37 to 39) | 17.3 % (17 to 18) |
| SF9 | 10 | 100 ms | 4.7 % (3 to 6) | 95.2 % (94 to 97) | 95.2 % (94 to 97) |
| SF9 | 10 | 380 ms | 8.1 % (6 to 10) | 87.5 % (85 to 90) | 84.3 % (82 to 87) |
| SF9 | 50 | 100 ms | 22.6 % (22 to 24) | 74.8 % (74 to 76) | 74.8 % (74 to 76) |
| SF9 | 50 | 380 ms | 26.2 % (25 to 28) | 59.4 % (58 to 61) | 51.8 % (51 to 53) |

The rates are parts of the uplinks that the devices send, also of those that the gateway does not receive.
The tool sees only the others: the first column comes from the log of the gateway. The difference between the
accepted orders and `txnb` (F20) is equal to the orders that the log of the gateway names as not transmitted,
except at the two ends of the period.

### A repeated frame (E16)

The device sends each confirmed frame two times, with the same counter, 3 s later. The server gives no order
for the second one (F21): 0 of 80. At 500 ms, the first one is `LOST`, and at 100 ms it is RX1. In this
experiment the server checks the frame counter of the devices, as in a real network. In the other
experiments it does not, because each run starts at the counter 0.

### Rules of the comparison

The program `bench/analyse.py` applies these rules. It is published with them.

- E13: the rules 1 to 3 and 6 of section 7. The rules 1 and 2 only for the limit of RX1 or RX2, with 2.5 ms, because
  the delay counts two times.
- E11 and E12: each run is compared with the interval of its setting, as in rule 3. The two settings of E11
  with a random choice are different: the result of the five runs together is compared with the range of a
  campaign.
- E14 and E15: the result of the five runs together is compared with the range.
- E16: each run must have exactly the predicted result.

A setting that was wrong in a pilot and was corrected is named in the journal.

## 15. Prediction of E17, published before its first run

This section is on GitHub since 27 December 2026, before the first run of E17, and it does not change after that.

E17 repeats E1 with another server, The Things Stack 3.37.0, with its default settings, except the RX1 delay: `R` = 1 s, as
in E1. Its RX2 is at 869.525 MHz with SF9. This server measures the round trip of each gateway, and it chooses the window before it
sends its only order (F24). So it is a second method for the same problem.

`p`, `e` and `k` come from the campaign `e0-tts`: 6 runs at 0 and 100 ms, on 27 December 2026 (`data/e0-tts`). `p` is not constant (F26): it
goes from 404 to 506 ms, median 453.4 ms. These are 300 values, without the first 5 uplinks of each run: the server uses the round trip only
after 5 answers of a gateway. `e` is 0.28 ms and `k` is 0.18 ms. `m` is 42.5 ms, as in section 7.

For each `p`, with `A = 2 d + e`:

1. The server takes RX1 if `R - p >= A/2 + 32.5 ms`, else RX2 if `R + 1 s - p >= A/2 + 32.5 ms`, else it sends no order.
2. The gateway accepts the order if `A + p + k + m < R` for RX1, or `< R + 1 s` for RX2. Else the uplink is `LOST`: the server does
   not try again.

The two tests are different: the server uses half of the round trip, and the gateway needs the complete one (F23, F25). Between the
two, the server chooses RX1 and the gateway refuses the order.

The rule comes from the source code. Trial runs with the complete server on another computer agreed with it, before this text.
The numbers of the table come only from the rule and from the values of `e0-tts`: `data/prediction-e17.csv`.

| Delay `d` | RX1 | RX2 | LOST | LOST, although RX2 was possible |
|---|---|---|---|---|
| 0 to 225 ms | 100 % | 0 % | 0 % | 0 % |
| 250 ms | 53 % | 0 % | 47 % | 47 % |
| 275 ms | 2 % | 0 % | 98 % | 98 % |
| **300 to 450 ms** | **0 %** | **0 %** | **100 %** | **100 %** |
| 475 ms | 0 % | 12 % | 88 % | 88 % |
| 500 ms | 0 % | 37 % | 63 % | 63 % |
| 525 ms | 0 % | 62 % | 38 % | 38 % |
| 550 ms | 0 % | 87 % | 13 % | 13 % |
| 575 to 725 ms | 0 % | 100 % | 0 % | 0 % |
| 750 ms | 0 % | 53 % | 47 % | 0 % |
| 775 ms | 0 % | 2 % | 98 % | 0 % |
| 800 to 1000 ms | 0 % | 0 % | 100 % | 0 % |

| Limit: the delay where the rate crosses 50 % | Predicted | Range of a campaign |
|---|---|---|
| End of RX1 | 251.8 ms | 247.1 to 255.7 ms |
| Start of RX2 | 513.9 ms | 504.5 to 521.8 ms |
| End of RX2 | 751.8 ms | 747.1 to 755.7 ms |

What shows that the explanation is wrong: accepted orders between 300 and 450 ms, or an order for RX2 below 400 ms. With the
test of version 3.8 (the complete round trip), the server would take RX2 from 257 ms, and from 300 to 700 ms no uplink would be
lost.

With `R` = 5 s, the value that this server asks for by default, the first zone ends at about 2252 ms. So this result is for
`R` = 1 s, or for a delay above 2 s.

### Rules of the comparison

The five runs of a delay together are compared with the range of a campaign (`data/prediction-e17.csv`): 250 uplinks, 95 % of the
cases. In each simulated campaign, all the values of `p` move together by a random value between -5 and +5 ms, because the bench is
not equally fast on each day. For the limits: interpolation as in section 7, rule 1, and the range of the table above.

## 16. Prediction of E18, published before its first run

This section is on GitHub since 27 December 2026, before the first run of E18, and it does not change after that.

E18 takes gateways and devices of another team: ELoRa 0.3.0, an emulator on the simulator ns-3. It is
not modified. Its example for The Things Stack has one gateway, a simulated radio channel, and realistic
traffic (option `--real`): here 60 devices on a disk of 300 m, and all their uplinks are confirmed.
ELoRa contains the queue of the old `packet_forwarder`, so `m` = 32.5 ms. Between the gateway and the
server, its example has a constant delay of 2 ms (F28). E18 adds the delay `d` in each direction. The
server is the one of E17, with `R` = 1 s (F29).

There are three runs of 5 minutes for each delay, each one with a new gateway and other random numbers.
The model of section 15 gives the window. It has no radio channel and no realistic traffic, so it does
not give the exact rates. The ranges below come from trial runs of the same programs on another
computer.

| Delay `d` | RX1 | RX2 | LOST | NO_ORDER | Reason |
|---|---|---|---|---|---|
| 0 ms | 95 % or more | 5 % or less | 0 % | 2 % or less | RX2 only if two uplinks end at almost the same time: the gateway has one transmitter |
| 250 ms | 30 to 90 % | 10 % or less | 10 to 70 % | 5 % or less | the end of RX1 (E17: 252 ms). A small change of `p` changes this rate |
| 350 ms | 0 % | 20 % or less | 75 % or more | 10 % or less | the zone of E17: the server chooses RX1, and RX2 was possible |
| 600 ms | 0 % | 40 to 85 % | 15 % or less | the rest | RX2, but its answers use SF12, and each one occupies the radio for 1.2 to 2.3 s. The first uplinks are lost, because the server does not know the round trip yet |

**The wait in the gateway.** This is the risk 4 of the proposal. The simulated gateway of our bench
sends each uplink at once. A real gateway does not, and ELoRa does as a real one: it reads its radio
every 10 ms, and after each packet it waits for the `PUSH_ACK`, 100 ms at the most. So the margin of the
tool is too large by this wait. The capture can measure it: it is the time of the capture minus `tmst`,
minus the smallest value of this difference in the run. The two clocks are the same here. With a real
gateway they drift, and the smallest value must come from a short time.

- At 0, 350 and 600 ms, far from the limit, the sign of the margin is equal to the answer of the gateway
  for each order.
- At 250 ms, the gateway refuses some orders with a positive margin.
- The wait has a median near 5 ms. It is 10 ms at the most, or up to 110 ms if another packet left just
  before.
- With the margin minus the wait, one limit between 4 and 8 ms separates the accepted orders from the
  refused ones, with an overlap of 1 ms at the most. It is the 2 ms of the example in each direction.

What shows that the explanation is wrong: an accepted order for RX1 at 350 ms, or a refused order whose
margin minus its wait is above 10 ms.

## 17. Prediction of E19, published before its first run

This section is on GitHub since 27 December 2026, before the first run of E19, and it does not change after that.

E17 shows a loss, and F25 gives its cause: the scheduler counts one half of the round trip. E19 changes
this cause and nothing else. The server is the one of E17, with `np` in the place of `np/2` at two places
of its scheduler (`bench/tts/full-rtt.patch`). The delays, the devices, the gateway and the rules are the
same.

With `A = 2 d + e`, the server then takes RX1 if `R - p >= A + 32.5 ms`, else RX2 if
`R + 1 s - p >= A + 32.5 ms`, else it sends no order. The test of the gateway does not change.

The rule comes from the source code. Trial runs with the complete server on another computer agreed with
it, before this text. The numbers of the table come only from the rule and from the values of
`e0-tts` (section 15): `data/prediction-e19.csv`.

| Delay `d` | RX1 | RX2 | LOST | LOST in E17 |
|---|---|---|---|---|
| 200 ms | 100 % | 0 % | 0 % | 0 % |
| 250 ms | 53 % (45 to 62) | 37 % (28 to 46) | 9 % (6 to 15) | 47 % |
| 300 to 700 ms | 0 % | 100 % | 0 % | 100 % from 300 to 450 ms |

Near 250 ms some uplinks are still lost: the server counts the lead time of the old gateway (32.5 ms), and
the gateway of the bench needs 42.5 ms. The change has a cost: the server uses RX2 from about 257 ms, and
not from about 514 ms, and an answer in RX2 occupies the radio longer. The first uplinks of a gateway are
still lost on a slow link, because the server does not know the round trip yet (F24).

What shows that the explanation of E17 is wrong: a lost uplink between 300 and 700 ms, after the first 5
of a run.

### Rules of the comparison

As for E17: the five runs of a delay together, without the first 5 uplinks of each run, against the range
of a campaign.

## 18. The second machine (E6)

The limits of E1 come from one computer. Its processor and its disk change `p`, the time of the server. So the
numbers of the published prediction are for this computer only. The equation of section 7 is for each computer: with
its own `p`, it must give the limits that it measures.

E6 is a short E1 on a second computer, with the same programs and the same versions of the server: `d` = 0, 200 and
500 ms, steps of 5 ms from 265 to 340 ms and from 380 to 420 ms, 3 runs of 50 uplinks for each delay: 84 runs, about
3 hours. The steps are correct for `p` from 300 to 400 ms.

Rule, fixed before the first run: the limit of each window comes from an interpolation, as in section 7, rule 2. The
equation is confirmed if the difference is 4 ms or less for RX1, and 2 ms or less for RX1 or RX2. The tolerance is
larger than for E1, because there are fewer runs: in 6000 simulated campaigns with the runs of `e0`, 95 % of the
differences were below 3.2 ms and 1.6 ms.

`bench/second_machine.py` writes the table of the two machines: `data/e6/limits.csv`.

## 19. The predictions again for a faster server, published before the first run of E5, E7, E9 to E15 and E20

This section is on GitHub since 27 December 2026, before the first run of these experiments, and it does not change after that.
The predictions of the sections 7 and 14 stay, and their files too.

Since 26 December, the server of the bench is faster: `p` was 341.6 ms in `e0` and 341.5 ms in `e1` (24 and 25 December),
and it is 315.4 ms in `e4` (26 and 27 December). The cause is not known (`docs/JOURNAL.md`). In the first 119 runs of `e4`,
the limit is 15 ms above its prediction, but only 2 ms from the equation of section 2 with the new `p`. So the equation does
not change here, only its values: with the old ones, the other predictions would be wrong for the same reason.

### Measured values

The source is the first 119 runs of `e4`: those that started before 27 December 2026, 06:00 UTC.

| Value | Now | In section 7 |
|---|---|---|
| `p` | median 315.4 ms, 5 %: 312.9 ms, 95 %: 319.5 ms (5950 uplinks) | median 341.6 ms, 319.2 and 358.4 ms |
| `p`, median of one run | 314.2 to 316.1 ms | 327.7 to 355.3 ms |
| `e` | 0.20 ms | 0.80 ms |
| `k` | 0.14 ms | 0.70 ms |
| `p2` | 0.38 ms (473 orders for RX2) | 1.60 ms |
| `m` | 42.5 ms | 42.5 ms |

### Limits

| Experiment | Window | Limit for `d` | Interval | Sections 7 and 14 |
|---|---|---|---|---|
| E20: E1 again | RX1 | 320.9 ms | 318.4 to 323.4 ms | 307.2 ms |
| | RX1 or RX2 | 410.3 ms | 408.8 to 411.8 ms | 403.0 ms |
| E5: `m` = 32.5 ms | RX1 | 325.9 ms | 323.4 to 328.4 ms | 312.2 ms |
| | RX1 or RX2 | 412.8 ms | 411.3 to 414.3 ms | 405.5 ms |
| E7: only RX2 | RX2 | 820.9 ms | 818.4 to 823.4 ms | 807.2 ms |
| E9: `R` = 5 s only in the devices | RX1 | 320.9 ms | 318.4 to 323.4 ms | 307.2 ms |
| | RX1 or RX2 | 410.3 ms | 408.8 to 411.8 ms | 403.0 ms |
| E10: `deduplication_delay` = 50 ms | RX1 | 395.9 ms | 393.4 to 398.4 ms | 382.2 ms |
| | RX1 or RX2 | 447.8 ms | 446.3 to 449.3 ms | 440.5 ms |
| E13: the bridge on the gateway | RX1 or RX2 | 820.7 ms | 818.2 to 823.2 ms | 806.4 ms |

In section 7, the interval is the lowest and the highest limit of one run. Now the runs are so equal that this interval would
be smaller than the distance between two delays. So it is never smaller than the tolerance of rule 2: 2.5 ms, or 1.5 ms, on each side.

`data/p-315/` has the rate of each class for each delay, in the same files as `data/`.

### E1 again (E20)

E20 is new. It has the settings of E1, and only the delays near its two limits: from 312 to 328 ms and from 404 to 416 ms, in
steps of 2 ms, 5 runs of 50 uplinks for each delay. Only the server is faster. There are two reasons:

- It is a direct test of the equation: the same experiment, on the same computer, with another `p`. The equation says that the limit of RX1
  moves by 13.7 ms, and the limit of RX1 or RX2 by 7.3 ms. The measured limits of E1 are 307.6 and 402.8 ms.
- The report compares the limits of all the settings with those of the default one. This is correct only with the same `p`.

### Two gateways (E11)

| `d1` ; `d2` | RX1 | RX2 | LOST |
|---|---|---|---|
| 50 ; 150, 50 ; 240 and 50 ; 260 | 100.0 % | 0.0 % | 0.0 % |
| 250 ; 350 | 99.9 % (98 to 100) | 0.1 % (0 to 2) | 0.0 % |
| 250 ; 380 | 99.0 % (90 to 100) | 1.0 % (0 to 10) | 0.0 % |
| 250 ; 440 | 0.0 % | 100.0 % (98 to 100) | 0.0 % (0 to 2) |
| **250 ; 460** | **100.0 %** | 0.0 % | 0.0 % |
| 290 ; 330 | 99.7 % (96 to 100) | 0.3 % (0 to 4) | 0.0 % |
| 290 ; 400 | 0.0 % | 100.0 % | 0.0 % |
| 290 ; 430 | 0.0 % | 99.9 % (98 to 100) | 0.1 % (0 to 2) |
| 290 ; 440 | 0.0 % | 99.8 % (96 to 100) | 0.2 % (0 to 4) |
| **290 ; 455 and 290 ; 480** | 0.0 % | 0.0 % | **100.0 %** |
| **290 ; 500** | **99.9 %** (98 to 100) | 0.1 % (0 to 2) | 0.0 % |
| 290 alone | 99.9 % (98 to 100) | 0.1 % (0 to 2) | 0.0 % |
| 290 ; 470, equal signal: one of the two at random | 50.0 % (44 to 56) | 0.0 % (0 to 0.4) | 50.0 % (44 to 56) |
| 290 ; 470, equal signal, priority 100 for the fast one and 1 for the slow one | 98.9 % (98 to 100) | 0.1 % (0 to 0.8) | 1.0 % (0 to 2) |

The three results in bold are the same as in section 14: the second gateway removes all the answers, and a slower link repairs
the network. The settings do not change.

### Two directions (E12)

The sum of the two directions must be near the limit of RX1, so it is now 642 ms: to the server and back 100 ; 542, 321 ; 321 and
542 ; 100. Each one gives 44.2 % in RX1 (28 to 76) and 55.8 % in RX2 (24 to 72). The option `-d` gives the same round trip
for the three settings, 642.2 ms.

### The bridge on the gateway (E13)

At 300 ms: 99.9 % in RX1 (98 to 100). At 400 and 600 ms: 100.0 % in RX2. At 780 ms: 100.0 % in RX2 (98 to 100).

### Random delay (E14)

| Setting | RX1 | RX2 | LOST |
|---|---|---|---|
| 300 ms, 40 ms | 76.7 % (72 to 82) | 23.3 % (18 to 28) | 0.0 % |
| 343 ms, 40 ms | 21.6 % (16 to 27) | 78.4 % (73 to 84) | 0.0 % (0 to 0.4) |
| 400 ms, 40 ms | 0.3 % (0 to 1.2) | 69.2 % (64 to 75) | 30.5 % (25 to 36) |
| 343 ms, constant | 0.0 % | 100.0 % | 0.0 % |

### A gateway that does not receive while it transmits (E15)

| RX2 | Devices | `d` | Not received | Accepted | Transmitted |
|---|---|---|---|---|---|
| SF12 | 10 | 100 ms | 6.4 % (5 to 8) | 93.2 % (91 to 95) | 92.4 % (90 to 94) |
| SF12 | 10 | 380 ms | 28.5 % (26 to 31) | 67.0 % (64 to 70) | 48.1 % (46 to 50) |
| SF12 | 50 | 100 ms | 37.1 % (36 to 39) | 56.6 % (55 to 58) | 49.8 % (48 to 52) |
| SF12 | 50 | 380 ms | 52.5 % (51 to 54) | 36.1 % (35 to 37) | 17.3 % (17 to 18) |
| SF9 | 10 | 100 ms | 4.7 % (3 to 6) | 95.2 % (94 to 97) | 95.2 % (94 to 97) |
| SF9 | 10 | 380 ms | 8.1 % (6 to 10) | 86.4 % (84 to 89) | 84.3 % (82 to 87) |
| SF9 | 50 | 100 ms | 22.6 % (22 to 24) | 74.9 % (74 to 76) | 74.9 % (74 to 76) |
| SF9 | 50 | 380 ms | 26.2 % (25 to 28) | 56.8 % (56 to 58) | 51.8 % (51 to 53) |

### Rules of the comparison

- A campaign is compared with the set whose `p` is nearer to its own median `p`, without the change of E9 and E10: 341.6 ms or
  315.4 ms. `bench/analyse.py` chooses it, and the report gives the two sets.
- The other rules are those of the sections 7 and 14. For rule 6, the range is the one of the 119 runs.
- The delays near the limits moved in the lists of E5, E7, E9, E10 and E13 (`bench/campaigns/`). They contain the limits of
  the two sets. A delay that the chosen set does not have gets no prediction for its rate, but it counts for the limit.
- E20 is only in this set.
- E2, E3, E8 and E16 keep their predictions: their delays are not near a limit, for both values of `p`. E1 and E4 started
  before this section. E17 to E19 have another server.

## 20. The predictions for the second computer, published before the first run of E5, E7, E9 to E15 and E21

This section is on GitHub before the first run of these experiments (the history of this file has the day), and it does not change after
that. The predictions of the sections 7, 14 and 19 stay, and their files too.

The other experiments with ChirpStack move to the second computer, the server of the university of section 18. The reasons:

- It can measure day and night. The first computer is a laptop: it travels, and its server has two speeds (`docs/JOURNAL.md`, 27 December).
- Its times are more equal: 90 % of the values of `p` in E6 are between 309.3 and 312.2 ms.
- The report compares the limits of all the settings with those of the default one. So all these experiments must be on the same computer.

| Computer | Experiments |
|---|---|
| the laptop | E0, E1, E2, E4, E20, and the other servers: E17, E18, E19 |
| the second computer | E6, E21, E3, E5, E7 to E16 |

All the runs of one experiment are on one computer. E3 had started on the laptop, with 5 of its 30 runs: they are not used, and all its
runs are measured again on the second computer.

### Measured values

The source is E6: 84 runs, 4200 uplinks (`data/e6/runs/`).

| Value | Second computer | In section 19 | In section 7 |
|---|---|---|---|
| `p` | median 310.8 ms, 5 %: 309.3 ms, 95 %: 312.2 ms | 315.4 ms, 312.9 and 319.5 ms | 341.6 ms, 319.2 and 358.4 ms |
| `p`, median of one run | 310.4 to 311.3 ms | 314.2 to 316.1 ms | 327.7 to 355.3 ms |
| `e` | 0.13 ms | 0.20 ms | 0.80 ms |
| `k` | 0.20 ms | 0.14 ms | 0.70 ms |
| `p2` | 0.41 ms (2100 orders for RX2) | 0.38 ms | 1.60 ms |
| `m` | 42.5 ms | 42.5 ms | 42.5 ms |

### Limits

| Experiment | Window | Limit for `d` | Interval | Section 19 |
|---|---|---|---|---|
| E21: E1 again on this computer | RX1 | 323.2 ms | 320.7 to 325.7 ms | |
| | RX1 or RX2 | 411.5 ms | 410.0 to 413.0 ms | |
| E5: `m` = 32.5 ms | RX1 | 328.2 ms | 325.7 to 330.7 ms | 325.9 ms |
| | RX1 or RX2 | 414.0 ms | 412.5 to 415.5 ms | 412.8 ms |
| E7: only RX2 | RX2 | 823.2 ms | 820.7 to 825.7 ms | 820.9 ms |
| E9: `R` = 5 s only in the devices | RX1 | 323.2 ms | 320.7 to 325.7 ms | 320.9 ms |
| | RX1 or RX2 | 411.5 ms | 410.0 to 413.0 ms | 410.3 ms |
| E10: `deduplication_delay` = 50 ms | RX1 | 398.2 ms | 395.7 to 400.7 ms | 395.9 ms |
| | RX1 or RX2 | 449.0 ms | 447.5 to 450.5 ms | 447.8 ms |
| E13: the bridge on the gateway | RX1 or RX2 | 823.0 ms | 820.5 to 825.5 ms | 820.7 ms |

As in section 19, the interval is the tolerance of rule 2: 2.5 ms, or 1.5 ms, on each side. `data/p-311/` has the rate of each class for
each delay. The change from 100 to 0 % needs less than 3 ms of delay here, so nearly all the rates are 100 or 0 %.

### E1 again (E21)

E21 is new. It has the same list as E20: the settings of E1, from 312 to 328 ms and from 404 to 416 ms in steps of 2 ms, 5 runs of 50
uplinks for each delay. It is the reference for the experiments of this section. E6 has the same settings, but steps of 5 ms.

### Two gateways (E11)

The results of the 14 settings of section 19 with the slow gateway, and of the fast gateway alone, are the same: 100.0 % in the class
that has the highest rate there. The three important ones stay: 290 ; 455 and 290 ; 480 lose all the answers, and 290 ; 500 repairs the
network. With an equal signal, 290 ; 470: 50.0 % in RX1 (44 to 56) and 50.0 % LOST (44 to 56). With the priority 100 for the
fast one: 99.0 % in RX1 (98 to 100) and 1.0 % LOST (0 to 2).

### Two directions (E12)

The sum of the two directions is now 646 ms, near the limit of RX1 of this computer: 100 ; 546, 323 ; 323 and 546 ; 100. Each one gives
66.3 % in RX1 (46 to 86) and 33.7 % in RX2 (14 to 54). The option `-d` gives the same round trip for the three settings, 646 ms and the
time of the network itself. With the 642 ms of section 19, all the three would have about 100 % here, and the experiment would show nothing.

### The bridge on the gateway (E13)

From 0 to 300 ms: 100.0 % in RX1. From 400 to 814 ms: 100.0 % in RX2. At 823 ms: 48.7 % in RX2 (28 to 70), the others LOST.

### Random delay (E14)

| Setting | RX1 | RX2 | LOST |
|---|---|---|---|
| 300 ms, 40 ms | 79.4 % (74 to 84) | 20.6 % (16 to 26) | 0.0 % |
| 343 ms, 40 ms | 24.2 % (19 to 30) | 75.8 % (70 to 81) | 0.0 % (0 to 0.4) |
| 400 ms, 40 ms | 0.3 % (0 to 1.2) | 71.3 % (66 to 77) | 28.3 % (23 to 34) |
| 343 ms, constant | 0.0 % | 100.0 % | 0.0 % |

### A gateway that does not receive while it transmits (E15)

| RX2 | Devices | `d` | Not received | Accepted | Transmitted |
|---|---|---|---|---|---|
| SF12 | 10 | 100 ms | 6.4 % (5 to 8) | 93.2 % (91 to 95) | 92.4 % (90 to 94) |
| SF12 | 10 | 380 ms | 28.5 % (26 to 31) | 66.9 % (64 to 70) | 48.1 % (46 to 50) |
| SF12 | 50 | 100 ms | 37.2 % (36 to 39) | 56.5 % (55 to 58) | 49.8 % (48 to 52) |
| SF12 | 50 | 380 ms | 52.5 % (51 to 54) | 35.8 % (35 to 37) | 17.3 % (17 to 18) |
| SF9 | 10 | 100 ms | 4.7 % (3 to 6) | 95.2 % (94 to 97) | 95.2 % (94 to 97) |
| SF9 | 10 | 380 ms | 8.1 % (6 to 10) | 86.2 % (84 to 88) | 84.3 % (82 to 87) |
| SF9 | 50 | 100 ms | 22.6 % (22 to 24) | 74.9 % (74 to 76) | 74.9 % (74 to 76) |
| SF9 | 50 | 380 ms | 26.2 % (25 to 28) | 56.3 % (55 to 57) | 51.8 % (51 to 53) |

### Rules of the comparison

- There are three sets now. A campaign is compared with the set whose `p` is nearer to its own median `p`, without the change of E9 and
  E10: 341.6, 315.4 or 310.8 ms. E20 is only in the second set, and E21 only in the third one.
- The other rules are those of the sections 7, 14 and 19. For rule 6, the range is the one of the 84 runs of E6.
- The lists of E5, E7, E9, E10 and E13 do not change: they contain the limits of this section. Only the list of E12 changes.
- E3, E8 and E16 keep the predictions of the sections 7 and 14: their delays are not near a limit, for all the three values of `p`. So
  they can start on the second computer before this section is published.

## 21. Prediction of E22, published before its first run

Written on 29 December 2026, and published on GitHub before the first run of E22. This section does not change after that.

With the bridge on the gateway, the limit for the delay is 823 ms and not 411 ms (E13). But the link of E13 loses no packet, and in E2, which
has losses, the bridge is near the server. E22 measures the two together:

| Quantity | Value |
|---|---|
| Place of the bridge | on the gateway, as in E13 |
| Delay `d` | 100 and 380 ms, as in E2, and 600 ms, which is possible only with the bridge at this place |
| Loss `q` | 1, 5 and 10 % in each direction |
| The other settings | those of E2: 5 runs of 50 uplinks for each setting, one uplink each 2.2 s, on the laptop |

### What is different

With the bridge near the server, the link carries UDP. Nobody sends a lost datagram again. With the bridge on the gateway, the link
carries its connection to the broker: MQTT over TCP. The sender of a lost segment gets no acknowledgement, and it sends the segment again after
its retransmission time. Linux calculates this time from the round trips, and it is at least the round trip and 200 ms. So a repair
costs `2 d + 200 ms` or more:

- One repair is in time for RX1 if `4 d + p + 200 ms + m < R`. With the `p` of E20 (314 ms), this is a delay below about 110 ms.
- It is in time for RX2 if `4 d + p + 200 ms + m < R + 1 s`: a delay below about 360 ms.
- Above this delay, each lost segment is a lost answer. An answer needs two segments, the uplink and the order, so the loss is `1 - (1 - q)^2` or more.
  It is more, because TCP gives the data in their order: the segments that follow wait for the repair of the one that is lost.

### The numbers

These rules explain the result, but they do not give its numbers: the retransmission time changes with each round trip, and the reports of the
bridge use the same connection. So the table does not come from an equation. `bench/tcp_link.py` measures it with the TCP of Linux on another
computer, without the bench: it imitates the link between two network namespaces, and each connection has the messages of one run. Each
line has 200 runs of 50 uplinks, with the times `p`, `k` and `p2` of E20. In parentheses, the range that contains the result of five runs in 95 %
of the cases (`data/prediction-e22.csv`). The last column is the prediction with the bridge near the server (section 7).

| Delay `d` | Loss `q` | RX1 | RX2 | LOST | Lost with the bridge near the server |
|---|---|---|---|---|---|
| 100 ms | 1 % | 99.7 % (99.2 to 100) | 0.2 % (0 to 0.8) | 0.0 % | 2.0 % |
| 100 ms | 5 % | 95.3 % (92 to 98) | 4.6 % (2 to 8) | 0.1 % (0 to 0.4) | 9.8 % |
| 100 ms | 10 % | 86.8 % (82 to 91) | 12.1 % (8 to 17) | 1.1 % (0 to 4) | 19.0 % |
| 380 ms | 1 % | 0.0 % | 98.0 % (96 to 99.6) | 2.0 % (0.4 to 4) | 3.9 % |
| 380 ms | 5 % | 0.0 % | 89.5 % (85 to 93) | 10.5 % (7 to 15) | 18.5 % |
| 380 ms | 10 % | 0.0 % | 76.5 % (70 to 82) | 23.5 % (18 to 30) | 34.4 % |
| 600 ms | 1 % | 0.0 % | 95.9 % (93 to 99) | 4.1 % (1 to 7) | 100.0 % |
| 600 ms | 5 % | 0.0 % | 77.8 % (70 to 85) | 22.2 % (15 to 30) | 100.0 % |
| 600 ms | 10 % | 0.0 % | 57.6 % (48 to 67) | 42.4 % (33 to 52) | 100.0 % |

So with losses the bridge on the gateway is better at each of these settings, but it does not repair everything. At 100 ms, TCP has the
time for one or two repairs. At 600 ms, it has no time for one, and a link that loses 10 % of its packets loses 42.4 % of the answers.

What shows that the explanation is wrong: at 100 ms, a loss as with the bridge near the server.

### Rules of the comparison

As for E14: the five runs of a setting together, against the range. `LOST` also contains an uplink without an order, because an order that comes after the
end of the run is not in the capture. `campaign.py` refuses to start E22 while this section has no date.
