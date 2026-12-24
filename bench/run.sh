#!/usr/bin/env bash
#
# run.sh - run one scenario on the bench and store the evidence.
#
# Usage: bench/run.sh SCENARIO [UPLINKS]
#   smoke     10 confirmed uplinks at 0 ms, then 10 at 380 ms, with captures
#   validate  7 runs of UPLINKS uplinks (default 200) with delays from 0 to
#             500 ms and losses of 0 and 10 %. bench/validate.py compares the
#             tool with the log of the gateway and with the events of ChirpStack
#
#        bench/run.sh compare FOLDER
#             only compare a folder of validate again: validation.csv, then
#             prediction.csv (bench/model.py). It needs no network
#        bench/run.sh store FOLDER
#             copy the measured values, without the captures, to data/
#
# Before: 'netns.sh up', 'bench.sh up', 'provision.py --devices 8', and 'make'
# for validate.
# Result: results/<UTC time>-<scenario>/ with the capture, the logs and the
# environment of each run.

set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/.."

readonly PYTHON="bench/.venv/bin/python"
readonly TOOL="build/downlinkscope"
# Parameters of the tool: m of sx1302_hal, and R of the device profile.
readonly LEAD_TIME_MS=42.5
readonly RX1_DELAY_S=1
# The root-owned copy needs no password (see bench/README.md).
if [[ -x /usr/local/sbin/dls-netns ]]; then
    NETNS=(sudo -n /usr/local/sbin/dls-netns)
else
    NETNS=(sudo "${PWD}/bench/netns.sh")
fi

die() {
    echo "run.sh: error: $*" >&2
    exit 1
}

# print_env DELAY COUNT GAP
print_env() {
    jq -n --arg commit "$(git rev-parse HEAD)" --arg date "$(date -u +%FT%TZ)" \
        --arg kernel "$(uname -r)" --arg load "$(cut -d' ' -f1-3 /proc/loadavg)" \
        --argjson delay_ms "$1" --argjson count "$2" --argjson gap_s "$3" \
        '{commit: $commit, date: $date, kernel: $kernel, load_average: $load,
          delay_ms: $delay_ms, uplinks: $count, gap_s: $gap_s}'
}

# measure DIR DELAY COUNT GAP
measure() {
    local base="$1/d$2" seconds
    # Start of the gateway, uplinks, last receive windows, reserve.
    seconds="$(awk -v n="$3" -v g="$4" 'BEGIN { printf "%d", 6 + n * g + 4 + 2 }')"
    "${NETNS[@]}" set --delay "$2"
    print_env "$2" "$3" "$4" >"${base}.json"
    "${NETNS[@]}" capture "${PWD}/${base}.pcap" "${seconds}" &
    local capture=$!
    sleep 1
    "${NETNS[@]}" exec "${PWD}/${PYTHON}" "${PWD}/bench/refsim.py" \
        --count "$3" --gap "$4" --log "${PWD}/${base}.csv"
    wait "${capture}"
}

# print_validation_env DELAY LOSS COUNT GAP DRAIN ROUND_TRIP
# ROUND_TRIP: the four numbers of ping, "min/avg/max/mdev"
print_validation_env() {
    local modified=false
    git diff --quiet HEAD || modified=true
    print_env "$1" "$3" "$4" | jq --argjson loss_pct "$2" --argjson drain_s "$5" --arg rtt "$6" \
        --argjson m "${LEAD_TIME_MS}" --argjson r "${RX1_DELAY_S}" --argjson modified "${modified}" \
        --arg tool "$("${TOOL}" --version)" --arg images "$(bench/bench.sh versions)" \
        '. + {modified: $modified, loss_pct: $loss_pct, drain_s: $drain_s,
              round_trip_ms: ($rtt | split("/") | map(tonumber)
                              | {min: .[0], avg: .[1], max: .[2], mdev: .[3]}),
              lead_time_ms: $m, rx1_delay_s: $r, tool: $tool, images: ($images | split("\n"))}'
}

# validate_run DIR DELAY LOSS COUNT GAP [NAME]
validate_run() {
    local base="$1/${6:-d$2-l$3}" drain seconds verified round_trip
    echo "--- delay $2 ms, loss $3 %, $4 uplinks, one each $5 s"
    # After the last uplink: the last window, the longest exchange, 1 s.
    drain="$(awk -v r="${RX1_DELAY_S}" -v d="$2" 'BEGIN { print r + 1 + 4 * d / 1000 + 1 }')"
    # Wait below, PULL_DATA up to 10 times, uplinks, drain, last PULL_ACK, reserve.
    seconds="$(awk -v n="$4" -v g="$5" -v w="${drain}" 'BEGIN { printf "%d", 2 + 10 + n * g + 2 * w + 8 }')"

    # The round trip is measured without loss. A wrong delay stops the script.
    "${NETNS[@]}" set --delay "$2" --loss 0
    verified="$("${NETNS[@]}" verify)" || die "the delay of the network is wrong: ${verified}"
    echo "${verified}"
    round_trip="$(sed -n 's/^rtt [^=]*= \([0-9./]*\) ms.*/\1/p' <<<"${verified}")"
    "${NETNS[@]}" set --loss "$3"
    print_validation_env "$2" "$3" "$4" "$5" "${drain}" "${round_trip}" >"${base}.json"

    bench/bench.sh events "${base}.events.txt" "${seconds}" &
    local events=$!
    "${NETNS[@]}" capture "${PWD}/${base}.pcap" "${seconds}" &
    local capture=$!
    sleep 2
    "${NETNS[@]}" exec "${PWD}/${PYTHON}" "${PWD}/bench/refsim.py" \
        --count "$4" --gap "$5" --drain "${drain}" \
        --log "${PWD}/${base}.gateway.csv" --packets "${PWD}/${base}.packets.csv"
    wait "${capture}"
    wait "${events}"
    "${TOOL}" -r "${base}.pcap" -o "${base}.tool.csv" -s \
        -m "${LEAD_TIME_MS}" -R "${RX1_DELAY_S}" >"${base}.summary.txt"
}

