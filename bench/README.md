# Test bench

The test bench runs on one Linux host. It contains a real ChirpStack v4
network server in Docker, and an impaired network link between the gateway
side and the server side.

```
 namespace dls-gw          namespace dls-wan (router)        root namespace
 +--------------+          +------------------------+        +----------------+
 | gw0          |==========| wan-gw        wan-srv  |========| dls-srv0       |
 | 10.10.1.2/24 |          | 10.10.1.1     10.10.2.1|        | 10.10.2.2/24   |
 +--------------+          +------------------------+        +----------------+
  gateway simulator         netem delay and loss on           ChirpStack
  and capture point         the egress of both sides          (UDP 1700)
```

The delay D and the loss L apply one time in each direction. A round trip
has a delay of 2 x D. The interface `gw0` has no impairment, so a capture
timestamp on `gw0` is the time at which the gateway sends or receives a
datagram.

The four interfaces have permanent neighbour entries. Without them, the
hosts use ARP, and the ARP messages cross the delayed link: the first
datagram after an address resolution then has an extra delay of 2 x D
(measured: 400 ms and not 200 ms for D = 100 ms). With permanent entries,
no ARP exchange occurs during an experiment.

## Requirements

- Linux with root rights, `iproute2`, the `sch_netem` kernel module and
  `veth` support. `netns.sh up` checks this and stops with a message if
  something is missing.
- Docker Engine with the Compose plugin. The user is in the `docker` group.
  On WSL 2 with Docker Desktop, use the private engine (see "WSL 2").
- Python 3.11 or later, for the programs in Python.
- `openssl` and `curl`, for the scripts of the bench.

Tested on Debian 13 in an LXC container on Proxmox VE (kernel 7.0).

## Files

| File | Function |
|---|---|
| `netns.sh` | creates the three namespaces and applies `netem` |
| `bench.sh` | starts and stops the ChirpStack containers |
| `engine.sh` | private Docker Engine, only for WSL 2 with Docker Desktop |
| `probe.py` | sends a Semtech `PULL_DATA` packet and waits for `PULL_ACK` |
| `refsim.py` | simulated gateway and devices. The original queue of Semtech decides if an order is accepted |
| `airtime.py` | time on air of an order (specification, section 9) |
| `run.sh` | runs one scenario and stores its capture, its log and its environment in `results/` |
| `validate.py` | compares the tool with the log of the gateway and with the events of ChirpStack |
| `model.py` | predicted losses for each delay, from measured values |
| `measures.py` | times of one run, used by the programs above |
| `gateway/`, `semtech_queue.py` | the original queue of the Semtech gateway (`third_party/semtech`), for Python. `make bench-lib` builds it |
| `load.py` | simulation of several devices with this queue. With `--pairs`: each measured run against simulated runs that send at the same moments |
| `predict.sh` | makes the files `data/prediction-*.csv` again, but not the one of `e22` |
| `tcp_link.py` | the prediction of `e22`: what the TCP of Linux does on a slow link that loses packets |
| `analyse.py` | compares the runs of an experiment with its published prediction |
| `causes.py` | counts the answers of the gateway for each setting: `data/NAME/causes.csv` (`make reproduce`) |
| `second_machine.sh`, `second_machine.py` | the same work on another computer, and the limits of the two computers in one table (E6) |
| `secondary.py` | a second method for the limits: it measures from the capture how much time was left for each uplink, and how much time the gateway really needs (`secondary.py --experiment e4`, or `secondary.py FOLDER` for other runs) |
| `rhythm.py` | when the answers of the server are fast: in E1, they come back every 12.5 s (`rhythm.py data/e1`) |
| `figures.py` | figures of the report, from `data/` (`make reproduce`): PDF and SVG files that are the same on each computer, and PNG files with `--png` |
| `plan.py` | list of the runs of a campaign, in `campaigns/` |
| `trial.py` | puts the runs of a trial in the folders of their experiments, to test `analyse.py` and `causes.py` with real files |
| `campaign.sh`, `campaign.py` | measure and check all the runs of a campaign, and continue after a stop |
| `relay.py` | TCP relay to the MQTT broker, for the runs with the bridge on the gateway |
| `settings.py` | gives the server the settings that a run needs, and checks them in the run |
| `tts.sh`, `tts/` | the second server, The Things Stack: containers, configuration, and its own `provision.py` |
| `tts/rule.py` | how this server chooses the window of an answer, from the captured traffic alone (`make reproduce`): `data/rule.csv` |
| `elora.sh`, `elora/` | the emulator ELoRa behind a slow link: build, one run, and the experiment E18 |
| `wrong_setting.py` | test on the bench: a run with a wrong setting must be refused |
| `steps.py` | time of each step of ChirpStack, from its log (`run.sh server-log`, then `run.sh steps`) |
| `diagnose.py` | says which part of the link to a server is broken: name, path, service or delay (`docs/NOTICE.md`, section 8) |
| `small_dns.py` | DNS server with a few names, for `run.sh diagnose`: `diagnose.py` on the gateway in four real cases, 1 minute. PASS if each exit code and each conclusion are correct |
| `background.py` | keeps the processor or the disk busy, for `run.sh server-load`: does the time `p` of the server depend on a quiet computer? 9 runs, 13 minutes |
| `clock.py` | records the clock and the speed of the computer during a campaign: `data/clock.csv` and `data/speed.csv` |
| `recheck.py` | makes the table of each published run again from its recording, with the file of the recordings from the page "Releases" (`data/README.md`). It also counts the losses that the link of E2 really had |
| `data_sums.py` | checksums of `data/` (`make data-sums`, `make check-data`) |
| `provision.py` | creates the application, device profile, gateway and devices |
| `chirpstack/` | Docker Compose file and configuration, see `chirpstack/UPSTREAM.md` |

