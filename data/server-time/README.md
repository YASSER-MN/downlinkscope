# Time `p` of the server, 24 December 2026

6 runs of 100 confirmed uplinks on the laptop, without loss, in the order of the
first number. `N-dD-gG`: delay of D ms in each direction, one uplink each G s.
The settings go forward and then back, to separate a slow change with the time
from an effect of the gap or of the delay. The result is in `docs/JOURNAL.md`.

To repeat it, with the bench ready (`bench/README.md`), about 12 minutes:

    bench/run.sh server-time
    bench/run.sh store results/<time>-server-time
