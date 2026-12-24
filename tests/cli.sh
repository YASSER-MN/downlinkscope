#!/usr/bin/env bash
#
# cli.sh - test of the program from outside: options, files that are not
# correct, exit codes, and an output that fails.
#
# Usage: tests/cli.sh PROGRAM

set -euo pipefail

program="$(realpath "${1:?usage: cli.sh PROGRAM}")"
readonly program
golden="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/golden"
readonly golden
readonly good="${golden}/smoke-d0.pcap"

work="$(mktemp -d)"
trap 'rm -rf "${work:?}"' EXIT
count=0

die() {
    echo "cli: FAIL: $*" >&2
    exit 1
}

# run CODE ARGUMENTS: start the program and check its exit code. The outputs go to out and err.
run() {
    local expected="$1" state=0
    shift
    "${program}" "$@" >"${work}/out" 2>"${work}/err" || state=$?
    [[ ${state} -eq ${expected} ]] || die "'$*': exit code ${state}, expected ${expected}: $(cat "${work}/err")"
    count=$((count + 1))
}

# refuse CODE TEXT ARGUMENTS: one line of error with this text, and no output.
refuse() {
    local expected="$1" text="$2"
    shift 2
    run "${expected}" "$@"
    [[ $(wc -l <"${work}/err") -eq 1 ]] || die "'$*': not one line: $(cat "${work}/err")"
    [[ $(cat "${work}/err") == "downlinkscope: "*"${text}"* ]] || die "'$*': no '${text}' in: $(cat "${work}/err")"
    [[ ! -s ${work}/out ]] || die "'$*': the output is not empty"
}

last_line_is() {
    [[ $(tail -n 1 "${work}/err") == "downlinkscope: $1" ]] || die "last line: $(cat "${work}/err")"
}

# header LINK: the header of a capture file.
header() {
    printf '\xd4\xc3\xb2\xa1\x02\x00\x04\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x04\x00'
    printf '%b' "\\x$(printf '%02x' "$1")\\x00\\x00\\x00"
}

# --- Live capture, in a private network namespace (see the end) ----------

# start ARGUMENTS: start a capture on "lo". It is ready when its packet socket exists.
start() {
    local try
    "${program}" -i lo "$@" 2>"${work}/err" &
    pid=$!
    for try in {1..50}; do
        [[ $(wc -l </proc/net/packet) -gt 1 ]] && break
        sleep 0.1
    done
    [[ ${try} -lt 50 ]] || die "the program opens no capture: $(cat "${work}/err")"
    sleep 0.2
}

# finish CODE NAME: wait for the end of the program.
finish() {
    local state=0
    wait "${pid}" || state=$?
    [[ ${state} -eq $1 ]] || die "$2: exit code ${state}, expected $1: $(cat "${work}/err")"
    count=$((count + 1))
}

replay() { # the 66 datagrams of this capture
    python3 "${golden}/replay.py" "${golden}/smoke-d380.pcap"
}

live_tests() {
    local lines
    ip link set lo up

    # An error of the opening. A wrong interface does not empty the file of -w.
    refuse 1 "absent0" -i absent0
    echo "old" >"${work}/keep"
    refuse 1 "absent0" -i absent0 -w "${work}/keep"
    [[ $(cat "${work}/keep") == "old" ]] || die "a wrong interface empties the file of -w"
    refuse 1 "${work}/absent/file: No such file" -i lo -w "${work}/absent/file"

    # A stop without traffic.
    start -v >"${work}/out"
    kill -s TERM "${pid}"
    finish 0 "stop without traffic"
    last_line_is "0 datagrams, 0 malformed; 0 packets, 0 malformed; 0 dropped by the kernel"

    # More signals during the wait after the stop: no packet is lost.
    start -v >"${work}/out"
    replay
    for _ in {1..5}; do
        kill -s INT "${pid}" 2>/dev/null || true
        sleep 0.03
    done
    finish 0 "five signals"
    [[ $(wc -l <"${work}/out") -eq 66 ]] || die "five signals: $(wc -l <"${work}/out") lines, expected 66"

    # The disk is full: the program stops without a signal, and the packets
    # before the failure are in the output (each datagram here gives one line).
    start -v -w /dev/full >"${work}/out"
    replay
    finish 1 "-w /dev/full"
    [[ $(head -n 1 "${work}/err") == "downlinkscope: cannot write /dev/full" ]] || die "-w /dev/full: $(cat "${work}/err")"
    lines=$(wc -l <"${work}/out")
    [[ ${lines} -gt 0 && $(tail -n 1 "${work}/err") == "downlinkscope: ${lines} datagrams, "* ]] || die "-w /dev/full: ${lines} lines: $(cat "${work}/err")"

    # The disk becomes full only at the end: two datagrams stay in the buffer.
    start -w /dev/full
    python3 -c 'import socket; s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); [s.sendto(b"x", ("127.0.0.1", 1700)) for _ in range(2)]'
    kill -s INT "${pid}"
    finish 1 "-w /dev/full, small file"
    last_line_is "2 datagrams, 2 malformed (SHORT 2); 0 packets, 0 malformed; 0 dropped by the kernel"

    # A pipe that nobody reads is full after 64 KiB, and the program waits in
    # write(). Signals at this moment must not lose a line.
    mkfifo "${work}/slow"
    exec 4<>"${work}/slow"
    start -v >"${work}/slow"
    for _ in {1..12}; do replay; done
    for _ in {1..3}; do
        kill -s INT "${pid}" 2>/dev/null || true # finish() reports a program that ended
        sleep 0.1
    done
    cat "${work}/slow" >"${work}/out" 4>&- & # it must not keep the pipe open itself
    local reader=$!
    exec 4>&-
    finish 0 "signals with a slow output"
    wait "${reader}"
    lines=$(wc -l <"${work}/out")
    [[ ${lines} -eq 792 ]] || die "signals with a slow output: ${lines} lines, expected 792"
    [[ $(cat "${work}/err") == "downlinkscope: 792 datagrams, 0 malformed; "*"; 0 dropped by the kernel" ]] || die "signals with a slow output: $(cat "${work}/err")"

    # The reader of the output stops: the program stops too, without a signal.
    mkfifo "${work}/closed"
    : <"${work}/closed" &
    start -v >"${work}/closed"
    for _ in {1..3}; do replay; done
    finish 1 "the reader of the output stops"

    echo "cli: ${count} calls with a live capture: PASS"
}

