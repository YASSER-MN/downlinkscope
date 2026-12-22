#!/usr/bin/env bash
#
# run.sh - run one scenario on the bench and store the evidence.
#
# Usage: bench/run.sh SCENARIO
#   smoke   10 confirmed uplinks at 0 ms, then 10 at 380 ms, with captures
#
# Before: 'netns.sh up', 'bench.sh up' and 'provision.py --devices 8'.
# Result: results/<UTC time>-<scenario>/ with one capture, one log and one
# environment file for each delay.

set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/.."

readonly PYTHON="bench/.venv/bin/python"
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

# write_env FILE DELAY COUNT GAP
write_env() {
    jq -n --arg commit "$(git rev-parse HEAD)" --arg date "$(date -u +%FT%TZ)" \
        --arg kernel "$(uname -r)" --arg load "$(cut -d' ' -f1-3 /proc/loadavg)" \
        --argjson delay_ms "$2" --argjson count "$3" --argjson gap_s "$4" \
        '{commit: $commit, date: $date, kernel: $kernel, load_average: $load,
          delay_ms: $delay_ms, uplinks: $count, gap_s: $gap_s}' >"$1"
}

# measure DIR DELAY COUNT GAP
measure() {
    local base="$1/d$2" seconds
    # Start of the gateway, uplinks, last receive windows, reserve.
    seconds="$(awk -v n="$3" -v g="$4" 'BEGIN { printf "%d", 6 + n * g + 4 + 2 }')"
    "${NETNS[@]}" set --delay "$2"
    write_env "${base}.json" "$2" "$3" "$4"
    "${NETNS[@]}" capture "${PWD}/${base}.pcap" "${seconds}" &
    local capture=$!
    sleep 1
    "${NETNS[@]}" exec "${PWD}/${PYTHON}" "${PWD}/bench/refsim.py" \
        --count "$3" --gap "$4" --log "${PWD}/${base}.csv"
    wait "${capture}"
}

main() {
    [[ $# -eq 1 ]] || {
        sed -n '3,12p' "$0" | sed 's/^# \{0,1\}//'
        exit 2
    }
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
    *) die "unknown scenario: $1" ;;
    esac
    echo "results in ${dir}"
}

main "$@"
