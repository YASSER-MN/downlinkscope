#!/usr/bin/env bash
#
# run.sh - run one scenario on the bench and store the evidence.
#
# Usage: bench/run.sh SCENARIO [UPLINKS]
#   smoke     10 confirmed uplinks at 0 ms, then 10 at 380 ms, with captures
#   validate  7 runs of UPLINKS uplinks (default 200) with delays from 0 to
#             500 ms and losses of 0 and 10 %. bench/validate.py compares the
#             tool with the log of the gateway and with the events of ChirpStack
#   live      100 uplinks at 306 ms. The tool itself captures, and its output is
#             compared with the output for the file that it writes (T8, T14)
#   refused   5 uplinks at 500 ms and 5 at 412 ms: the gateway refuses the two orders. PASS if
#             ChirpStack gives the application one error event for each uplink (F6)
#   diagnose  four real cases of bench/diagnose.py on the gateway: a good link, a slow one, a
#             closed port and a name that does not exist. PASS if each exit code and each
#             conclusion are the expected ones. It needs the server, and no device
#   server-load  9 runs of 50 uplinks at 0 ms on a quiet computer, with a busy processor or with a
#             busy disk (bench/background.py): does the time p of the server change? 13 minutes
#
#        bench/run.sh campaign NAME [MAX_RUNS]
#             measure the runs of bench/campaigns/NAME.csv that are not finished,
#             MAX_RUNS at the most (bench/campaign.py). Results: results/NAME/
#        bench/run.sh wrong-setting
#             test of the check: the server only uses RX2, and the run needs both
#             windows. PASS if the campaign refuses the run
#        bench/run.sh compare FOLDER
#             only compare a folder of validate again. It needs no network
#        bench/run.sh store FOLDER
#             copy the measured values to data/. With the captures for validate
#             and live, without them for the others. For diagnose: the texts
#        bench/run.sh predict FILE FOLDER... [OPTION...]
#             write the prediction from the runs in the folders (bench/model.py)
#        bench/run.sh server-log FILE SINCE
#             save the log of ChirpStack since a time (2026-12-24T21:30:00Z)
#        bench/run.sh steps FILE [--from TIME] [--to TIME] [--csv FILE]
#             time of each step of the server, from this log (bench/steps.py)
#        bench/run.sh steps --compare FOLDER
#             compare p of the tool with these steps, for a stored campaign
#
# Before: 'netns.sh up', 'bench.sh up', 'provision.py --devices 8', 'make' and
# 'make bench-lib'.
# Result: results/<UTC time>-<scenario>/ with the capture, the logs and the
# environment of each run.

set -euo pipefail
# In French, awk writes 3,4 and reads 2.2 as 2: each script of the bench uses the language C.
export LC_ALL=C

cd "$(dirname "${BASH_SOURCE[0]}")/.."

readonly PYTHON="bench/.venv/bin/python"
readonly TOOL="build/downlinkscope"
# Parameters of the tool and of the gateway: m of sx1302_hal, and R of the device profile. The
# function one changes them for a run of a campaign.
LEAD_TIME_MS=42.5
RX1_DELAY_S=1
# Times of the uplinks: --count and --gap, or --duration and --seed. Empty: --count and --gap.
RANDOM_TIMES=()
SETTINGS="{}"
# Options of a run with several gateways or another link, from SETTINGS. Empty for the other runs.
LINK=()    # netns.sh: the delays that are not --delay
JITTER=()  # netns.sh: only after the measurement of the round trip, which needs constant delays
GATEWAY=() # refsim.py
# bench.sh: ChirpStack. tts.sh: The Things Stack, which has no events here.
SERVER_SCRIPT="bench/bench.sh"
readonly SECOND_DEVICES="${PWD}/bench/tts/devices.csv"
# The Gateway Bridge on the gateway: the copy of bench.sh up, and its configuration.
readonly BRIDGE_PROGRAM="build/chirpstack-gateway-bridge"
readonly BRIDGE_CONFIG="bench/chirpstack/bridge-on-gateway.toml"
BRIDGE_ON_GATEWAY=false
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

# The tool and the queue of the gateway must come from the current source.
require_build() {
    make -q all bench-lib >/dev/null 2>&1 || die "the build is old or missing: run 'make' and 'make bench-lib' first"
}

# print_env DELAY COUNT GAP
print_env() {
    jq -n --arg commit "$(git rev-parse HEAD)" --arg date "$(date -u +%FT%TZ)" \
        --arg kernel "$(uname -r)" --arg load "$(cut -d' ' -f1-3 /proc/loadavg)" \
        --argjson delay_ms "$1" --argjson count "$2" --argjson gap_s "$3" \
        '{commit: $commit, date: $date, kernel: $kernel, load_average: $load,
          delay_ms: $delay_ms, uplinks: $count, gap_s: $gap_s}'
}

