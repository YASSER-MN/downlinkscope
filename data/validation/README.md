# Validation of the tool, 25 December 2026

7 runs of 200 confirmed uplinks on the laptop, with the commit in each `.json` file.
`dD-lL`: delay of D ms in each direction, loss of L % in each direction. The original
queue of Semtech decides in the simulated gateway.

- `validation.csv`: result of `bench/validate.py`, one line for each run
- `.pcap`: the capture, `.tool.csv` and `.summary.txt`: output of the tool for it
- `.gateway.csv`: log of the simulated gateway, one line for each uplink
- `.packets.csv`: its log of all the datagrams, `.gateway.log`: the texts of the original queue
- `.events.txt`: the messages between ChirpStack and its gateway bridge

The files of the first validation (24 December, with the rule in Python in place of the
original queue) are in the commit `86ed270`. The published predictions use their `p2`.

To repeat only the comparison, without a bench, after `make`:

    bench/run.sh compare data/validation

To measure again, with the bench ready (`bench/README.md`), about 20 minutes:

    bench/run.sh validate
    bench/run.sh store results/<time>-validate
