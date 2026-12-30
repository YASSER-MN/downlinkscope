# Reference files

A program can only be trusted if its result is compared with a result that
it did not make. This folder has 15 captures, and the five texts that the program
must write for each of them (`docs/spec/SPEC.md`, sections 8 and 10 to 13).

| File | Origin |
|---|---|
| `smoke-d0.pcap`, `smoke-d380.pcap` | real traffic of the bench: `bench/run.sh smoke`, 24 December 2026, 13:01 UTC, commit `5778d8e`, ChirpStack 4.20.1, Gateway Bridge 4.1.2. 10 confirmed uplinks with a delay of 0 ms, then 10 with 380 ms in each direction |
| `busy.pcap` | real traffic of the bench: the first 194 packets of the run `d380-l0-R1-n10-t300-01` of E3, 27 December 2026. 30 confirmed uplinks of 10 devices with a delay of 380 ms: 10 accepted orders meet a busy radio, and one uplink is lost (`COLLISION_PACKET`) |
| `smoke-*.refsim.csv`, `busy.refsim.csv` | log of the simulated gateway in the same runs: the result of each uplink |
| `smoke-*.json` | parameters of the same runs |
| `malformed.pcap` | artificial: at least one frame for each error name, rare forms that are valid, the limits of the JSON text (section 8), and two frames that the filter refuses |
| `link-*.pcap` | artificial: one exchange with other network headers (raw IP, the two Linux "cooked" headers, IPv6) |
| `orders.pcap` | artificial: 49 cases of the linking (section 9). The device address ends with the number of the case, and `make_samples.py` describes each one |
| `orders-r5.pcap`, `orders-r5.options` | artificial: the same with RX1 after 5 s and a lead time of 32.5 ms. The second file has the options for the program |
| `rare.pcap` | artificial: 9 cases that a first version of the program treated wrongly: an answer with an error and a warning, a refusal with the word `NO_TX_ACK`, and a clock that goes back by 60 s (sections 9 and 10) |
| `gateways.pcap` | artificial: 41 cases with three gateways that receive the same frames (section 13): the copies of a frame, the round trips, the answer through another gateway. Both sides of each limit |
| `status.pcap` | artificial: nine gateways that report the number of packets that they transmitted (section 11) |
| `alarms.pcap` | artificial: 13 cases of repeated frames and of join requests (section 12), each one with its own device or gateway |
| `alarms-time.pcap` | artificial: 10 cases of the transmit time of a gateway, more than one hour of traffic (section 12). Both sides of each limit and of each edge of a band |
| `*.verbose.txt` | the expected output of `-v`, written by `reader.py` |
| `*.expected.csv`, `*.summary.txt`, `*.delays.txt` | the expected file of `-o` and the expected outputs of `-s` and `-d`, written by `linker.py` |
| `*.alarms.txt` | the expected output of `-a`, then the lines that `-a` adds to the output of `-s`, written by `alarms.py` |

| Program | Use |
|---|---|
| `reader.py` | second reader of the captures. It follows the same specification and shares no code with the C program |
| `linker.py` | second implementation of the linking, the CSV file, the indicators and the delays. It reads the text of `reader.py` |
| `alarms.py` | second implementation of the alarms. It uses the decoders of `reader.py` and the orders of `linker.py` |
| `make_samples.py` | builds the artificial captures, always the same bytes |
| `compare.py` | makes a random capture with valid and damaged datagrams, and compares the C program with `reader.py` |
| `traffic.py`, `compare_links.py` | simulation of devices, one to three gateways and a server behind a network that delays, loses and doubles packets. The simulation knows what really happened to each uplink, which uplinks are copies of one transmission, and which orders the antenna never sent. The C program must find it from the capture alone |
| `compare_alarms.py` | random traffic for the alarms: devices that repeat frames, many join requests, full lists, and three gateways during two hours. The generator knows which older frames come again |
| `check.sh` | compares the C program with the reference files, then calls the three programs `compare*.py` |
| `live.sh`, `replay.py`, `raw_replay.py` | test of the live capture in a private network namespace. `replay.py` sends the datagrams with an ordinary UDP socket. `raw_replay.py` sends complete frames, byte for byte, with a RAW socket (`AF_PACKET`): also a fragment, a wrong length or an unknown version, which an ordinary socket cannot send |

Checks of these files, with programs that other people wrote:

- The times, the addresses, the ports and the LoRaWAN fields of the texts were
  compared with tshark 4.2.2: 1115 messages, 652 LoRaWAN frames, 0 differences.
- The classes, the answers and the busy radio of the three real captures are equal to
  the log of the simulated gateway (`smoke-*.refsim.csv`, `busy.refsim.csv`).
- The time on air is equal to the original function of Semtech
  (`loragw_aux.c`) for 49 152 combinations of the parameters.

If the C program and a text are different, one of the two does not follow the
specification. Find which one before you change a file. A text is never
written with the C program.
