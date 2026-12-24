# Reference files

A program can only be trusted if its result is compared with a result that
it did not make. This folder has captures, and the text that
`downlinkscope -r FILE -v` must write for each of them (`docs/spec/SPEC.md`,
section 8).

| File | Origin |
|---|---|
| `smoke-d0.pcap`, `smoke-d380.pcap` | real traffic of the bench: `bench/run.sh smoke`, 24 December 2026, 13:01 UTC, commit `5778d8e`, ChirpStack 4.20.1, Gateway Bridge 4.1.2. 10 confirmed uplinks with a delay of 0 ms, then 10 with 380 ms in each direction |
| `smoke-*.refsim.csv` | log of the simulated gateway in the same runs: the result of each uplink |
| `smoke-*.json` | parameters of the same runs |
| `malformed.pcap` | artificial: at least one frame for each error name, and rare forms that are valid |
| `link-*.pcap` | artificial: one exchange with other network headers (raw IP, the two Linux "cooked" headers, IPv6) |
| `*.verbose.txt` | the expected text, written by `reader.py` |

| Program | Use |
|---|---|
| `reader.py` | second reader of the captures. It follows the same specification and shares no code with the C program |
| `make_samples.py` | builds the artificial captures, always the same bytes |
| `check.sh` | compares the C program with the reference files, then calls `compare.py` |
| `compare.py` | makes a random capture with valid and damaged datagrams, and compares the C program with `reader.py` |
| `live.sh`, `replay.py` | test of the live capture in a private network namespace |

The times, the addresses, the ports and the LoRaWAN fields of the texts were
also compared with tshark 4.2.2: 139 messages, 61 LoRaWAN frames, 0
differences.

If the C program and a text are different, one of the two does not follow the
specification. Find which one before you change a file. A text is never
written with the C program.