Files that the scripts create, and that are not in the repository:
`chirpstack/.env` (API secret), `.api_key` (API key), `devices.csv`
(device session keys). `tts/` has the same three files, and the changed copy of its server in `tts/.build/`.
`elora/.build/` has the emulator.

## Procedure

Do the steps in this order. The network must exist before ChirpStack
starts, because the gateway bridge listens on the bench address only.

```sh
# 1. Network: create it, then check the delay with ping.
sudo bench/netns.sh up --delay 100
sudo bench/netns.sh verify          # expected: round trip 200 ms, PASS
sudo bench/netns.sh set --delay 0

# 2. ChirpStack.
bench/bench.sh up                   # expected: "ready"
bench/bench.sh versions             # exact image digests

# 3. Check that the gateway bridge receives traffic from the gateway side.
sudo bench/netns.sh exec python3 "$PWD/bench/probe.py" --stat
                                    # expected: PULL_DATA: OK, PUSH_DATA: OK

# 4. Create the bench objects in ChirpStack.
python3 -m venv bench/.venv
bench/.venv/bin/pip install -r bench/requirements.lock
bench/bench.sh apikey
bench/.venv/bin/python bench/provision.py --devices 1
```

Options of `netns.sh up` and `netns.sh set`:

| Option | Effect |
|---|---|
| `--delay MS` | delay in each direction |
| `--loss PCT` | loss in each direction |
| `--delay-down MS` | another delay from the server to the gateway. `--delay` is then only the delay from the gateway to the server |
| `--second-delay MS` | a second gateway with the address 10.10.1.3, and its delay in both directions |
| `--jitter MS` | random delay for each datagram, with this standard deviation. A datagram can pass another one |

The last three are not kept: a command without them goes back to one constant delay for all.
`--delay` and `--loss` keep their last value. `netns.sh capture FILE SECONDS lo` captures inside the
gateway, for a bridge that runs there. An older installed copy (see "Runs without a password")
does not know these options.

To stop:

```sh
bench/bench.sh down                 # keeps the ChirpStack data
sudo bench/netns.sh down
```

