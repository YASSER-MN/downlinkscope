# Changelog

What changed for the user of `downlinkscope`, and in the results. The history of the code is in
`git log`, and the state of the project in `docs/STATUS.md`. The versions follow
[Semantic Versioning](https://semver.org).

## 1.0.0 (January 2027)

The first version, with the results of all the experiments.

### Program

- `-r FILE` reads a capture file, and `-i NAME` captures on an interface until SIGINT or SIGTERM.
  `-w FILE` stores the packets of a live capture. A stop loses no packet.
- `-v` writes one line for each radio packet and each message of the Semtech protocol. A malformed
  datagram is counted and reported, and it never stops the program.
- `-o FILE` writes a CSV file: for each uplink its class (`RX1`, `RX2`, `LOST`, `NO_ORDER`), the
  arrival and the margin of each order, the answers of the gateway, and if the radio was busy.
- `-s` writes the indicators: rates of the classes, answers of the gateway, margins.
- `-R` and `-m` give the delay of the window RX1 and the time that the gateway needs. If the orders do not agree with `-R`, a
  warning says which value to check, also if `-R` is one second too short and all the answers look like RX2.
- `-d` writes the round trip of the link and the time of the server, for each gateway, and the
  longest round trip that is possible for each window.
- A frame that several gateways receive counts one time. The other lines have the class `COPY`.
- `-s` compares the orders that a gateway accepted with the packets that it transmitted (`txnb`).
- `-a` writes an alarm for a repeated frame, for a burst of join requests, and for a gateway that transmits
  longer than the law permits. With `-s`, also the highest transmit time of each band.
- An uplink whose windows are not finished at the end of a capture does not count in the rates.
- When the capture is open, the program gives up its special rights, after `sudo` and after `setcap`. So the files of `-o` and `-w` belong to the
  user who typed `sudo`, and they can be in each folder where this user can write, also through a group. These options never destroy the input, and an
  older file stays if the capture cannot start.
- If the computer does not read all the packets of a live capture in time, a line says how many are missing, and that some classes can be wrong.
- If a capture has more than two million uplinks, orders or reports, the results end there, but `-v` and the alarms `REPLAY` and `JOIN_BURST` go on.
  A signal during the reading of a file gives the exit code 1: the results are not those of the complete file.

### Test bench

- Network with delay and loss (`tc netem`), ChirpStack 4 in Docker, simulated gateways and devices.
  The original queue of the Semtech gateway decides if an order is accepted.
- Campaigns with checks after each run, predictions that are published before the measurement, and
  `make reproduce`, which makes the analysis and the figures again from the stored data.
- A diagnosis of the link to the server (`bench/diagnose.py`).
- Checksums of all the stored results (`make check-data`), and a description of each file in `data/README.md`.
- The Things Stack 3.37.0 as a second server. Its first runs give the predictions of the experiments E17 and E19.
- The same server without the division of the round trip by two (`bench/tts.sh up-full-rtt`), for a comparison. It is the server of the experiment E19.
- The emulator ELoRa as a second gateway, behind a slow link (`bench/elora.sh`): experiment E18.
- `bench/tts/rule.py`: the captured traffic alone shows how The Things Stack chooses between RX1 and RX2 (`data/rule.csv`, `figures/rule.svg`).
- A second set of predictions for a faster server (`data/p-315/`). The analysis compares each campaign with the set whose
  server time is nearer to its own.
- A third set of predictions for the second computer (`data/p-311/`). The experiments E3, E5 and E7 to E16 are measured there. E21 is E1
  again near its limits, on that computer.
- The figures are PDF and SVG files that are equal, byte for byte, on each computer: their letters come with matplotlib, and they are not
  compressed. The CI compares them.
- `bench/netns.sh`: `capture` has only the rights of its user and the right to capture, `up` refuses if a larger network of this computer
  contains the addresses of the bench, and its language is always C.
- `data/refused.csv`: each attempt of a campaign that was refused, with its reason.
- `bench/recheck.py` reads the recording of each run again, and compares the result with the published table. The recordings are a file of
  this version on the page "Releases".
- `bench/load.py --pairs` compares each run of the load with simulated runs that send at the same moments (`data/load-pairs.csv`), and
  `bench/recheck.py` counts the losses that the link of E2 really had (`data/link-loss.csv`).
- `bench/clock.py` measures the clock and the speed of the computer during a campaign (`data/clock.csv`, `data/speed.csv`).
- Each table of limits has the two measured delays around the limit: the interval of the random draws alone is too narrow.
- `bench/second_machine.sh` says before the build that a clone on a network share is not possible.
- Correction: on a computer in French, or in another language with a decimal comma, `bench/run.sh` calculated wrong
  times, and the captures were too short. The language of the computer has no effect on the scripts now.

- A test sends the frames of ten reference captures again, byte for byte, with a RAW socket: also a fragment or a wrong length, which an
  ordinary socket cannot send (`tests/golden/raw_replay.py`).
- A third real capture is in the tests: ten devices, and a radio that is still busy for a third of the answers (`tests/golden/busy.pcap`).
- `make test` ends with the names of the live tests that this computer does not permit.

### Results

All the delays are those of one direction, for ChirpStack 4.20.1 if the line names no other server. The prediction of each experiment was
on GitHub before its first run. For most experiments, each run is compared alone: 2,442 of 2,472 rates are as predicted. For the experiments
where chance counts (losses, load, random delay), the runs of a setting are compared together: 247 of 261 comparisons are as predicted.
`data/` has all the runs, and `docs/JOURNAL.md` the details.

- **E1, the delay:** the limits are 307.6 ms for RX1 (predicted 307.2 ms) and 402.8 ms for RX1 or RX2 (predicted 403.0 ms).
- **E2, losses:** with 10 % in each direction, 17 % of the answers are lost at 100 ms, and 39 % at 380 ms.
- **E3 and E8, several devices:** with 50 devices at 380 ms, the radio transmits 25 % of the answers with RX2 at SF12, and 66 % with RX2 at SF9.
- **E4, `R` = 5 s:** the limit is 2,322.2 ms. The prediction was 2,307.2 ms, for an older time of the server. The equation with the measured time gives 2,320.4 ms, the largest difference of the 15 limits.
- **E5, the older gateway (`m` = 32.5 ms):** 328.5 ms for RX1, and 323.0 ms with the newer one (E21).
- **E6, a second computer:** between 320 and 325 ms for RX1, and the equation with the `p` of this computer gives 322.6 ms.
- **E7, only RX2:** 823.0 ms. **E13, the bridge on the gateway:** 822.6 ms. **E21, the default setting on the same computer:** 411.0 ms.
- **E9, `R` = 5 s in the devices only:** no effect, 322.6 ms for RX1. **E10, 150 ms less in the server:** 398.6 ms for RX1.
- **E11, two gateways:** with 290 and 455 ms, 100 % of the answers are lost. The fast gateway alone delivers 100 %.
- **E12, two different directions:** only their sum counts.
- **E14, a random delay:** no sharp limit any more. As on a satellite link (343 ms, standard deviation 40 ms), 82.0 % of the answers go in RX2. RX1 has 18.0 %,
  just below its published range (18.8 to 29.6 %): the delays that the network drew for these messages were longer than the setting.
- **E15, a gateway that hears nothing while it transmits:** with 50 devices at 380 ms, it loses 52 % of the uplinks with RX2 at SF12, and 25 % with RX2 at SF9.
- **E16, a frame that comes two times:** the repeated frame gets no answer.
- **E17, The Things Stack 3.37.0:** it loses most of the answers from 253 to 514 ms, although RX2 is still possible. **E19, the same server without the division
  of the round trip by two:** 99 % or more are accepted from 300 to 700 ms, after the first five messages of a run.
- **The rule of this server, from the traffic alone** (added after the measurements): one line separates 6,996 orders of E17 without an exception, and its factor is
  from 0.498 to 0.508, so one half of the round trip.
- **E18, the emulator ELoRa behind a slow link:** at 350 ms, 99.6 % of the answers are lost, although RX2 is still possible.
- **E20, E1 again with a faster server:** the limits move to 321.3 and 410.9 ms, as predicted.
- **E22, losses with the bridge on the gateway:** with 10 % in each direction, 0.4 % of the answers are lost at 100 ms, 20 % at 380 ms and 38 % at 600 ms.
  The exchange crosses the link two times and not four, and TCP repairs a loss if it has the time.
