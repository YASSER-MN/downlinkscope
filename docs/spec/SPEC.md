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
| F9 | The gateway sends `TX_ACK` without error when the order enters the queue. It takes the order from the queue 30 to 40 ms before the start. If the radio still transmits another frame at that moment, the gateway drops the order and informs only its local log | `lora_pkt_fwd.c`, `thread_jit`, `TX_EMITTING`; `jitqueue.c`, `TX_JIT_DELAY` |
| F10 | `COLLISION_PACKET` also means that the queue of the gateway is full | `lora_pkt_fwd.c`, `send_tx_ack`, `JIT_ERROR_FULL` |
| F11 | The gateway does not answer an order with a format error, for example a wrong data rate. It informs only its local log | `lora_pkt_fwd.c`, `thread_down`, "TX aborted" |

F6 and F7 decide the second ground truth (requirement V2). F8 is the reason
for `mac_commands_disabled` in the bench configuration. F9 means that the
server can count an ACK as sent although the gateway never transmitted it.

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
| T6 | Give one class to each confirmed uplink: `RX1`, `RX2`, `LOST`, `NO_ORDER` | 4.4 | golden capture |
| T7 | Export CSV (`-o FILE`, section 10): one line for each uplink, with the raw `TX_ACK` text in its own column | 4.2, module 6 | golden CSV, equal byte for byte |
| T8 | Live capture on an interface (`-i IF`) with the filter `udp port 1700`. It gives the same CSV as the capture file of the same traffic. A stop signal loses no packet (D6) | 4.1, module 1 | live test; bench: comparison of the two CSV files |
| T9 | Mark an accepted order as `radio_busy` if the radio still transmits another order when the gateway needs it (F9, section 9) | | unit, golden capture |
| T10 | Decode the fields of the LoRaWAN frame that are not encrypted: message type, `DevAddr`, ACK bit, `FCnt`. Nothing is decrypted | 4.2, module 3; 4.5 | unit: known frame; comparison with another decoder |
| T11 | Display each decoded packet, one line for each packet (`-v`, section 8) | 6.1, part 3 | golden text |
| T12 | Display the indicators of a run (`-s`, section 11): rates of the four classes, number of orders for each `TX_ACK` code of the protocol, distribution of the margin | table 6, table 3 | golden text |
| T13 | Stay passive: the program contains no function that sends a packet | 4.1 | check in `make lint` |
| T14 | Write the packets of a live capture to a file (`-w FILE`, only with `-i`). This file gives the same result with `-r` (D7) | | live test |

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

Each point has five repetitions. The report gives the mean, the dispersion,
and the Wilson interval at 95 %.

| ID | Requirement | Proposal | Evidence |
|---|---|---|---|
| V1 | The classes of the tool are equal to the log of the simulated gateway: 4 delays, 200 uplinks or more, 100 % | 4.8, phase 1 | comparison table |
| V2 | The classes of the tool are equal to the gateway events of the bridge (F7), same runs | | comparison table |
| V3 | `p` is measured at `d = 0`, and the two limits are written in the journal before the campaign | table 2, 3.4 | journal entry with an earlier date |
| E1 | Delay `d`: 0 to 1000 ms, steps of 50 ms, and steps of 10 ms from 280 to 440 ms. `R` = 1 s | table 5 | figure, data |
| E2 | Loss `q`: 0, 1, 5 and 10 %, at `d` = 100 and 380 ms | table 5 | figure, data |
| E3 | Devices `N`: 1, 10 and 50, at `d` = 100 and 380 ms. Collisions of orders, and orders accepted but not transmitted | table 5 | figure, data |
| E4 | RX1 delay `R` = 5 s: `d` from 0 to 1000 ms, steps of 50 ms, and steps of 25 ms from 2250 to 2400 ms | table 5, 3.4 | figure, data |
| E5 | Maximum delay: the value of `d` where the rate of RX1 goes below 50 %, with its uncertainty, compared with `(R - p - m) / 2` | table 6 | table |
| E6 | `make reproduce` builds each figure again from the raw data in a new clone, on a second machine | 8, method | log of the second machine |

## 5. Out of scope

Radio channel and collisions on air, duty-cycle enforcement, OTAA, Class B
and C, several gateways, a real gateway (phase 2 of the proposal: no gateway
is available), comparison with another network server.

Optional, only after all the requirements above: detection of a repeated
frame and of a burst of join requests (part 9 of the proposal), and a second
simulated gateway in C.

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
| D9 | An answer closes the older orders without an answer | the gateway answers in the order of arrival. In a simulation that knows the truth, 80 of 10 000 uplinks got a wrong class without this rule, and 0 of 75 000 with it |
| D10 | An uplink whose window is not over at the end of the capture does not count in the rates | its class can still change. A rate with such uplinks depends on the moment of the stop |

## 7. Predictions, written before the measurements

These values come from the model of section 2 and from the facts of section
3, with `p` = 314 ms (feasibility test of 22 December 2026, not a bench
measurement) and `m` = 42.5 ms. The value of `p` that the bench measures at
`d = 0` replaces 314 ms before the campaign (V3). The other values follow.

