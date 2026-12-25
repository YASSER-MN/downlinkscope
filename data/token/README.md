# Two open orders with the same token, 25 December 2026

One case, seen in one run at 402 ms on our bench. It is not a rate, and says nothing about other servers.
`token.pcap`: 43 packets of this run, cut by time, not changed. `events.txt`: the messages of
the three uplinks 00d15000, 00d15001 and 00d15002, all with the frame counter 19.

    build/downlinkscope -r data/token/token.pcap -v

| Time in s | Packet with the token 8959 |
|---|---|
| 1.410 | order for RX1 of 00d15000. Answer: `TOO_EARLY` |
| 2.217 | order for RX2 of 00d15000. Answer: accepted. It needs 0.4 s to the server |
| 2.811 | order for RX1 of 00d15002, sent by the server 0.4 s before. Answer: `TOO_EARLY` |
| 3.619 | order for RX2 of 00d15002. Answer: accepted |

- **The tool** (`-o`): both uplinks are RX2. It is equal to the log of the simulated gateway. In this
  cut, `radio_busy` can differ from the complete run, because the frames before the cut are missing.
- **The server**: line 4 of `events.txt` says that RX1 of 00d15002 was accepted. This is wrong: it is the
  answer to 00d15000, which gets no event. Line 6 is the correct event of 00d15002.
- **Probability**: the token is the low 16 bits of a random number, 1/65536 for each pair of open
  orders. Source: fact F16 in `docs/spec/SPEC.md`.