# literal TEXT: a regular expression for exactly this text. The path of this folder can have a + or a bracket.
literal() {
    printf '%s\n' "$1" | sed 's/[][\.*^$+?(){}|]/\\&/g'
}

# stop_program PID COMMAND: stop a program in a namespace, 10 s at the most. It has no root rights, so this user can stop
# it. PID is the process of sudo, which starts the program a moment later: so the search is repeated until it finds it.
# COMMAND: the start of its command line.
stop_program() {
    local pattern is_found=false end=$((SECONDS + 10))
    pattern="^$(literal "$2")"
    while [[ -d /proc/$1 ]]; do # not 'kill -0': sudo belongs to root, so it always fails
        if ((SECONDS >= end)); then
            echo "run.sh: warning: this program did not stop: $2" >&2
            return 0
        fi
        ${is_found} || ! pkill -TERM -u "$(id -u)" -f "${pattern}" || is_found=true
        sleep 0.1
    done
    wait "$1" || true
}

# measure DIR DELAY COUNT GAP
measure() {
    local base="$1/d$2" seconds
    # Start of the gateway, uplinks, last receive windows, reserve.
    seconds="$(awk -v n="$3" -v g="$4" 'BEGIN { printf "%d", 6 + n * g + 4 + 2 }')"
    "${NETNS[@]}" set --delay "$2"
    print_env "$2" "$3" "$4" >"${base}.json"
    CAPTURE_FILE="${PWD}/${base}.pcap"
    "${NETNS[@]}" capture "${CAPTURE_FILE}" "${seconds}" &
    local capture=$!
    sleep 1
    "${NETNS[@]}" exec "${PWD}/${PYTHON}" "${PWD}/bench/refsim.py" \
        --count "$3" --gap "$4" --log "${PWD}/${base}.csv" --queue-log "${PWD}/${base}.gateway.log"
    wait "${capture}"
}

# Only the code counts: the journal can change during a campaign.
code_is_committed() {
    git diff --quiet HEAD -- bench src include third_party Makefile
}

# print_validation_env DELAY LOSS COUNT GAP DRAIN ROUND_TRIP [SECOND_ROUND_TRIP]
# ROUND_TRIP: the four numbers of ping, "min/avg/max/mdev"
print_validation_env() {
    local modified=false
    code_is_committed || modified=true
    print_env "$1" "$3" "$4" | jq --argjson loss_pct "$2" --argjson drain_s "$5" --arg rtt "$6" --arg second "${7:-}" \
        --argjson m "${LEAD_TIME_MS}" --argjson r "${RX1_DELAY_S}" --argjson modified "${modified}" \
        --argjson settings "${SETTINGS}" --arg tool "$("${TOOL}" --version)" --arg images "$("${SERVER_SCRIPT}" versions)" \
        'def times: split("/") | map(tonumber) | {min: .[0], avg: .[1], max: .[2], mdev: .[3]};
         . + {modified: $modified, loss_pct: $loss_pct, drain_s: $drain_s, round_trip_ms: ($rtt | times),
              lead_time_ms: $m, rx1_delay_s: $r, tool: $tool, images: ($images | split("\n"))} + $settings
           + if $second == "" then {} else {second_round_trip_ms: ($second | times)} end'
}

CAPTURE_FILE=""
SECOND_CAPTURE_FILE=""
EVENTS_PID=""
LOG_EVENTS_PID="" # the client of the scenario refused, for all its runs
RELAY_PID=""
BRIDGE_PID=""
DNS_PID=""
# The program that captures: tcpdump, or the tool itself in the scenario live.
LISTENER="tcpdump"

# Stop the capture and the events of the current run, if they still work. Only the
# program with this file: it has no root rights, so this user can stop it.
stop_listeners() {
    local file
    for file in "${CAPTURE_FILE}" "${SECOND_CAPTURE_FILE}"; do
        [[ -z ${file} ]] || pkill -INT -u "$(id -u)" -f "^$(literal "${LISTENER}") .*$(literal "${file}")" || true
    done
    # The client has its own process group, because docker is a child of bench.sh.
    [[ -z ${EVENTS_PID} ]] || kill -- "-${EVENTS_PID}" 2>/dev/null || true
    CAPTURE_FILE=""
    SECOND_CAPTURE_FILE=""
    EVENTS_PID=""
}

