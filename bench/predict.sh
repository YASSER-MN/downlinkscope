#!/usr/bin/env bash
#
# predict.sh - write all the predictions again, from the measured times of the server.
#
# Usage: bench/predict.sh [FOLDER]
#   FOLDER  the runs of the campaign e0 (default: data/e0/runs)
#
# The files data/prediction-*.csv were published before the first run of E1 (see
# docs/spec/SPEC.md, section 7). This script makes the same files: 'git diff data'
# then shows no difference.

set -euo pipefail
export LC_ALL=C

cd "$(dirname "${BASH_SOURCE[0]}")/.."

readonly RUNS="${1:-data/e0/runs}"
# Median of data/validation and data/server-time: e0 has no order for RX2.
readonly P2_MS=1.604
# Medians of e0, for the second server: the same network and the same gateway (section 7 of the specification).
readonly E_MS=0.802
readonly K_MS=0.699
readonly SECOND_RUNS="data/e0-tts/runs"

# model NAME OPTION...: the rates of one experiment for each delay
model() {
    python3 bench/model.py "${RUNS}" --p2 "${P2_MS}" "${@:2}" >"data/prediction-$1.csv"
}

# more NAME OPTION...: more lines of the same table, with another setting
more() {
    python3 bench/model.py "${RUNS}" --p2 "${P2_MS}" "${@:2}" | tail -n +2 >>"data/prediction-$1.csv"
}

make --silent bench-lib
model e1 --delays 0:1000:50 290:320:2 390:415:1
model e4 -R 5 --delays 0:1000:50 2200:2250:50 2285:2330:5 2400:2400:1
model e5 -m 32.5 --delays 295:325:2 394:416:2
model e7 --rx-window 2 --delays 0:1000:100 790:820:2
# R = 5 s only in the device: the server waits 4 s more (F14 of the specification).
model e9 -R 5 --p-shift 4000 --delays 250:250:1 290:320:5 350:350:1 392:412:5 500:500:1
# deduplication_delay of 50 ms and not of 200 ms.
model e10 --p-shift=-150 --delays 366:396:2 430:450:2
# Section 14: two gateways, other links, the bridge on the gateway, a gateway that is deaf while it transmits.
model e11 --choice alone --delays 290:290:1
for pair in 50,150 50,240 50,260 250,350 250,380 250,440 250,460 \
    290,330 290,400 290,430 290,440 290,455 290,480 290,500; do
    more e11 --choice slow --delays "${pair%,*}:${pair%,*}:1" --second-delay "${pair#*,}"
done
more e11 --choice random --delays 290:290:1 --second-delay 470
more e11 --choice priority --delays 290:290:1 --second-delay 470
model e12 --delays 100:100:1 --delay-down 510
more e12 --delays 305:305:1 --delay-down 305
more e12 --delays 510:510:1 --delay-down 100
model e13 --bridge gateway --delays 0:0:1 200:400:100 600:600:1 780:780:1 792:820:4
model e14 --jitter 40 --delays 300:300:1 343:343:1 400:400:1
more e14 --jitter 0 --delays 343:343:1
python3 bench/load.py "${RUNS}" --p2 "${P2_MS}" --half-duplex --runs 200 >data/prediction-e15.csv
python3 bench/load.py "${RUNS}" --p2 "${P2_MS}" >data/prediction-load.csv
python3 bench/load.py "${RUNS}" --p2 "${P2_MS}" --curves >data/prediction-load-curves.csv
python3 bench/analyse.py --limits "${RUNS}" --p2 "${P2_MS}" >data/prediction-limits.csv
python3 bench/analyse.py --limits "${RUNS}" --p2 "${P2_MS}" --bridge gateway >data/prediction-limits-2.csv
# Section 15: the second server. Its time p comes from the campaign e0-tts.
if [[ -d ${SECOND_RUNS} ]]; then
    python3 bench/model.py "${SECOND_RUNS}" --server tts --e "${E_MS}" --k "${K_MS}" --delays 0:1000:50 \
        225:225:1 275:275:1 475:475:1 525:525:1 575:575:1 725:725:1 775:775:1 >data/prediction-e17.csv
    # Section 17: the same server with one line changed, and the same delays, for the figure.
    python3 bench/model.py "${SECOND_RUNS}" --server tts --full-rtt --e "${E_MS}" --k "${K_MS}" --delays 0:1000:50 \
        225:225:1 275:275:1 475:475:1 525:525:1 575:575:1 725:725:1 775:775:1 >data/prediction-e19.csv
    python3 bench/analyse.py --limits "${SECOND_RUNS}" --server tts --e "${E_MS}" --k "${K_MS}" >data/prediction-limits-3.csv
else
    echo "no ${SECOND_RUNS}: the predictions of e17 and e19 are not made" >&2
fi
