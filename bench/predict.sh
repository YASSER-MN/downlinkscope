#!/usr/bin/env bash
#
# predict.sh - write all the predictions again, from the measured times of the server.
#
# Usage: bench/predict.sh [FOLDER]
#   FOLDER  the runs of the campaign e0 (default: data/e0/runs)
#
# The files data/prediction-*.csv were published before the first run of E1 (see docs/spec/SPEC.md, section 7), the files of
# data/p-315/ before the first run of E5, E7, E9 to E15 and E20 (section 19), and those of data/p-311/ before the first run on the
# second computer after E6 (section 20). This script makes the same files: 'git diff data' then shows no difference. The file of E22
# (section 21) is not here: bench/tcp_link.py measures it.

set -euo pipefail
export LC_ALL=C

cd "$(dirname "${BASH_SOURCE[0]}")/.."

readonly SECOND_RUNS="data/e0-tts/runs"

# Median of data/validation and data/server-time: e0 has no order for RX2.
readonly P2_MS=1.604

# The set of predictions: the runs with the time p of the server and their options, and the folder of the files.
RUNS=("${1:-data/e0/runs}" --p2 "${P2_MS}")
OUT="data"

# model NAME OPTION...: the rates of one experiment for each delay
model() {
    python3 bench/model.py "${RUNS[@]}" "${@:2}" >"${OUT}/prediction-$1.csv"
}

# more NAME OPTION...: more lines of the same table, with another setting
more() {
    python3 bench/model.py "${RUNS[@]}" "${@:2}" | tail -n +2 >>"${OUT}/prediction-$1.csv"
}

# E11 and E14 have the same settings in all the sets.
two_gateways() {
    local pair
    model e11 --choice alone --delays 290:290:1
    for pair in 50,150 50,240 50,260 250,350 250,380 250,440 250,460 \
        290,330 290,400 290,430 290,440 290,455 290,480 290,500; do
        more e11 --choice slow --delays "${pair%,*}:${pair%,*}:1" --second-delay "${pair#*,}"
    done
    more e11 --choice random --delays 290:290:1 --second-delay 470
    more e11 --choice priority --delays 290:290:1 --second-delay 470
}

random_delay() {
    model e14 --jitter 40 --delays 300:300:1 343:343:1 400:400:1
    more e14 --jitter 0 --delays 343:343:1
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
two_gateways
model e12 --delays 100:100:1 --delay-down 510
more e12 --delays 305:305:1 --delay-down 305
more e12 --delays 510:510:1 --delay-down 100
model e13 --bridge gateway --delays 0:0:1 200:400:100 600:600:1 780:780:1 792:820:4
random_delay
python3 bench/load.py "${RUNS[@]}" --half-duplex --runs 200 >data/prediction-e15.csv
python3 bench/load.py "${RUNS[@]}" >data/prediction-load.csv
python3 bench/load.py "${RUNS[@]}" --curves >data/prediction-load-curves.csv
python3 bench/analyse.py --limits "${RUNS[@]}" >data/prediction-limits.csv
python3 bench/analyse.py --limits "${RUNS[@]}" --bridge gateway >data/prediction-limits-2.csv
# Section 15: the second server. All its times come from the campaign e0-tts.
if [[ -d ${SECOND_RUNS} ]]; then
    delays=(0:1000:50 225:225:1 275:275:1 475:475:1 525:525:1 575:575:1 725:725:1 775:775:1)
    python3 bench/model.py "${SECOND_RUNS}" --server tts --delays "${delays[@]}" >data/prediction-e17.csv
    # Section 17: the same server without the division by two, and the same delays, for the figure.
    python3 bench/model.py "${SECOND_RUNS}" --server tts --full-rtt --delays "${delays[@]}" >data/prediction-e19.csv
    python3 bench/analyse.py --limits "${SECOND_RUNS}" --server tts >data/prediction-limits-3.csv
else
    echo "no ${SECOND_RUNS}: the predictions of e17 and e19 are not made" >&2
fi
# Section 19: the server is faster since 26 December. The first 119 runs of E4 give its time p. The delays near the limits
# are those of bench/plan.py. E1 and E4 were measured before this set, so it has no line for them. E20 is E1 again.
if [[ -d data/e4/runs ]]; then
    RUNS=(data/e4/runs --until 2026-12-27T06:00:00Z)
    OUT="data/p-315"
    mkdir -p "${OUT}"
    model e20 --delays 312:328:2 404:416:2
    model e5 -m 32.5 --delays 306:332:2 402:418:2
    model e7 --rx-window 2 --delays 0:1000:100 802:828:2
    model e9 -R 5 --p-shift 4000 --delays 250:250:1 303:330:3 350:350:1 399:417:3 500:500:1
    model e10 --p-shift=-150 --delays 376:402:2 436:452:2
    two_gateways
    model e12 --delays 100:100:1 --delay-down 542
    more e12 --delays 321:321:1 --delay-down 321
    more e12 --delays 542:542:1 --delay-down 100
    model e13 --bridge gateway --delays 0:0:1 200:400:100 600:600:1 780:780:1 802:829:3
    random_delay
    python3 bench/load.py "${RUNS[@]}" --half-duplex --runs 200 >"${OUT}/prediction-e15.csv"
    python3 bench/analyse.py --limits "${RUNS[@]}" | sed -e '/^e4,/d' -e 's/^e1,/e20,/' >"${OUT}/prediction-limits.csv"
    python3 bench/analyse.py --limits "${RUNS[@]}" --bridge gateway >"${OUT}/prediction-limits-2.csv"
else
    echo "no data/e4/runs: the second set of predictions is not made" >&2
fi
# Section 20: the second computer. The runs of E6 give the time p of its server. E21 is E1 again near its limits, on this computer.
if [[ -d data/e6/runs ]]; then
    RUNS=(data/e6/runs)
    OUT="data/p-311"
    mkdir -p "${OUT}"
    model e21 --delays 312:328:2 404:416:2
    model e5 -m 32.5 --delays 306:332:2 402:418:2
    model e7 --rx-window 2 --delays 0:1000:100 802:828:2
    model e9 -R 5 --p-shift 4000 --delays 250:250:1 303:330:3 350:350:1 399:417:3 500:500:1
    model e10 --p-shift=-150 --delays 376:402:2 436:452:2
    two_gateways
    model e12 --delays 100:100:1 --delay-down 546
    more e12 --delays 323:323:1 --delay-down 323
    more e12 --delays 546:546:1 --delay-down 100
    model e13 --bridge gateway --delays 0:0:1 200:400:100 600:600:1 780:780:1 802:829:3
    random_delay
    python3 bench/load.py "${RUNS[@]}" --half-duplex --runs 200 >"${OUT}/prediction-e15.csv"
    python3 bench/analyse.py --limits "${RUNS[@]}" | sed -e '/^e4,/d' -e 's/^e1,/e21,/' >"${OUT}/prediction-limits.csv"
    python3 bench/analyse.py --limits "${RUNS[@]}" --bridge gateway >"${OUT}/prediction-limits-2.csv"
else
    echo "no data/e6/runs: the third set of predictions is not made" >&2
fi