# start_bridge BASE: the bridge in the namespace of the gateway. Its connection to the broker crosses the slow
# link. A new process for each run, so that a run does not depend on the one before.
start_bridge() {
    [[ -x ${BRIDGE_PROGRAM} ]] || die "no ${BRIDGE_PROGRAM}: run 'bench/bench.sh up'"
    python3 bench/relay.py --listen 10.10.2.2:21883 --connect 10.10.3.11:1883 >"$1.relay.log" 2>&1 &
    RELAY_PID=$!
    local i
    for i in {1..50}; do
        [[ ! -s $1.relay.log ]] || break
        sleep 0.1
    done
    [[ $(cat "$1.relay.log") == "relay: "* ]] || die "the relay is not ready after $((i / 10)) s: $(cat "$1.relay.log")"
    "${NETNS[@]}" exec "${PWD}/${BRIDGE_PROGRAM}" -c "${PWD}/${BRIDGE_CONFIG}" >"$1.bridge.log" 2>&1 &
    BRIDGE_PID=$!
}

stop_bridge() {
    [[ -z ${BRIDGE_PID} ]] || stop_program "${BRIDGE_PID}" "${PWD}/${BRIDGE_PROGRAM} -c ${PWD}/${BRIDGE_CONFIG}"
    [[ -z ${RELAY_PID} ]] || kill "${RELAY_PID}" 2>/dev/null || true
    BRIDGE_PID=""
    RELAY_PID=""
}

# The DNS server of the scenario diagnose, on the address of gw0. The port 53 would need root rights.
readonly DNS_ADDRESS="10.10.1.2:5353"

# start_dns LOG
start_dns() {
    "${NETNS[@]}" exec "${PWD}/${PYTHON}" "${PWD}/bench/small_dns.py" "${DNS_ADDRESS}" chirpstack.bench=10.10.2.2 >"$1" 2>&1 &
    DNS_PID=$!
    local i
    for i in {1..50}; do
        [[ ! -s $1 ]] || break
        sleep 0.1
    done
    [[ $(cat "$1") == "small_dns: "* ]] || die "the DNS server is not ready after $((i / 10)) s: $(cat "$1")"
}

stop_dns() {
    [[ -n ${DNS_PID} ]] || return 0
    stop_program "${DNS_PID}" "${PWD}/${PYTHON} ${PWD}/bench/small_dns.py ${DNS_ADDRESS}"
    DNS_PID=""
}

# The program of the background of the scenario server-load. Empty: a quiet computer.
BACKGROUND_PID=""

# start_background KIND LOG: quiet, processor or disk
start_background() {
    [[ $1 != quiet ]] || return 0
    local target=() i
    [[ $1 != disk ]] || target=(build/background.tmp)
    python3 bench/background.py "$1" "${target[@]}" >"$2" 2>&1 &
    BACKGROUND_PID=$!
    for i in {1..50}; do
        [[ ! -s $2 ]] || break
        sleep 0.1
    done
    [[ $(cat "$2") == "background: $1" ]] || die "the program of the background is not ready after $((i / 10)) s: $(cat "$2")"
}

stop_background() {
    [[ -n ${BACKGROUND_PID} ]] || return 0
    kill "${BACKGROUND_PID}" 2>/dev/null || true
    wait "${BACKGROUND_PID}" || true
    BACKGROUND_PID=""
}

# For the end of the script, also after an error.
leave_network() {
    # After SIGTERM to this script only, the simulated gateway still works.
    pkill -TERM -u "$(id -u)" -f "^$(literal "${PWD}/${PYTHON} ${PWD}/bench/refsim.py") " || true
    [[ -z ${LOG_EVENTS_PID} ]] || kill -- "-${LOG_EVENTS_PID}" 2>/dev/null || true
    stop_background
    stop_listeners
    stop_bridge
    stop_dns
    "${NETNS[@]}" set --delay 0 --loss 0
}

# wait_for_events FILE: until the client of the events has its first line, 10 s at the most. With a
# fixed wait of 2 s, one of 231 attempts of e1 lost the first order. The second server has no client.
wait_for_events() {
    [[ -n ${EVENTS_PID} ]] || return 0
    local i
    for i in {1..100}; do
        [[ ! -s $1 ]] || return 0
        kill -0 "${EVENTS_PID}" 2>/dev/null || die "the client of the events stopped at its start"
        sleep 0.1
    done
    die "the client of the events is not ready after $((i / 10)) s"
}

