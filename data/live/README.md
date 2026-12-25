# Live run of the tool, 25 December 2026

One run of 100 confirmed uplinks on the laptop, with a delay of 306 ms in each direction,
near the limit of RX1. The tool itself captured on the interface of the gateway (`-i`), and
wrote the capture to a file (`-w`). A stop signal (SIGINT) ended it.

- `.live.csv`, `.live.summary.txt`, `.live.last.txt`: output of the live capture
- `.tool.csv`, `.summary.txt`: output of the tool for the file `.pcap`, later
- the other files: see `data/validation/README.md`

The two CSV files are equal byte for byte, and the two texts of the indicators too:

    cmp data/live/d306-l0.live.csv data/live/d306-l0.tool.csv
    cmp data/live/d306-l0.live.summary.txt data/live/d306-l0.summary.txt

To measure again, with the bench ready (`bench/README.md`), about 2 minutes:

    bench/run.sh live
    bench/run.sh store results/<time>-live