| Experiment | Prediction | Formula |
|---|---|---|
| E1 | RX1 stops at `d` = 322 ms, RX2 stops at `d` = 411 ms | `(R - p - m) / 2`, `(R + 1 s - p - m) / 4` |
| E2, `d` = 100 ms | rate of RX1 for `q` = 1, 5, 10 %: 98.0, 90.3, 81.0 % | `(1 - q)^2`: the uplink and the order cross the link |
| E2, `d` = 380 ms | rate of RX2 for `q` = 1, 5, 10 %: 96.1, 81.5, 65.6 % | `(1 - q)^4`: uplink, first order, refusal and second order cross the link |
| E3, `d` = 380 ms | transmitted ACKs for 1, 10 and 50 devices with one uplink each 20 s: 95, 67 and 29 % | `1 / (1 + N T / 20 s)`, one radio, `T` = 0.991 s (SF12, 12 bytes), uplinks at random times |
| E3, `d` = 100 ms | 100, 98 and 91 %, before the collision test of the queue | the same, `T` = 0.041 s (SF7) |
| E4 | no refused order for `d` below 1 s; RX1 stops at `d` = 2322 ms | `(R - p - m) / 2` with `R` = 5 s |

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
| `text` | only if one of the two is `UNKNOWN`: the text of the gateway, 31 bytes at most, between quotation marks. The bytes `"`, `\`, and each byte outside 0x20 to 0x7e become `\x0a`: a message must not control the terminal |

The LoRaWAN types are `JOIN_REQUEST`, `JOIN_ACCEPT`, `UNCONFIRMED_UP`,
`UNCONFIRMED_DOWN`, `CONFIRMED_UP`, `CONFIRMED_DOWN`, `REJOIN_REQUEST` and
`PROPRIETARY`. An FSK packet can also carry LoRaWAN (EU868 data rate 7).

### Malformed datagrams

    TIME MALFORMED error=FRAGMENT bytes=199
    TIME MALFORMED SOURCE > DESTINATION error=BAD_JSON bytes=156

The first form is for the network headers, with the captured bytes of the
frame. The second form is for the message, with the bytes of the datagram.

| Error of the network headers | Meaning |
|---|---|
| `TRUNCATED` | the capture kept fewer bytes than the headers announce |
| `NOT_UDP` | not IPv4 or IPv6 with UDP directly after it |
| `FRAGMENT` | a part of an IP datagram. The program does not join the parts |
| `BAD_HEADER` | lengths that do not agree |

The errors of a message are the names in `include/dls/semtech.h`.

### Last line and exit code

The last line goes to the standard error output, after the other lines:

    downlinkscope: 44 datagrams, 0 malformed; 20 packets, 0 malformed

A number that is not 0 is explained, in the order of the tables and of the
header files: `19 malformed (FRAGMENT 1, SHORT 2)`. The errors of a packet are
`BAD_BASE64`, `BAD_SIZE`, `LORAWAN_SHORT` and `LORAWAN_BAD_OPTIONS`. The packets
of a malformed datagram do not count. With `-i`, `; 0 dropped by the kernel`
follows.

| Exit code | Meaning |
|---|---|
| 0 | end of the file, or a stop signal |
| 1 | the source or the output failed. The packets before the failure are in the output |
| 2 | wrong options |

## 9. Linking and classes

### Uplinks

An uplink is an `rxpk` with a LoRaWAN data frame that goes up
(`UNCONFIRMED_UP`, `CONFIRMED_UP`) and a CRC that is not bad. Each uplink gives
one line of the CSV file, in the order of the capture. The other `rxpk` are
only counted.

### Orders

Each `txpk` is an order, also one with a payload that is not correct. It belongs
to an uplink if the four conditions are true:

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

### Answers

The gateway answers the orders one after the other, and the RX2 order has the
token of the RX1 order (F3). So a `TX_ACK` answers the oldest order without an
answer that has the same token, has the same two addresses (IP address and port)
in the other direction, and was captured 10 s before at the most. The orders
between the same two addresses that are older than this one and have no answer
are then closed: they never get one.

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

An uplink of the class `LOST` or `NO_ORDER` is open at the end of the capture if
the last datagram, correct or not, was captured less than `R + 1 s` after it,
and if its order for RX2 (the one that counts) was not refused. Its class can
still change, so the indicators do not count it.

### Busy radio (T9)

The gateway takes an accepted order from its queue 30 to 40 ms before the
start, and drops it if the radio still transmits (F9). The program replays this
for each gateway (the `gateway` of the uplink), because each one has its own
radio. It takes the accepted orders that count, sorted by their start
`cap(PUSH_DATA) + lead`; with the same start, the order that was captured first
comes first. If `start - 35 ms` is before the end of the last transmitted order,
the radio is busy, and the order is not transmitted. Else it is transmitted,
and its end is `start + time on air`.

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
| `class` | section 9 |
| `complete` | 0 if the uplink is open, else 1 |
| `rx1_arrival_ms`, `rx1_margin_ms`, `rx1_answer` | the order for RX1. Three empty columns if there is none |
| `rx2_arrival_ms`, `rx2_margin_ms`, `rx2_answer` | the same for RX2 |
| `radio_busy` | 1 if the order that gives the class RX1 or RX2 met a busy radio, else 0 |
| `m_ms`, `rx1_delay_s` | the parameters `m` and `R` of this run of the program |

The values in milliseconds have 3 decimals.

`answer` is `NONE` for an accepted order, `warn:` and the text for an accepted
order with a warning, `NO_TX_ACK` if there is no answer, and else the text of the
gateway. In a text, each byte that is not a letter, a digit, a space, `_` or
`.` becomes `\x2c`: the text cannot end a column, and it cannot start a formula
in a spreadsheet program.

## 11. Indicators (`-s`)

The program writes this text to the standard output, directly after the lines of
`-v`, if any.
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
