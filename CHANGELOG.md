# Changelog

What changed for the user of `downlinkscope`, and in the results. The history of the code is in
`git log`, and the state of the project in `docs/STATUS.md`. The versions follow
[Semantic Versioning](https://semver.org).

## Unreleased

No version is published yet. The program says 0.1.0. Version 1.0.0 comes with the results of all
the experiments.

### Program

- `-r FILE` reads a capture file, and `-i NAME` captures on an interface until SIGINT or SIGTERM.
  `-w FILE` stores the packets of a live capture. A stop loses no packet.
- `-v` writes one line for each radio packet and each message of the Semtech protocol. A malformed
  datagram is counted and reported, and it never stops the program.
- `-o FILE` writes a CSV file: for each uplink its class (`RX1`, `RX2`, `LOST`, `NO_ORDER`), the
  arrival and the margin of each order, the answers of the gateway, and if the radio was busy.
- `-s` writes the indicators: rates of the classes, answers of the gateway, margins.
- `-R` and `-m` give the delay of the window RX1 and the time that the gateway needs.
- `-d` writes the round trip of the link and the time of the server, for each gateway, and the
  longest round trip that is possible for each window.
- A frame that several gateways receive counts one time. The other lines have the class `COPY`.
- `-s` compares the orders that a gateway accepted with the packets that it transmitted (`txnb`).
- `-a` writes an alarm for a repeated frame, for a burst of join requests, and for a gateway that transmits
  longer than the law permits. With `-s`, also the highest transmit time of each band.

### Test bench

- Network with delay and loss (`tc netem`), ChirpStack 4 in Docker, simulated gateways and devices.
  The original queue of the Semtech gateway decides if an order is accepted.
- Campaigns with checks after each run, predictions that are published before the measurement, and
  `make reproduce`, which makes the analysis and the figures again from the stored data.
- A diagnosis of the link to the server (`bench/diagnose.py`).
- Checksums of all the stored results (`make check-data`), and a description of each file in `data/README.md`.
- The Things Stack 3.37.0 as a second server. Its first runs give the predictions of the experiments E17 and E19.
- The same server with one line changed (`bench/tts.sh up-full-rtt`), for a comparison. It is not used yet.
- The emulator ELoRa as a second gateway, behind a slow link (`bench/elora.sh`). It is not used yet.
- `bench/tts/rule.py`: the captured traffic alone shows how The Things Stack chooses between RX1 and RX2 (`data/rule.csv`, `figures/rule.svg`).
- A second set of predictions for a faster server (`data/p-315/`). The analysis compares each campaign with the set whose
  server time is nearer to its own.
- A third set of predictions for the second computer (`data/p-311/`). The experiments E3, E5 and E7 to E16 are measured there. E21 is E1
  again near its limits, on that computer.
- The figures are PDF and SVG files that are equal, byte for byte, on each computer: their letters come with matplotlib, and they are not
  compressed. The CI compares them.
- `bench/second_machine.sh` says before the build that a clone on a network share is not possible.
- Correction: on a computer in French, or in another language with a decimal comma, `bench/run.sh` calculated wrong
  times, and the captures were too short. The language of the computer has no effect on the scripts now.

### Results

- Experiment E1: 230 runs. The limits for the delay are 307.6 ms for RX1 (predicted 307.2 ms) and
  402.8 ms for RX2 (predicted 403.0 ms).
- Experiment E4 (`R` = 5 s), the first 119 of its 170 runs: the limit is 2322.1 ms, 14.9 ms above its prediction, because the
  server is faster than before. The equation with the new time of the server gives 2320.3 ms.
- Experiment E6, a short E1 on a second computer: 84 runs. The server answers in 310.8 ms there. The limits are 322.5 ms for RX1
  (equation 322.6 ms) and 412.5 ms for RX2 (equation 410.7 ms).