# capture_live BASE SECONDS: the tool captures, and writes its CSV file and its indicators at the end.
capture_live() {
    "${NETNS[@]}" live timeout --signal=INT "$2" "${LISTENER}" -i gw0 -w "${CAPTURE_FILE}" \
        -o "${PWD}/$1.live.csv" -s -m "${LEAD_TIME_MS}" -R "${RX1_DELAY_S}" \
        >"$1.live.summary.txt" 2>"$1.live.last.txt"
}

# compare_live BASE: the live output and the output for the file of -w
compare_live() {
    cat "$1.live.last.txt"
    [[ $(cat "$1.live.last.txt") == *"; 0 dropped by the kernel" ]] || die "live: packets are lost"
    cmp "$1.live.csv" "$1.tool.csv" || die "live: the two CSV files are different"
    cmp "$1.live.summary.txt" "$1.summary.txt" || die "live: the two texts are different"
    echo "live: the CSV file and the indicators are equal to those of the capture file: PASS"
}

# drain_s R DELAY [DOWN SECOND JITTER]: seconds from the last uplink to the end. The last window, then the longest
# exchange (the order for RX2 arrives 4 d + p after its uplink), and 1 s. DOWN: the delay of the other direction.
# SECOND: the delay of the second gateway. JITTER: the sum of four random delays has a standard deviation of 2 J, and
# the reserve is four times this value. An empty text: the run does not have it.
drain_s() {
    awk -v r="$1" -v d="$2" -v down="${3:-$2}" -v second="${4:-0}" -v jitter="${5:-0}" 'BEGIN {
        slowest = 2 * (d + down)
        if (4 * second > slowest) slowest = 4 * second
        print r + 1 + (slowest + 8 * jitter) / 1000 + 1 }'
}

# pause_s DELAY LOSS: seconds from the first answer of the bridge on the gateway to the first uplink. The bridge answers PULL_DATA
# when it is connected. Then its subscription crosses the link, and the server can send an order. Three round trips are
# enough for the connection and the subscription. With losses, TCP can send a part of them again: 15 s more.
pause_s() {
    awk -v d="$1" -v q="$2" 'BEGIN { print 6 * d / 1000 + 1 + (q > 0 ? 15 : 0) }'
}

# setting NAME: one value of SETTINGS, or an empty text
setting() {
    jq -r --arg name "$1" '.[$name] | values' <<<"${SETTINGS}"
}

# read_settings SETTINGS: the parameters and the options of a run of a campaign
read_settings() {
    SETTINGS="$1"
    LEAD_TIME_MS="$(setting lead_time_ms)"
    RX1_DELAY_S="$(setting rx1_delay_s)"
    local text
    text="$(setting bridge)"
    [[ ${text} =~ ^(gateway)?$ ]] || die "unknown place of the bridge: ${text}"
    [[ -z ${text} || -z $(setting second_delay_ms) ]] || die "the bridge on the gateway: only with one gateway"
    [[ -z ${text} ]] || BRIDGE_ON_GATEWAY=true
    text="$(setting server)"
    [[ ${text} =~ ^(tts|tts-full-rtt)?$ ]] || die "unknown server: ${text}"
    if [[ -n ${text} ]]; then
        [[ $(setting gateway_eui) =~ ^[0-9a-f]{16}$ ]] || die "the second server needs the EUI of a new gateway"
        [[ -z $(setting second_delay_ms)$(setting bridge) ]] || die "the second server: only with one gateway and without a bridge"
        SERVER_SCRIPT="bench/tts.sh"
    fi
    text="$(jq -r 'if .duration_s then "\(.duration_s) \(.seed)" else "" end' <<<"$1")"
    read -r -a RANDOM_TIMES <<<"${text}"
    text="$(jq -r '[(.delay_down_ms | values | "--delay-down \(.)"), (.second_delay_ms | values | "--second-delay \(.)")]
                   | join(" ")' <<<"$1")"
    read -r -a LINK <<<"${text}"
    text="$(jq -r '.jitter_ms | values | "--jitter \(.)"' <<<"$1")"
    read -r -a JITTER <<<"${text}"
    text="$(jq -r '[(.second_delay_ms | values | "--second-gateway d15c000000000002"), (.signal | values | "--signal=\(.)"),
                    (.half_duplex | values | "--half-duplex"), (.stat | values | "--stat"),
                    (.repeat | values | "--repeat \(.)"), (.repeat_after_s | values | "--repeat-after \(.)"),
                    (.first_f_cnt | values | "--first-fcnt \(.)"),
                    (.bridge | values | "--server 10.10.1.2"), (.gateway_eui | values | "--gateway-eui \(.)")]
                   | join(" ")' <<<"$1")"
    read -r -a GATEWAY <<<"${text}"
    [[ ${SERVER_SCRIPT} == bench/bench.sh ]] || GATEWAY=(--devices-file "${SECOND_DEVICES}" "${GATEWAY[@]}")
}