`make bench-up` and `make bench-down` do steps 1 and 2, and the stop.

## First captures

`run.sh` needs `jq` and `tcpdump`. It uses the reference gateway.

```sh
bench/.venv/bin/python bench/provision.py --devices 8
bench/run.sh smoke
```

Expected: ten `RX1` at 0 ms, then ten `RX2` at 380 ms. The folder
`results/<time>-smoke/` contains the captures, the logs and the environment.

## Validation of the tool

```sh
make
bench/run.sh validate 10            # a try with 10 uplinks for each run, 5 minutes
bench/run.sh validate               # 7 runs of 200 uplinks, about 20 minutes
bench/run.sh compare results/<time>-validate    # only the comparison, again
bench/run.sh live                   # the tool captures itself, 100 uplinks, 2 minutes
bench/run.sh compare data/validation            # the stored runs, without a bench
bench/run.sh refused                # both orders refused: the error events of the application, 3 minutes
```

At the end, `validate.py` compares the tool with two sources that do not use its
code: the log of the reference gateway, and the events of ChirpStack on MQTT.
Expected: "no difference" and exit code 0. It writes `validation.csv` in the
folder. `run.sh live` also compares the live output of the tool with its output for the
file that it wrote. The file `.gateway.log` has the texts of the original queue.

`model.py` calculates the losses for other delays from the measured runs. The
median of the server time changes by about 5 ms between equal runs, so use many
runs. The columns `low` and `high` are the interval between the runs:

```sh
bench/run.sh predict FILE data/validation data/server-time
```

## Predictions and analysis

The predictions of all the experiments were published before the first run of E1,
together with the rules and the program of the analysis (`docs/spec/SPEC.md`,
section 7). They use only the measured times of the server in `data/e0`. The experiments
`e11` to `e16` came later: their predictions are in section 14, and `campaign.py` refuses to
start them while this section has the word DATE and not the date of its publication.
The same rule is for `e17`, `e18` and `e19` with the sections 15, 16 and 17, and for `e22` with section 21. The source of the
predictions of `e17` and `e19` is `data/e0-tts`.

`e22` has the bridge on the gateway and a link that loses packets. TCP then sends the lost segments again, and no equation of the model
says when. So `tcp_link.py` measures its prediction, with the TCP of Linux on an imitated link, without the bench. This is a matter of chance, so
`make predictions` does not make this file again:

```sh
python3 bench/tcp_link.py data/e20/runs >FILE   # 22 minutes. Needs user namespaces, no root rights
```

Since 26 December the server is faster, so `e5`, `e7` and `e9` to `e15` have a second set of predictions in `data/p-315/`, from the
first 119 runs of `e4` (specification, section 19). `campaign.py` waits for the date of this section too. `analyse.py` compares a campaign
with the set whose `p` is nearer to its own. `e20` is `e1` again, near its two limits, with the faster server.

The experiments `e3`, `e5` and `e7` to `e16` are measured on a second computer, a server of the university (section 20). Its `p` is
310.8 ms, so there is a third set in `data/p-311/`, from the runs of `e6`. `e21` is `e1` again, near its two limits, on this computer.

```sh
make reproduce          # predictions, analysis of each folder of data/, figures in figures/
make predictions        # makes data/prediction-*.csv again. Expected: 'git diff data' shows nothing
python3 bench/steps.py --compare data/e0        # p of the tool and the log of the server, for each uplink
python3 bench/analyse.py e1     # after the campaign: data/e1/points.csv and data/e1/limits.csv
```

## Campaigns

A campaign is a list of runs, in random order with a fixed seed. `plan.py` makes
the list `campaigns/NAME.csv`, and `campaign.py` measures it:

```sh
bash bench/campaign.sh e0 3         # the first 3 runs that are not finished
bash bench/campaign.sh e0           # all the others, about 2 hours
bench/run.sh store results/e0       # copy runs.csv to data/e0/, the files to data/e0/runs/, write the checksums
make data-sums                      # after the analysis: its tables are new files
```