# scenario_validate DIR COUNT
scenario_validate() {
    [[ -x ${TOOL} ]] || die "no ${TOOL}: run 'make' first"
    trap '"${NETNS[@]}" set --delay 0 --loss 0' EXIT
    # 306 and 402 ms are near the limits of RX1 and of RX2: two classes in one run.
    # With a gap of 0.7 s, orders meet a busy radio.
    validate_run "$1" 0 0 "$2" 1.2
    validate_run "$1" 306 0 "$2" 0.7
    validate_run "$1" 360 0 "$2" 0.7
    validate_run "$1" 402 0 "$2" 0.7
    validate_run "$1" 500 0 "$2" 0.7
    validate_run "$1" 100 10 "$2" 0.7
    validate_run "$1" 360 10 "$2" 0.7
}

# Why does the time p of the server change? The settings go forward and then back,
# so a slow change with the time, the gap and the delay have different effects.
# scenario_server_time DIR
scenario_server_time() {
    [[ -x ${TOOL} ]] || die "no ${TOOL}: run 'make' first"
    trap '"${NETNS[@]}" set --delay 0 --loss 0' EXIT
    validate_run "$1" 0 0 100 1.2 1-d0-g1.2
    validate_run "$1" 0 0 100 0.7 2-d0-g0.7
    validate_run "$1" 402 0 100 0.7 3-d402-g0.7
    validate_run "$1" 402 0 100 1.2 4-d402-g1.2
    validate_run "$1" 0 0 100 0.7 5-d0-g0.7
    validate_run "$1" 0 0 100 1.2 6-d0-g1.2
}

# store DIR: copy the measured values, without the captures, to data/
store() {
    case "$1" in
    *-validate | *-validate/)
        mkdir -p data/validation
        cp -- "$1"/validation.csv "$1"/*.json "$1"/*.tool.csv "$1"/*.gateway.csv data/validation/
        cp -- "$1"/prediction.csv data/prediction-e1.csv
        ;;
    *-server-time | *-server-time/)
        mkdir -p data/server-time
        cp -- "$1"/validation.csv "$1"/*.json "$1"/*.tool.csv data/server-time/
        ;;
    *) die "not a folder of validate or server-time: $1" ;;
    esac
}

# value_of FILE RUN COLUMN: one value of validation.csv
value_of() {
    awk -F, -v run="$2" -v name="$3" '
        NR == 1 { for (i = 1; i <= NF; i++) if ($i == name) column = i }
        $1 == run { print $column }' "$1"
}

# compare DIR: exit code 1 if the tool and another source are different
compare() {
    local round_trip p2
    python3 bench/validate.py "$1"
    # p at 0 ms, and p2 from the run where each uplink has two orders.
    round_trip="$(value_of "$1/validation.csv" d0-l0 round_trip_ms)"
    p2="$(value_of "$1/validation.csv" d360-l0 p2_50_ms)"
    echo "prediction: round trip ${round_trip} ms, p2 ${p2} ms"
    python3 bench/model.py --p "$1/d0-l0.tool.csv" --round-trip "${round_trip}" --p2 "${p2}" \
        -m "${LEAD_TIME_MS}" -R "${RX1_DELAY_S}" \
        --delays 0:1000:50 290:320:2 390:415:1 >"$1/prediction.csv"
}

main() {
    [[ $# -eq 1 || ($# -eq 2 && $1 =~ ^(validate|compare|store)$) ]] || {
        sed -n '3,21p' "$0" | sed 's/^# \{0,1\}//'
        exit 2
    }
    if [[ $1 == compare || $1 == store ]]; then
        [[ -d ${2:-} ]] || die "usage: $1 FOLDER"
        "$1" "$2"
        return
    fi
    local count="${2:-200}"
    [[ ${count} =~ ^[1-9][0-9]{0,3}$ ]] || die "UPLINKS must be a number from 1 to 9999"
    command -v jq >/dev/null || die "jq is not installed"
    [[ -x ${PYTHON} ]] || die "no Python environment in bench/.venv (see bench/README.md)"
    local dir
    dir="results/$(date -u +%Y%m%dT%H%M%SZ)-$1"
    case "$1" in
    smoke)
        mkdir -p "${dir}"
        measure "${dir}" 0 10 1.2
        measure "${dir}" 380 10 1.2
        "${NETNS[@]}" set --delay 0
        ;;
    validate)
        mkdir -p "${dir}"
        scenario_validate "${dir}" "${count}"
        compare "${dir}"
        ;;
    server-time)
        mkdir -p "${dir}"
        scenario_server_time "${dir}"
        python3 bench/validate.py "${dir}"
        ;;
    *) die "unknown scenario: $1" ;;
    esac
    echo "results in ${dir}"
}

main "$@"