# print_options SETTINGS: for the tests
print_options() {
    read_settings "$1"
    echo "link: ${LINK[*]}"
    echo "jitter: ${JITTER[*]}"
    echo "gateway: ${GATEWAY[*]}"
}

# validate_run DIR DELAY LOSS COUNT GAP [NAME] [DEVICES]
validate_run() {
    local base="$1/${6:-d$2-l$3}" drain seconds verified round_trips links=1 pause interface=() second=""
    echo "--- delay $2 ms, loss $3 %, $4 uplinks, one each $5 s"
    local traffic=(--count "$4" --gap "$5") sending
    sending="$(awk -v n="$4" -v g="$5" 'BEGIN { print n * g }')"
    if [[ ${#RANDOM_TIMES[@]} -gt 0 ]]; then
        traffic=(--duration "${RANDOM_TIMES[0]}" --seed "${RANDOM_TIMES[1]}")
        sending="${RANDOM_TIMES[0]}"
    fi
    if ${BRIDGE_ON_GATEWAY}; then
        pause="$(pause_s "$2" "$3")"
        traffic+=(--pause "${pause}")
        sending="$(awk -v t="${sending}" -v p="${pause}" 'BEGIN { print t + p }')"
        interface=(lo)
    fi
    sending="$(jq -r --argjson t "${sending}" '$t + (.repeat // 0) * (.repeat_after_s // 0)' <<<"${SETTINGS}")"
    drain="$(drain_s "${RX1_DELAY_S}" "$2" "$(setting delay_down_ms)" "$(setting second_delay_ms)" "$(setting jitter_ms)")"
    # A segment of TCP that is lost two or three times in a row: its order arrives late, and it must still be in the capture.
    ! ${BRIDGE_ON_GATEWAY} || drain="$(awk -v w="${drain}" -v q="$3" 'BEGIN { print w + (q > 0 ? 10 : 0) }')"
    # Wait below, PULL_DATA up to 10 times, uplinks, drain, last PULL_ACK, reserve.
    seconds="$(awk -v t="${sending}" -v w="${drain}" 'BEGIN { printf "%d", 2 + 10 + t + 2 * w + 8 }')"

    # The round trip is measured without loss. A wrong delay stops the script.
    "${NETNS[@]}" set --delay "$2" --loss 0 "${LINK[@]}"
    verified="$("${NETNS[@]}" verify)" || die "the delay of the network is wrong: ${verified}"
    echo "${verified}"
    mapfile -t round_trips < <(sed -n 's/^rtt [^=]*= \([0-9./]*\) ms.*/\1/p' <<<"${verified}")
    [[ -z $(setting second_delay_ms) ]] || links=2
    [[ ${#round_trips[@]} -eq ${links} ]] || die "${#round_trips[@]} measured round trips, expected ${links}"
    # The options of LINK and JITTER are not kept by the network: without them, it goes back to one constant delay.
    "${NETNS[@]}" set --loss "$3" "${LINK[@]}" "${JITTER[@]}"
    print_validation_env "$2" "$3" "$4" "$5" "${drain}" "${round_trips[@]}" >"${base}.json"

    if [[ ${SERVER_SCRIPT} == bench/bench.sh ]]; then
        setsid bench/bench.sh events "${base}.events.txt" "$((seconds + 10))" &
        EVENTS_PID=$!
    fi
    wait_for_events "${base}.events.txt"
    CAPTURE_FILE="${PWD}/${base}.pcap"
    if ${BRIDGE_ON_GATEWAY}; then
        # This capture must stay empty: the bridge of the container must not take part (validate.py).
        SECOND_CAPTURE_FILE="${PWD}/${base}.gw0.cap"
        "${NETNS[@]}" capture "${SECOND_CAPTURE_FILE}" "${seconds}" &
        second=$!
        start_bridge "${base}"
    fi
    if [[ ${LISTENER} == tcpdump ]]; then
        "${NETNS[@]}" capture "${CAPTURE_FILE}" "${seconds}" "${interface[@]}" &
    else
        capture_live "${base}" "${seconds}" &
    fi
    local capture=$! events="${EVENTS_PID}"
    sleep 2
    "${NETNS[@]}" exec "${PWD}/${PYTHON}" "${PWD}/bench/refsim.py" \
        "${traffic[@]}" "${GATEWAY[@]}" --drain "${drain}" --devices "${7:-8}" --rx1-delay "${RX1_DELAY_S}" \
        --min-lead-us "$(awk -v m="${LEAD_TIME_MS}" 'BEGIN { print m * 1000 }')" \
        --log "${PWD}/${base}.gateway.csv" --packets "${PWD}/${base}.packets.csv" \
        --queue-log "${PWD}/${base}.gateway.log"
    [[ -z ${events} ]] || kill -0 "${events}" 2>/dev/null || die "the client of the events stopped before the gateway"
    # tcpdump can keep a datagram for 1 s before it writes it. With a wait of 0.5 s, 9
    # of 29 attempts at 0 ms lost the last two. If the stop fails, the capture ends alone.
    sleep 1.5
    stop_listeners
    stop_bridge
    wait "${capture}"
    [[ -z ${second} ]] || wait "${second}"
    [[ -z ${events} ]] || wait "${events}" || true
    "${TOOL}" -r "${base}.pcap" -o "${base}.tool.csv" -s \
        -m "${LEAD_TIME_MS}" -R "${RX1_DELAY_S}" >"${base}.summary.txt"
}

# scenario_validate DIR COUNT
scenario_validate() {
    require_build
    trap leave_network EXIT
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

# scenario_live DIR: 306 ms is near the limit of RX1, so the run has two classes.
scenario_live() {
    require_build
    trap leave_network EXIT
    LISTENER="${PWD}/${TOOL}"
    validate_run "$1" 306 0 100 0.7
    compare_live "$1/d306-l0"
}

# scenario_refused DIR: at 412 ms, the two refusals of an uplink have different texts in most cases (data/e1/causes.csv).
scenario_refused() {
    require_build
    trap leave_network EXIT
    local log="$1/application-log.txt" events answers
    setsid bench/bench.sh events "${log}" 130 'application/+/device/+/event/log' &
    LOG_EVENTS_PID=$!
    EVENTS_PID="${LOG_EVENTS_PID}" # validate_run replaces it
    wait_for_events "${log}"
    validate_run "$1" 500 0 5 2.2
    validate_run "$1" 412 0 5 2.2
    wait "${LOG_EVENTS_PID}"
    LOG_EVENTS_PID=""
    events="$(sed -n 's/^[^ ]* application[^ ]* //p' "${log}" | tr a-f A-F | basenc --base16 -d |
        jq -r '"\(.level) \(.code) \(.description)"')"
    echo "answers of the gateway for RX1 and RX2:"
    tail -q -n +2 "$1/d500-l0.tool.csv" "$1/d412-l0.tool.csv" | cut -d, -f14,17
    echo "events of the application:"
    echo "${events}"
    answers="$(tail -q -n +2 "$1/d500-l0.tool.csv" "$1/d412-l0.tool.csv" | cut -d, -f17 | sed 's/^/ERROR DOWNLINK_GATEWAY /')"
    [[ ${events} == "${answers}" ]] || die "refused: the events are not the answers for RX2"
    echo "refused: one error event for each uplink, with the answer for RX2: PASS"
}

WRONG_CASES=()

# diagnose_case DIR NAME DELAY CODE TEXT ARGUMENT...: one call of diagnose.py on the gateway, with the expected exit
# code and a part of the expected conclusion. A wrong case does not stop the others.
diagnose_case() {
    local file="$1/$2.txt" code=0
    "${NETNS[@]}" set --delay "$3" --loss 0
    "${NETNS[@]}" exec "${PWD}/${PYTHON}" "${PWD}/bench/diagnose.py" "${@:6}" >"${file}" 2>&1 || code=$?
    echo "--- $2: delay $3 ms, diagnose.py ${*:6}"
    cat "${file}"
    echo "exit code ${code}, expected $4"
    echo "$2,$3,${*:6},$4,${code}" >>"$1/cases.csv"
    [[ ${code} -eq $4 && $(cat "${file}") == *"$5"* ]] || WRONG_CASES+=("$2")
}

# scenario_diagnose DIR: with 380 ms, the round trip of 760 ms is between the limits of RX1 and of RX2 (616.5 and 808.25 ms).
scenario_diagnose() {
    trap leave_network EXIT
    print_env 0 0 0 | jq 'del(.delay_ms, .uplinks, .gap_s)' >"$1/environment.json"
    echo "case,delay_ms,arguments,expected_code,exit_code" >"$1/cases.csv"
    diagnose_case "$1" 1-good 0 0 "in time for RX1" 10.10.2.2
    diagnose_case "$1" 2-only-rx2 380 0 "only for RX2" 10.10.2.2
    diagnose_case "$1" 3-closed-port 0 5 "UDP port 1701" 10.10.2.2 --port 1701
    start_dns "$1/dns.log"
    diagnose_case "$1" 4-unknown-name 0 3 "NXDOMAIN" nothere.example --dns "${DNS_ADDRESS}"
    [[ ${#WRONG_CASES[@]} -eq 0 ]] || die "diagnose: not the expected conclusion and exit code: ${WRONG_CASES[*]}"
    echo "diagnose: 4 cases, the expected conclusion and exit code in each one: PASS"
}

# Why does the time p of the server change? The settings go forward and then back,
# so a slow change with the time, the gap and the delay have different effects.
# scenario_server_time DIR
scenario_server_time() {
    require_build
    trap leave_network EXIT
    validate_run "$1" 0 0 100 1.2 1-d0-g1.2
    validate_run "$1" 0 0 100 0.7 2-d0-g0.7
    validate_run "$1" 402 0 100 0.7 3-d402-g0.7
    validate_run "$1" 402 0 100 1.2 4-d402-g1.2
    validate_run "$1" 0 0 100 0.7 5-d0-g0.7
    validate_run "$1" 0 0 100 1.2 6-d0-g1.2
}

# Is p larger on a quiet computer, because the processor or the disk sleeps between two uplinks? Each
# kind of background comes early, in the middle and late, so a slow change with the time is visible.
# scenario_server_load DIR
scenario_server_load() {
    require_build
    trap leave_network EXIT
    local kind name before since names=() i end
    since="$(date -u +%FT%TZ)"
    echo "run,background,load_before,load_after" >"$1/load.csv"
    for kind in quiet processor disk disk processor quiet quiet processor disk; do
        name="$((${#names[@]} + 1))-${kind}"
        names+=("${name}")
        before="$(cut -d' ' -f1 /proc/loadavg)"
        start_background "${kind}" "$1/${name}.background.log"
        validate_run "$1" 0 0 50 1.2 "${name}"
        [[ -z ${BACKGROUND_PID} ]] || kill -0 "${BACKGROUND_PID}" 2>/dev/null || die "the program of the background stopped before the end of the run"
        echo "${name},${kind},${before},$(cut -d' ' -f1 /proc/loadavg)" >>"$1/load.csv"
        stop_background
    done
    # The steps of the server: a run has the uplinks from its date to the date of the next one.
    bench/bench.sh log "$1/server.log" "${since}"
    for i in "${!names[@]}"; do
        end=()
        [[ -z ${names[i + 1]:-} ]] || end=(--to "$(jq -r .date "$1/${names[i + 1]}.json")")
        python3 bench/steps.py "$1/server.log" --csv "$1/${names[i]}.steps.csv" \
            --from "$(jq -r .date "$1/${names[i]}.json")" "${end[@]}" >"$1/${names[i]}.steps.txt"
    done
}

# store DIR: copy the measured values to data/
store() {
    case "$1" in
    *-validate | *-validate/ | *-live | *-live/)
        # All the files: anybody can then repeat 'run.sh compare' without a bench.
        local folder=data/validation
        [[ $1 != *-live && $1 != *-live/ ]] || folder=data/live
        mkdir -p "${folder}"
        cp -- "$1"/* "${folder}/"
        ;;
    *-server-time | *-server-time/)
        mkdir -p data/server-time
        cp -- "$1"/validation.csv "$1"/*.json "$1"/*.tool.csv data/server-time/
        ;;
    *-server-load | *-server-load/)
        # The second measurement goes to its own folder: a stored result is never replaced.
        local place found=""
        for place in data/server-load data/server-load-2; do
            [[ ! -e ${place}/load.csv ]] || cmp -s "$1/load.csv" "${place}/load.csv" || continue
            found="${place}"
            break
        done
        [[ -n ${found} ]] || die "data/ already has two other measurements of server-load"
        mkdir -p "${found}"
        cp -- "$1"/validation.csv "$1"/load.csv "$1"/*.json "$1"/*.tool.csv "$1"/*.steps.csv "$1"/*.steps.txt "${found}/"
        ;;
    *-diagnose | *-diagnose/)
        mkdir -p data/diagnose
        cp -- "$1"/cases.csv "$1"/environment.json "$1"/[1-4]-*.txt data/diagnose/
        ;;
    results/e[0-9]*)
        # A campaign: a reader sees runs.csv first, the files of the runs are in runs/.
        # The log of the gateway gives k.
        local target
        target="data/$(basename "$1")"
        mkdir -p "${target}/runs"
        cp -- "$1"/runs.csv "${target}/"
        cp -- "$1"/d*/*.json "$1"/d*/*.tool.csv "$1"/d*/*.gateway.csv "${target}/runs/"
        ;;
    *) die "not a folder of validate, of live, of server-time, of server-load, of diagnose or of a campaign: $1" ;;
    esac
    python3 bench/data_sums.py
}

# compare DIR: exit code 1 if the tool and another source are different
compare() {
    python3 bench/validate.py "$1"
}

# predict FILE FOLDER... [OPTION...]: the options are those of model.py
predict() {
    python3 bench/model.py "${@:2}" -m "${LEAD_TIME_MS}" -R "${RX1_DELAY_S}" \
        --delays 0:1000:50 290:320:2 390:415:1 >"$1"
}

# one DIR NAME DELAY LOSS UPLINKS GAP DEVICES SETTINGS: one run of a campaign
# SETTINGS: a JSON text from campaign.py. All its values go to the file of the environment.
one() {
    read_settings "$8"
    trap leave_network EXIT
    validate_run "$1" "$3" "$4" "$5" "$6" "$2" "$7"
}

# warm_up R [COUNTER [EUI]]: 10 uplinks that do not count, after a change of the server (bench/settings.py). EUI: of a
# gateway of the second server
warm_up() {
    local second=()
    [[ -z ${3:-} ]] || second=(--devices-file "${SECOND_DEVICES}" --gateway-eui "$3")
    trap leave_network EXIT
    "${NETNS[@]}" set --delay 0 --loss 0
    "${NETNS[@]}" exec "${PWD}/${PYTHON}" "${PWD}/bench/refsim.py" --count 10 --gap 1.2 --devices 8 \
        "${second[@]}" --rx1-delay "$1" --first-fcnt "${2:-0}" --log /dev/null --queue-log /dev/null
}

# campaign NAME [MAX_RUNS]
campaign() {
    [[ $1 =~ ^[a-z0-9]+(-[a-z0-9]+)*$ ]] || die "wrong name of a campaign: $1"
    require_build
    if [[ ! -e bench/campaigns/$1.csv ]]; then
        local list
        list="$(python3 bench/plan.py "$1")" || die "no campaign with the name $1"
        mkdir -p bench/campaigns
        printf '%s\n' "${list}" >"bench/campaigns/$1.csv"
        echo "created bench/campaigns/$1.csv"
    fi
    # campaign.py refuses each run of a changed code, but only after its measurement.
    [[ ${2:-} == 0 ]] || code_is_committed || die "the code has changes that are not committed"
    exec python3 bench/campaign.py "$@"
}

main() {
    case "${1:-}:$#" in
    predict:[3-9] | predict:[1-9][0-9]) predict "${@:2}" ;;
    one:9) one "${@:2}" ;;
    warm-up:[234]) warm_up "${@:2}" ;;
    drain:3 | drain:6) drain_s "${@:2}" ;;
    pause:3) pause_s "${@:2}" ;;
    options:2) print_options "$2" ;;
    wrong-setting:1) require_build && python3 bench/wrong_setting.py ;;
    campaign:[23]) campaign "${@:2}" ;;
    server-log:3) bench/bench.sh log "${@:2}" ;;
    steps:[2-8]) python3 bench/steps.py "${@:2}" ;;
    *) scenario "$@" ;;
    esac
}