Each run is checked: no difference in `validate.py`, no open uplink, a correct
round trip, no malformed datagram, stable clocks, no order that is overwritten or
missed in the gateway, no slow program of the gateway, no change of the code that is
not committed. A run that fails goes to
`results/NAME/failed/` with the reason, and is measured again: at the most 3 attempts for each start
of the script. The script can be stopped and started: a finished run is in
`results/NAME/runs.csv` and is not measured again. A run that failed 3 times gets 3 new attempts at the
next start, and `data/refused.csv` has each refused attempt.

On a computer that rests between two uplinks, the server is slower (`docs/JOURNAL.md`, 27 December 2026), and a time
service or the host of a virtual machine can change the clock. So during the campaigns of the laptop, this program recorded the clock
(since 27 December 2026) and kept the processor awake (since 28 December):

```sh
python3 bench/clock.py results/clock.csv results/speed.csv --awake
```

### Settings of the server

Some experiments change a setting. The list of the runs has one column for each one:

| Column | Default | Where |
|---|---|---|
| `rx1_delay_s`, `rx2_sf` | 1, 12 | device profile: `provision.py --update` activates all the devices again |
| `region_delay_s`, `dedup_ms`, `rx_window` | 1, 200, 0 | files of ChirpStack: variables of `docker-compose.yml`, then `bench.sh up` |
| `lead_time_ms` | 42.5 | simulated gateway and tool: 42.5 (`sx1302_hal`) or 32.5 (`packet_forwarder`) |
| `duration_s` | empty | random times of the uplinks during this time, the seed is the repetition |

These columns are empty in a run with one gateway and one constant delay. The older lists do not have them:

| Column | Where |
|---|---|
| `second_delay_ms` | a second gateway (`10.10.1.3`) with its own delay: `netns.sh` and `refsim.py` |
| `signal` | signal-to-noise ratio at the two gateways in dB, `-1,8`: `refsim.py` |
| `priority` | weights of the two gateways, `100,1`: `provision.py --gateway-eui EUI --priority N`. Empty: equal |
| `delay_down_ms`, `jitter_ms` | delay of the other direction, and standard deviation of random delays: `netns.sh` |
| `bridge` | `gateway`: the Gateway Bridge runs on the gateway, and its MQTT connection crosses the slow link. See below |
| `half_duplex`, `stat` | the gateway hears nothing while it transmits, and it sends its report each 30 s: `refsim.py` |
| `repeat`, `repeat_after_s` | each device sends the same frame again: `refsim.py` |
| `fcnt_check` | the server refuses a frame counter that it already saw: `provision.py --update --fcnt-check` |
| `server` | `tts`: The Things Stack, see "Second server". `tts-full-rtt`: the same without the division of the round trip by two. Empty: ChirpStack. All the runs of a list have the same one |

The round trip is measured before each run with the constant delays, one time for each gateway. The random
delays start after this. With two gateways, `p` is the arrival of the order minus one direction of the fastest
link, where the server gets the first copy, and minus one direction of the link of the order. With `fcnt_check`,
the counters of each attempt start 100 later than those of the attempt before, because the server refuses the
old ones.

With `bridge` = `gateway`, `run.sh` starts a copy of the program of the container (`build/chirpstack-gateway-bridge`,
from `bench.sh up`) in the namespace of the gateway, with `chirpstack/bridge-on-gateway.toml`, for each run a new
process. `relay.py` copies its MQTT connection to the broker, which has an address only in the network of the
containers. The capture is on `lo`. A second capture on `gw0` must stay empty: else the bridge of the container
also took part, and the run is refused. This bridge forgets a gateway after 60 to 120 s, so the campaign waits 125 s
before the first of these runs. With losses, the connection and its subscription can need several seconds more, and a late order must still be in the
capture. So these runs wait 15 s more before the first uplink, and 10 s more after the last one.

