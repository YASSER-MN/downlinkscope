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
far in the future.

## 3. Facts from the source code

Versions: ChirpStack 4.20.1, Gateway Bridge 4.1.2, `sx1302_hal` 2.1.0.

| # | Fact | Source |
|---|---|---|
| F1 | The server waits 200 ms, then 100 ms, before it builds the answer | `uplink/mod.rs`, `uplink/data.rs` |
| F2 | One answer contains two items, RX1 then RX2 | `downlink/data.rs`, `set_tx_info` |
| F3 | The bridge sends the RX2 item only after a `TX_ACK` with an error, with the same token | `semtechudp/backend.go`, `handleTXACK` |
| F4 | The bridge needs a `PULL_DATA` at least each minute | `cmd/root.go`, `connection_timeout_duration` |
| F5 | The gateway refuses an order when the lead time is 42 500 us or less | `jitqueue.c`, `jit_enqueue` |
| F6 | ChirpStack sends no application event for an answer that contains only an ACK | `downlink/tx_ack.rs`, `is_application_payload` |
| F7 | The bridge publishes the result of each item on `eu868/gateway/<EUI>/event/ack` | `forwarder.go`; message `gw.DownlinkTxAck` |
| F8 | With the default configuration, each answer to a device that does not answer network commands contains three `NewChannelReq` in the payload, FPort 0 | observed: 31 bytes and not 12; `downlink/data.rs`, `set_phy_payloads` |
| F9 | The gateway sends `TX_ACK` without error when the order enters the queue. If the radio still transmits another frame at the time of the order, the gateway drops it and informs only its local log | `lora_pkt_fwd.c`, `thread_jit`, `TX_EMITTING` |

F6 and F7 decide the second ground truth (requirement V2). F8 is the reason
for `mac_commands_disabled` in the bench configuration. F9 means that the
server can count an ACK as sent although the gateway never transmitted it.

## 4. Requirements

### Simulator `dls-sim`

| ID | Requirement | Test |
|---|---|---|
| S1 | Build `PUSH_DATA`, `PULL_DATA` and `TX_ACK`, read `PULL_RESP`, protocol version 2 | unit, vectors from `PROTOCOL.TXT` |
| S2 | Refuse a malformed datagram without a crash: short header, bad JSON, missing field, wrong size | unit with sanitizers |
| S3 | Build a confirmed uplink of an ABP device, with a correct MIC | unit, RFC 4493 vectors and one known LoRaWAN frame |
| S4 | Check the MIC, the address and the ACK bit of a downlink | unit |
| S5 | Decide the acceptance of an order with the original Semtech `jitqueue.c`, not with a copy of its logic | unit: 42 500 us refused, 42 501 us accepted, same result across the counter wrap |
| S6 | Send `PULL_DATA` each 10 s, and always one `TX_ACK` for each `PULL_RESP` | bench |
| S7 | Write one log line for each uplink: counter, `tmst`, orders received, lead time, result | bench |
| S8 | Drop an accepted order if the radio still transmits (F9), and write it in the log | unit with a simulated clock |

### Tool `downlinkscope`

| ID | Requirement | Test |
|---|---|---|
| T1 | Read a capture file (`-r FILE`). Root rights are not necessary | golden capture |
| T2 | Decode the six message types; count and report each malformed datagram | unit, golden capture |
| T3 | Link an order to its uplink with `txpk.tmst - rxpk.tmst` equal to `R` or `R + 1 s`, and the device address | unit |
| T4 | Link a `TX_ACK` to its order with the token and the order of arrival (F3) | unit: two orders with one token |
| T5 | Compute the margin: `cap(PUSH_DATA) + (txpk.tmst - rxpk.tmst) - m - cap(PULL_RESP)` | unit |
| T6 | Give one class to each confirmed uplink: `RX1`, `RX2`, `LOST`, `NO_ORDER` | golden capture |
| T7 | Export CSV: one line for each uplink, with the raw `TX_ACK` text in its own column | golden CSV, equal byte for byte |
| T8 | Live capture on an interface (`-i IF`) | bench demonstration |
| T9 | Mark an accepted order as `radio_busy` if its time is inside the time on air of the previous accepted order | unit, golden capture |

### Validation and experiments

| ID | Requirement | Evidence |
|---|---|---|
| V1 | The classes of the tool are equal to the log of the simulated gateway: 4 delays, 200 uplinks or more, 100 % | comparison table |
| V2 | The classes of the tool are equal to the gateway events of the bridge (F7), same runs | comparison table |
| V3 | `p` is measured at `d = 0`, and the two limits are written in the journal before the campaign | journal entry with an earlier date |
| V4 | `dls-sim` and `bench/refsim.py`, two independent programs, give the same classes on the same runs | comparison table |
| E1 | Delay sweep: 5 repetitions for each point, 10 ms steps near the limits, 1.2 s or more between two uplinks (F9), Wilson intervals at 95 % | figure and raw data |
| E2 | Loss sweep: 3 values or more at two delays | figure and raw data |
| E3 | Extension: share of ACKs that are confirmed by `TX_ACK` but not transmitted (T9), as a function of the load, for a delay below and above the RX1 limit | figure and raw data |
| E4 | `make reproduce` builds each figure again from the raw data in a new clone | run on the bench host |

## 5. Out of scope

Radio channel and collisions on air, duty-cycle enforcement, OTAA, Class B
and C, several gateways, a real gateway, comparison with another network
server.

## 6. Decisions

| # | Decision | Reason |
|---|---|---|
| D1 | The tool analyses a capture file first; live capture comes last | tests are repeatable, no root rights, one capture can be analysed again |
| D2 | The simulated gateway uses the original Semtech acceptance code | no doubt about a wrong copy |
| D3 | The capture point is `gw0`, on the gateway side | no impairment there, so capture time is gateway time |
| D4 | `m` is a parameter, written with each result | two gateway generations have two values |
| D5 | The class comes from the accepted order, and the error text is only reported | `TOO_EARLY` and `TOO_LATE` can both mean a late order |