if [[ ${2:-} == inside ]]; then
    live_tests
    exit 0
fi

# --- Options and files ---------------------------------------------------

# Wrong options.
refuse 2 "one source" -r "${good}" -i lo
refuse 2 "-w" -r "${good}" -w "${work}/copy"
refuse 2 "source" -w "${work}/copy"
refuse 2 "option" -i
refuse 2 "source"
refuse 2 "source" -v
refuse 2 "argument" -r "${good}" more
refuse 2 "option" -x
refuse 2 "option" --wrong
refuse 2 "option" -r

# Help and version.
run 0 --help
grep -q -- "--read" "${work}/out" || die "--help does not explain --read"
run 0 -V
grep -q "^downlinkscope [0-9]" "${work}/out" || die "-V: $(cat "${work}/out")"

# Files that are not a capture.
refuse 1 "${work}/absent: No such file" -r "${work}/absent"
echo "This is a text and not a capture file." >"${work}/text"
refuse 1 "${work}/text: " -r "${work}/text"
: >"${work}/empty"
refuse 1 "${work}/empty: " -r "${work}/empty"
head -c 20 "${good}" >"${work}/part"
refuse 1 "${work}/part: " -r "${work}/part"
header 105 >"${work}/wifi"
refuse 1 "IEEE802_11" -r "${work}/wifi"
header 255 >"${work}/unknown"
refuse 1 "link type" -r "${work}/unknown"

# A correct file without a packet.
header 1 >"${work}/zero"
run 0 -r "${work}/zero" -v
[[ ! -s ${work}/out ]] || die "a file without a packet gives an output"
last_line_is "0 datagrams, 0 malformed; 0 packets, 0 malformed"

# Without -v: only the last line. The long options are the same.
run 0 -r "${good}"
[[ ! -s ${work}/out ]] || die "there is an output without -v"
last_line_is "44 datagrams, 0 malformed; 20 packets, 0 malformed"
run 0 --verbose --read "${good}"
[[ $(wc -l <"${work}/out") -eq 44 ]] || die "--verbose --read: $(wc -l <"${work}/out") lines"

# A file that is cut: all the complete packets, a text, the last line, exit code 1.
head -c -10 "${good}" >"${work}/cut"
run 1 -r "${work}/cut" -v
head -n 43 "${good%.pcap}.verbose.txt" | cmp - "${work}/out" || die "a packet before the cut is not in the output"
[[ $(wc -l <"${work}/err") -eq 2 ]] || die "a file that is cut: $(cat "${work}/err")"
last_line_is "43 datagrams, 0 malformed; 20 packets, 0 malformed"

# The output fails: a full disk, and a pipe that is closed.
for arguments in "-r ${good} -v" "--help"; do
    state=0
    # shellcheck disable=SC2086  # the words are the arguments
    "${program}" ${arguments} >/dev/full 2>"${work}/err" || state=$?
    [[ ${state} -eq 1 ]] || die "${arguments} >/dev/full: exit code ${state}"
    grep -q "output" "${work}/err" || die "${arguments} >/dev/full: no text: $(cat "${work}/err")"
done
mkfifo "${work}/pipe"
: <"${work}/pipe" & # opens the pipe and closes it
state=0
exec 3>"${work}/pipe"
wait
"${program}" -r "${good}" -v >&3 2>"${work}/err" || state=$?
exec 3>&-
[[ ${state} -eq 1 ]] || die "closed pipe: exit code ${state}"

# Without the right to capture: the text says how to give it.
if [[ $(id -u) -ne 0 ]]; then
    run 1 -i lo
    grep -q "setcap cap_net_raw" "${work}/err" || die "no right: $(cat "${work}/err")"
fi

echo "cli: ${count} calls: PASS"

if unshare --map-root-user --net true 2>/dev/null; then
    unshare --map-root-user --net bash "$0" "${program}" inside
elif sudo -n unshare --net true 2>/dev/null; then
    sudo -n unshare --net bash "$0" "${program}" inside
else
    echo "cli: SKIPPED: this computer permits no private network namespace"
fi