`campaign.py` applies all the settings at the start of each call, and after a run that shows a wrong
one. Else it changes a setting only if the last run had another one (`results/server.json`). After
that it sends 10 uplinks that do not count. At the end the server gets its default settings again, also
after an error, a stop or the end of the terminal. The commands are in `results/server.log`. The log of
ChirpStack disappears with its container, so the campaign stores it before: `results/NAME/server-TIME.log`.

The program does not trust this file. A run is refused if one of these shows another setting:

- the delay and the data rate of each order in the capture. With both windows, an
  order for RX2 without a refused order for RX1 is also wrong;
- the windows that ChirpStack gave to MQTT. They show the data rate of RX2 also when no
  order goes to RX2;
- the median of `p`: 300 to 400 ms with the default settings, 1 s more for each second that
  the device has more than the region, and less with a shorter deduplication delay. With random delays
  (`jitter_ms`), the range is wider: 269 to 431 ms for 50 uplinks and 40 ms. If the bridge is on the gateway and
  the link loses packets, the value at 5 % decides, and not the median: many orders can wait for a repair of TCP;
- `m`, `R` and the time from the first to the last uplink, in the result of the tool.

In `runs.csv`, the columns `seen_capture` and `seen_mqtt` keep the first two. With
`rx_window` = 2 there is no order for RX1, so `p` comes from the order for RX2 (column
`p_window`). The runs of `data/e0` and `data/e1` are older and do not have these columns: `p` is from RX1.

```sh
bench/run.sh campaign trial         # one short run for each setting, 10 minutes. It is not a result
bench/run.sh campaign pilot6        # one short run for each setting that no other trial had, 20 minutes. It is not a result
bench/run.sh campaign check         # two short runs, after a change of the campaign program
bench/run.sh wrong-setting          # the server only uses RX2, the run needs both windows: refused
```

A campaign stops if 3 runs one after the other failed all their attempts. A reason that
starts with "token case" is a fault of the gateway bridge, not of the tool (specification, F16).

### Second server

The lists `e0-tts`, `pilot3`, `e17`, `pilot5` and `e19` use The Things Stack (`tts.sh`, `tts/`). It has the address of ChirpStack, so only
one of the two servers can run. `campaign.py` changes the server itself:

1. At the start: `tts.sh down`, `bench.sh down`, `tts.sh up`, then 10 uplinks that do not count.
2. Before each attempt: `tts/provision.py` with a new gateway EUI. This server keeps the last round trips of a gateway for
   30 minutes, and it chooses the window with them. With a new gateway, a run does not depend on the one before.
3. At the end, also after an error or a stop: `tts.sh down`, then `bench.sh up` with the default settings. The next campaign
   with ChirpStack applies all its settings again.

There are differences in the check of a run:

- This server gives no events here, so `validate.py` compares two sources and not three: the tool and the log of the
  gateway. The columns about the events have the word `none`.
- An uplink has one order at the most: for RX1 (`R`, SF7) or for RX2 (`R` + 1 s, SF9). Two orders are an error.
- `p` is the arrival of this order minus the round trip, for RX1 or for RX2 (`p_window` = 0). The first 5 uplinks do not
  count. The median must be between 390 and 530 ms.

`runs.csv` has all the 55 uplinks of a run. `analyse.py e17` leaves the first 5 out, because the server uses the round trip
only after 5 answers of a gateway. `predict.sh` makes the prediction of E17 from `data/e0-tts`.

`pilot5` and `e19` use the same server without the division of the round trip by two: it compares the time with the complete round trip, and not with
one half of it (`tts/full-rtt.patch`). `campaign.py` starts it with this command and not with `tts.sh up`:

```sh
bench/tts.sh up-full-rtt    # the first start changes a copy of the official program, in bench/tts/.build
bench/tts.sh versions       # also the sha256 of the copy
```