scenario() {
    [[ $# -eq 1 || ($# -eq 2 && $1 =~ ^(validate|compare|store)$) ]] || {
        sed -n '3,43p' "$0" | sed 's/^# \{0,1\}//'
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
        trap leave_network EXIT
        measure "${dir}" 0 10 1.2
        measure "${dir}" 380 10 1.2
        ;;
    validate)
        mkdir -p "${dir}"
        scenario_validate "${dir}" "${count}"
        compare "${dir}"
        ;;
    live)
        mkdir -p "${dir}"
        scenario_live "${dir}"
        compare "${dir}"
        ;;
    refused)
        mkdir -p "${dir}"
        scenario_refused "${dir}"
        ;;
    diagnose)
        mkdir -p "${dir}"
        scenario_diagnose "${dir}"
        ;;
    server-time)
        mkdir -p "${dir}"
        scenario_server_time "${dir}"
        python3 bench/validate.py "${dir}"
        ;;
    server-load)
        mkdir -p "${dir}"
        scenario_server_load "${dir}"
        python3 bench/validate.py "${dir}"
        cat "${dir}/load.csv"
        grep -F "(a to b) + (c to d)" "${dir}"/*.steps.txt || true
        ;;
    *) die "unknown scenario: $1" ;;
    esac
    echo "results in ${dir}"
}

main "$@"
