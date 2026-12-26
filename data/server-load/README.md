# Time `p` of the server with a busy processor or a busy disk, 26 December 2026

9 runs of 50 confirmed uplinks on the laptop, 0 ms, without loss, one uplink each 1.2 s, in the order of the
first number. The second part of the name is the program of the background (`bench/background.py`):

- `quiet`: no program;
- `processor`: one endless loop with the lowest priority (nice 19);
- `disk`: one small write each 20 ms, which the system writes to the disk at once (`fsync`).

| File | Content |
|---|---|
| `validation.csv` | one line for each run: classes, comparisons, `p` |
| `load.csv` | load of the computer (1 minute) before and after each run |
| `N-NAME.json`, `N-NAME.tool.csv` | environment of the run, and output of `downlinkscope` |
| `N-NAME.steps.csv`, `N-NAME.steps.txt` | time of each step of ChirpStack, from its log (`bench/steps.py`) |

**The computer was not quiet:** another project worked on it, and the load was 2.15 to 3.19, also in the runs
`quiet`. The load of the minute before a run is still a part of `load_before`. The result is in `docs/JOURNAL.md`.

To repeat it, with the bench ready (`bench/README.md`), about 13 minutes:

    bench/run.sh server-load
    bench/run.sh store results/<time>-server-load