`tts/full_rtt.py` replaces 20 bytes in the copy. It refuses a program that does not have these instructions exactly one
time. The image does not change, and neither the program nor the copy is in the repository.

During the first start of this server, the password of its administrator is visible in the list of the processes of this
computer. It is random, and only for this bench.

### The rule of this server, from the captured traffic

`tts/rule.py` asks how this server chooses between RX1 and RX2. It reads only the captured traffic of E17, E18 and E19. The rule has
the form "RX1 if the time left is at least `factor` x round trip + constant". `data/rule.csv` has one line for each experiment:

| Column | Content |
|---|---|
| `orders`, `first` | orders of the experiment, and those before five round trips, where the server has another rule |
| `constant_low_ms`, `constant_high_ms` | with the factor of the column `factor`, each constant between the two agrees with all the orders |
| `factor_low`, `factor_high` | for each factor between the two, one constant agrees with all the orders. Empty: no end |
| `constant_ms` | the constant that E17 gives. The next columns use it for the three experiments |
| `as_the_rule`, `radio_busy`, `other` | orders that follow this rule, orders that the server moved to RX2 because an older answer can occupy the radio, and the rest |

### The emulator ELoRa

[ELoRa](https://github.com/Orange-OpenSource/elora) simulates devices, a radio channel and gateways on ns-3, and
sends the traffic of its gateways to a real server. So E18 repeats a part of E17 with a gateway that this project did not
write. ELoRa is not modified: `elora/link.py` adds the delay between its gateway and The Things Stack.

```sh
bench/elora.sh build        # one time: ns-3 and ELoRa at two fixed commits, 250 MB in bench/elora/.build
bench/tts.sh up             # after bench/bench.sh down
bench/elora.sh pilot4       # one run of 2 minutes for each delay, 10 minutes. It is not a result
bench/elora.sh e18          # 12 runs of 5 minutes, about 65 minutes. Only after the publication of section 16
bench/tts.sh down
```

- It needs `cmake`, `g++`, the headers of libcurl (`libcurl4-openssl-dev`) and `/dev/net/tun` with rights for all users. It
  needs no root rights: the emulator runs in its own network namespace. The delay of `netns.sh` has no effect on it.
- Ubuntu 24.04 and later do not permit such a namespace to a normal user. This command permits it until the next restart:
  `sudo sysctl kernel.apparmor_restrict_unprivileged_userns=0`. `elora.sh` checks it first.
- `downlinkscope` captures live, on the side of the gateway, with `-m 32.5`: ELoRa has the queue of the older gateway (F28).
- `campaign.py` and `analyse.py` do not know these runs. `elora/experiment.py` checks them, and
  `make reproduce` makes `data/e18/points.csv` again with it.

### Second machine

Experiment E6 (specification, section 18) repeats the work on another computer. One script does all the steps, in a new clone,
as a normal user. Debian 13 or Ubuntu 24.04:

```sh
sudo apt install build-essential pkg-config libpcap-dev python3-venv jq git
git clone https://github.com/YASSER-MN/downlinkscope && cd downlinkscope
bash bench/second_machine.sh check      # 5 to 8 minutes, no Docker, no root rights
```

Make the clone on a disk of this computer, not on a network share (NFS). A home folder is often on one, and root cannot write there:
`df -T .` shows the type. `measure` checks this first.

`check` builds the program, starts the tests, and makes the predictions, the tables and the figures again. Expected:
`check: PASS`. Each file of `data/` is then the same, byte for byte.

```sh
sudo apt install tcpdump iproute2 iputils-ping openssl curl tmux # and Docker Engine with its Compose plugin
tmux                                    # the measurement continues if the connection to the computer ends
bash bench/second_machine.sh measure    # about 3 hours. It asks for the password of sudo one time
```

`measure` starts the bench, measures 10 uplinks at 0 ms and 10 at 380 ms, then the 84 runs of `e6`. At the end it prints the
limits of the two computers and the limits of the equation, and it writes `results/second-machine/e6.tar.gz`. After a stop, the
same command continues. `measure 2` stops after two runs: a trial.

The bench uses the networks `10.10.1.0/24` to `10.10.4.0/24`. If a VPN or the network of the building contains the first or
the second one, `measure` stops before it changes the network: disconnect it first. The network and the server of the bench
stay after the end. To stop them:

```sh
bench/bench.sh down
sudo bench/netns.sh down
```

### Slow program of the gateway

The gateway program is slow if it waits more than 10 ms before it reads an order
(`lead_min_us` below -10000). The order then has a smaller lead time than on a real
gateway, and its class can change. The limit was fixed before E1, from the runs in
`data/e0` and `data/validation` (24 December 2026): 67 runs, 5119 orders, median
0.73 ms, 99 % below 1.6 ms, 99.9 % below 2.2 ms, largest 3.5 ms. The largest wait of all
the later runs is 9.4 ms (E4), and that of the published validation 9.6 ms. The rule does
not look at the class of the uplink, so it cannot push the result in one direction.

Do not use the computer during a campaign: its load changes the server time.

## Runs without a password

A long campaign cannot wait for a password. Install a copy of `netns.sh` that
only root can change, and allow only this file. Do not allow the file of the
repository itself: a user who can change it would get root rights.

```sh
sudo install -o root -g root -m 0755 bench/netns.sh /usr/local/sbin/dls-netns
echo "$(id -un) ALL=(root) NOPASSWD: /usr/local/sbin/dls-netns" | sudo tee /etc/sudoers.d/dls
sudo chmod 0440 /etc/sudoers.d/dls
sudo visudo -c
```

Do the first command again after each change of `netns.sh`.

## WSL 2

The bench needs a WSL kernel of the series 6.6 or later. The series 5.15 has
no `sch_netem` module. `uname -r` shows the version, and `wsl --update` in
PowerShell installs the current one.

Docker Desktop cannot run the bench: its containers cannot listen on the
address `10.10.2.2`, which exists only inside WSL. A normal Docker Engine in
the same distribution conflicts with Docker Desktop. `engine.sh` installs a
separate engine with its own files, data and socket. It supports Debian 13
with systemd.

```sh
sudo bench/engine.sh install        # one time
sudo bench/engine.sh start          # after each start of WSL
bench/bench.sh up                   # uses the private engine
```

Rules for a measurement on a laptop:

- disconnect the VPN: its routes can contain the network `10.10.0.0/16`;
- stop Docker Desktop: it uses memory and processor time;
- stop the other distributions of WSL (`wsl --list --running`, then `wsl --terminate NAME`). All of them share one clock, and a time
  service in one of them moves it for all: the check of the clock then refuses the runs;
- connect the power supply and disable the sleep mode.

`sudo bench/engine.sh remove` deletes the engine and its data.

## Functional test without the bench network

On a computer with Docker but without the namespaces, start ChirpStack on
the loopback address. The gateway simulator then connects to
`127.0.0.1:1700`. No delay experiment is possible in this mode.

```sh
DLS_SERVER_IP=127.0.0.1 bench/bench.sh up
python3 bench/probe.py --server 127.0.0.1 --stat
```

## Web interface

The web interface listens on `http://10.10.3.10:8080`. Only the bench host
can reach this address: the containers publish no TCP port. From another
computer, open an SSH tunnel, then open `http://127.0.0.1:8080`:

```sh
ssh -L 8080:10.10.3.10:8080 <user>@<bench-host>
```

On WSL 2, the browser of Windows needs a forward (package `socat`), then open
`http://127.0.0.1:18080`:

```sh
socat TCP-LISTEN:18080,bind=127.0.0.1,reuseaddr,fork TCP:10.10.3.10:8080
```

The first login is `admin` / `admin`. Change this password immediately.

## Loss setting

`--loss L` drops each packet with probability L in each direction. For an
exchange that needs one packet in each direction, the success probability
is (1 - L)^2.
