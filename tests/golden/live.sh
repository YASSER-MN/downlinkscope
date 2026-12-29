#!/usr/bin/env bash
#
# live.sh - test of the live capture, without a network and without root rights.
#
# Usage: tests/golden/live.sh PROGRAM
#
# A private network namespace has its own interface "lo". replay.py sends the
# 66 datagrams of smoke-d380.pcap on it, and the program captures them. The
# stop signal comes directly after the last datagram: a program that does not
# read the packets that the kernel still holds fails here.
# Checks, for SIGINT and for SIGTERM:
#   1. exit code 0, and "0 dropped by the kernel" in the last line
#   2. the file of -w, read with -r, gives the same output
#   3. without the times and the addresses, the output is the reference text

set -euo pipefail
export LC_ALL=C

die() {
    echo "live: FAIL: $*" >&2
    exit 1
}

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
readonly here
program="$(realpath "${1:?usage: live.sh PROGRAM}")"
readonly program

# With the variables of sudo, the program gives up the rights of root. Ubuntu does not permit to trace such a process,
# and the leak check of the sanitizer needs this. tests/cli.sh tests these rights.
unset SUDO_UID SUDO_GID

if [[ ${2:-} != inside ]]; then
    if unshare --map-root-user --net true 2>/dev/null; then
        exec unshare --map-root-user --net "$0" "${program}" inside
    elif sudo -n unshare --net true 2>/dev/null; then
        exec sudo -n unshare --net "$0" "${program}" inside
    fi
    echo "live: SKIPPED: this computer permits no private network namespace"
    exit 0
fi

work="$(mktemp -d)"
trap 'rm -rf "${work:?}"' EXIT

content() { # the output without the times and the addresses
    sed -E 's/^ *-?[0-9]+\.[0-9]+ //; s/[^ ]+ > [^ ]+ //' "$1"
}

# The program is ready when it catches SIGTERM (bit 14 of SigCgt). The name is
# necessary too: before the shell becomes the program, it catches SIGTERM itself.
is_ready() { # process
    local status
    for _ in {1..200}; do
        status="$(cat "/proc/$1/status" 2>/dev/null || true)"
        if [[ ${status} =~ ^Name:[[:space:]]downlinkscope ]] && [[ ${status} =~ SigCgt:[[:space:]]([0-9a-f]+) ]]; then
            ((0x${BASH_REMATCH[1]} & 0x4000)) && return
        fi
        sleep 0.05
    done
    return 1
}

check() { # stop signal
    "${program}" -i lo -w "${work}/live.pcap" -v >"${work}/live.txt" 2>"${work}/live.last" &
    local pid=$! state=0
    is_ready "${pid}" || die "the program opens no capture: $(cat "${work}/live.last")"
    python3 "${here}/replay.py" "${here}/smoke-d380.pcap"
    kill -s "$1" "${pid}"
    wait "${pid}" || state=$?
    [[ ${state} -eq 0 ]] || die "$1: exit code ${state}: $(cat "${work}/live.last")"
    [[ $(cat "${work}/live.last") == *"; 0 dropped by the kernel" ]] || die "$1: last line: $(cat "${work}/live.last")"

    "${program}" -r "${work}/live.pcap" -v >"${work}/file.txt" 2>"${work}/file.last" || die "$1: the file of -w is not readable"
    cmp "${work}/live.txt" "${work}/file.txt" || die "$1: the live output and the output of its file are different"
    [[ $(cat "${work}/live.last") == "$(cat "${work}/file.last"); 0 dropped by the kernel" ]] || die "$1: the two last lines are different"

    head -n -1 "${here}/smoke-d380.verbose.txt" >"${work}/reference.txt"
    diff <(content "${work}/reference.txt") <(content "${work}/live.txt") >"${work}/diff" ||
        die "$1: the live capture is not the reference text ($(wc -l <"${work}/live.txt") lines, expected $(wc -l <"${work}/reference.txt"))"
}

ip link set lo up
check INT
check TERM
echo "live: 66 datagrams captured two times, stop directly after the last one: PASS"
