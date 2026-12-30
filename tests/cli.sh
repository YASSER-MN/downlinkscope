#!/usr/bin/env bash
#
# cli.sh - test of the program from outside: options, files that are not
# correct, exit codes, and an output that fails.
#
# Usage: tests/cli.sh PROGRAM
# "make test" also builds the same program with very short lists, in the folder tests beside PROGRAM.
# A live test that this computer does not permit is not an error: its name goes to the file DLS_NOT_TESTED.

set -euo pipefail
export LC_ALL=C
# The CI runs the capture part with sudo: no folder of root in the source tree.
export PYTHONDONTWRITEBYTECODE=1

program="$(realpath "${1:?usage: cli.sh PROGRAM}")"
readonly program
golden="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/golden"
readonly golden
readonly good="${golden}/smoke-d0.pcap"

work="$(mktemp -d)"
trap 'rm -rf "${work:?}"' EXIT
count=0

# The CI starts the capture part with sudo, and with the two variables of sudo the program gives up the rights
# of root. Ubuntu does not permit to trace such a process, and the leak check of the sanitizer needs this. So
# the program runs without the two variables, and one test has them: that of these rights.
readonly sudo_user="${SUDO_UID:-0}" sudo_group="${SUDO_GID:-0}"
unset SUDO_UID SUDO_GID

die() {
    echo "cli: FAIL: $*" >&2
    exit 1
}

# run CODE ARGUMENTS: start the program and check its exit code. The outputs go to out and err. With an error of the
# program, a capture can start and never end: so there is a limit of 60 s, and the exit code is then 124.
run() {
    local expected="$1" state=0
    shift
    timeout 60 "${program}" "$@" >"${work}/out" 2>"${work}/err" || state=$?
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

# launch COMMAND: start the program in the background. It installs the handler of
# SIGTERM (bit 14 of SigCgt) after the opening, so it is ready when the bit is set.
# Before the shell becomes the program, the shell catches SIGTERM itself, because
# of its trap. So read the name of the process and the bit at the same time.
launch() {
    local status
    "$@" 2>"${work}/err" &
    pid=$!
    for _ in {1..100}; do
        status="$(cat "/proc/${pid}/status" 2>/dev/null || true)"
        if [[ ${status} =~ ^Name:[[:space:]]downlinkscope ]] && [[ ${status} =~ SigCgt:[[:space:]]([0-9a-f]+) ]]; then
            ((0x${BASH_REMATCH[1]} & 0x4000)) && return
        fi
        sleep 0.05
    done
    die "the program is not ready: $(cat "${work}/err")"
}

# start ARGUMENTS: start a capture on "lo".
start() {
    launch "${program}" -i lo "$@"
}

# finish CODE NAME [SECONDS]: wait for the end of the program, 20 seconds at most.
finish() {
    local state=0 tries=$((${3:-20} * 20))
    while ((tries-- > 0)) && kill -0 "${pid}" 2>/dev/null; do
        sleep 0.05
    done
    if kill -s KILL "${pid}" 2>/dev/null; then
        die "$2: the program does not stop"
    fi
    wait "${pid}" || state=$?
    [[ ${state} -eq $1 ]] || die "$2: exit code ${state}, expected $1: $(cat "${work}/err")"
    count=$((count + 1))
}

# read_pipe PIPE FILE: read a pipe that only the descriptor 4 of this shell keeps open, in the background ("reader").
# The reader has the pipe before the shell closes it: without a reader, the program gets an error. It must not keep
# the other end open itself.
read_pipe() {
    exec 5<"$1"
    cat <&5 >"$2" 4>&- &
    reader=$!
    exec 4>&- 5<&-
}

# --- Live capture, in a private network namespace (see the end) ----------

replay() { # the 66 datagrams of this capture, one time or more
    python3 "${golden}/replay.py" "${golden}/smoke-d380.pcap" "${1:-1}"
}

# veth_pair: the two ends test0 and test1 of one link. They have no address, also none of IPv6 (a kernel can be
# without IPv6), so the kernel sends nothing by itself.
veth_pair() {
    ip link add test0 type veth peer name test1
    ip link set dev test0 addrgenmode none 2>/dev/null || true
    ip link set dev test1 addrgenmode none 2>/dev/null || true
    ip link set test1 up
    ip link set test0 up
}

# frames NAME NUMBER: a count of this interface, for example "rx".
frames() {
    ip -s -j link show "$1" | jq ".[0].stats64.$2.packets"
}

# send_short ADDRESS N: send N datagrams of one byte.
send_short() {
    python3 - "$1" "$2" <<'END'
import socket
import sys

with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sender:
    for _ in range(int(sys.argv[2])):
        sender.sendto(b"x", (sys.argv[1], 1700))
END
}

# groups_of PROCESS: its supplementary groups, in the order of their numbers.
groups_of() {
    sed -n 's/^Groups://p' "/proc/$1/status" | xargs -n 1 | sort -n | xargs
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

    # The files of -o and -w are opened in this order: a wrong -o does not empty the file of -w.
    refuse 1 "${work}/absent/file: No such file" -i lo -w "${work}/keep" -o "${work}/absent/file"
    refuse 1 "same file" -i lo -w "${work}/keep" -o "${work}/keep"
    [[ $(cat "${work}/keep") == "old" ]] || die "a wrong -o empties the file of -w"
    refuse 1 "same file" -i lo -w "${work}/new" -o "${work}/./new"
    refuse 1 "${work}/absent/file: No such file" -i lo -w "${work}/absent/file" -o "${work}/unused.csv"
    refuse 1 "${work}/absent/file: No such file" -i lo -w "${work}/absent/file" -o "${work}/keep"
    [[ $(cat "${work}/keep") == "old" ]] || die "a wrong -w empties the file of -o"

    # The file of -w is also the standard output: the capture file would be destroyed.
    local state=0
    # shellcheck disable=SC2094  # the same file two times is the test
    "${program}" -i lo -v -w "${work}/both" >"${work}/both" 2>"${work}/err" || state=$?
    [[ ${state} -eq 1 && ! -s ${work}/both ]] || die "-w is the standard output: exit code ${state}"
    [[ $(cat "${work}/err") == "downlinkscope: ${work}/both is also the standard output" ]] || die "-w is the standard output: $(cat "${work}/err")"

    # The CSV file of a live capture is equal to the one of its own file (T8).
    start -w "${work}/live.pcap" -o "${work}/live.csv" -s >"${work}/out"
    replay
    kill -s INT "${pid}"
    finish 0 "-i -w -o"
    [[ $(wc -l <"${work}/live.csv") -eq 11 ]] || die "-i -w -o: $(wc -l <"${work}/live.csv") lines"
    mv "${work}/out" "${work}/live.txt"
    run 0 -r "${work}/live.pcap" -o "${work}/file.csv" -s
    cmp "${work}/live.csv" "${work}/file.csv" || die "-i and -r give different CSV files"
    cmp "${work}/live.txt" "${work}/out" || die "-i and -r give different indicators"

    # The long options are the same. The last interface counts.
    start --interface absent0 --interface lo --write "${work}/long.pcap" --verbose >"${work}/out"
    replay
    kill -s INT "${pid}"
    finish 0 "--interface --write"
    mv "${work}/out" "${work}/long.txt"
    [[ $(wc -l <"${work}/long.txt") -eq 66 ]] || die "--interface --write: $(wc -l <"${work}/long.txt") lines, expected 66"
    run 0 -r "${work}/long.pcap" -v
    cmp "${work}/long.txt" "${work}/out" || die "--write: its file gives another output"

    # A stop without traffic.
    start -v >"${work}/out"
    kill -s TERM "${pid}"
    finish 0 "stop without traffic"
    last_line_is "0 datagrams, 0 malformed; 0 packets, 0 malformed; 0 dropped by the kernel"

    # The end of the terminal is a stop too: the results are written. With nohup, the program continues.
    start -o "${work}/hangup.csv"
    replay
    kill -s HUP "${pid}"
    finish 0 "end of the terminal"
    [[ $(wc -l <"${work}/hangup.csv") -eq 11 ]] || die "end of the terminal: $(wc -l <"${work}/hangup.csv") lines"
    trap '' HUP
    start -v >"${work}/out"
    trap - HUP
    kill -s HUP "${pid}"
    replay
    kill -s INT "${pid}"
    finish 0 "nohup"
    [[ $(wc -l <"${work}/out") -eq 66 ]] || die "nohup: $(wc -l <"${work}/out") lines, expected 66"

    # An alarm is visible at once, also if the output is no terminal: the program still captures.
    start -a >"${work}/out"
    python3 "${golden}/replay.py" "${golden}/alarms.pcap"
    for _ in {1..100}; do
        grep -q ALARM "${work}/out" && break
        sleep 0.05
    done
    grep -q ALARM "${work}/out" || die "-a: no alarm before the stop"
    kill -s INT "${pid}" || die "-a: the program stopped too early"
    finish 0 "alarm before the stop"

    # A value of sudo that is not the number of a user is an error, and the program does not continue as root.
    local value
    for value in "" x -1 +1 " 1" 1000x 4294967295 4294967296 10000000000; do
        SUDO_UID="${value}" SUDO_GID=1234 refuse 1 "cannot give up the rights of root: SUDO_UID or SUDO_GID is wrong" -i lo -o "${work}/keep"
        SUDO_UID=1234 SUDO_GID="${value}" refuse 1 "cannot give up the rights of root: SUDO_UID or SUDO_GID is wrong" -i lo -o "${work}/keep"
    done
    SUDO_UID=1234 refuse 1 "cannot give up the rights of root: SUDO_UID or SUDO_GID is wrong" -i lo -w "${work}/keep"
    [[ $(cat "${work}/keep") == "old" ]] || die "a wrong value of sudo empties the file of -o or -w"
    SUDO_UID=0 SUDO_GID=x start # "sudo" of root itself: nothing changes
    grep -q "^Uid:[[:space:]]0[[:space:]]" "/proc/${pid}/status" || die "sudo of root: $(grep Uid "/proc/${pid}/status")"
    kill -s INT "${pid}"
    finish 0 "sudo of root"

    # The program is passive (T13): it captures the 66 datagrams that arrive, and no frame leaves its interface. The
    # frames come byte for byte from a RAW socket at the other end.
    veth_pair
    launch "${program}" -i test0 -v -s -d -a -o "${work}/passive.csv" >"${work}/out"
    python3 "${golden}/raw_replay.py" test1 "${golden}/smoke-d380.pcap"
    kill -s INT "${pid}"
    finish 0 "passive program"
    last_line_is "66 datagrams, 0 malformed; 30 packets, 0 malformed; 0 dropped by the kernel"
    [[ $(frames test0 tx) -eq 0 && $(frames test1 rx) -eq 0 ]] || die "passive program: $(frames test0 tx) frames leave its interface"
    [[ $(frames test0 rx) -ge 66 ]] || die "passive program: only $(frames test0 rx) frames arrive"

    # The program does not read, so the kernel must drop packets. Those that it reads and those that are missing
    # are together all the packets. A text says that classes can be wrong. The packets come in blocks of 500: the queue
    # of the interface has 1000 places, and a packet that is lost there does not count as dropped. The second before the
    # signal is for the last packets, which can still be in this queue.
    launch "${program}" -i test0 -o "${work}/dropped.csv"
    kill -s STOP "${pid}"
    python3 - "${golden}" <<'END'
import socket
import sys
import time

sys.path.insert(0, sys.argv[1])
import make_samples as samples

frame = bytes.fromhex("020000000002 020000000001 0800") + samples.ipv4(b"x")
with socket.socket(socket.AF_PACKET, socket.SOCK_RAW) as sender:
    sender.bind(("test1", 0))
    for _ in range(200):
        for _ in range(500):
            sender.send(frame)
        time.sleep(0.001)
END
    kill -s CONT "${pid}"
    sleep 1
    kill -s INT "${pid}"
    finish 0 "dropped packets"
    [[ $(tail -n 1 "${work}/err") =~ ^"downlinkscope: "([0-9]+)" datagrams, ".*"; "([0-9]+)" dropped by the kernel"$ ]] || die "dropped packets: $(cat "${work}/err")"
    [[ ${BASH_REMATCH[2]} -gt 0 && $((BASH_REMATCH[1] + BASH_REMATCH[2])) -eq 100000 ]] || die "dropped packets: $(cat "${work}/err")"
    [[ $(head -n 1 "${work}/err") == "downlinkscope: ${BASH_REMATCH[2]} packets are missing: some classes can be wrong" ]] || die "dropped packets: $(cat "${work}/err")"
    ip link delete test0

    # With sudo, the program gives up the rights of root before it opens its files and reads a packet, also for the
    # large numbers of a directory. In a namespace of a normal user this is not possible: then it stops.
    if [[ ${sudo_user} -ne 0 ]]; then
        chmod 711 "${work}"
        mkdir "${work}/user"
        chown "${sudo_user}:${sudo_group}" "${work}/user"
        SUDO_UID="${sudo_user}" SUDO_GID="${sudo_group}" ASAN_OPTIONS=detect_leaks=0 \
            start -v -w "${work}/user/a.pcap" -o "${work}/user/a.csv" >"${work}/out"
        [[ $(grep -c "^[UG]id:[[:space:]]\(${sudo_user}\|${sudo_group}\)[[:space:]]" "/proc/${pid}/status") -eq 2 ]] || die "sudo: $(grep "id:" "/proc/${pid}/status")"
        grep -q "^CapEff:[[:space:]]0*$" "/proc/${pid}/status" || die "sudo: $(grep Cap "/proc/${pid}/status")"
        # All the groups of this user, and not those of root.
        [[ $(groups_of "${pid}") == "$(id -G "${sudo_user}" | tr ' ' '\n' | sort -n | xargs)" ]] || die "sudo: the groups are $(groups_of "${pid}")"
        replay
        kill -s INT "${pid}"
        finish 0 "without the rights of root"
        [[ $(wc -l <"${work}/out") -eq 66 ]] || die "without the rights of root: $(wc -l <"${work}/out") lines"
        mv "${work}/out" "${work}/rights.txt"
        run 0 -r "${work}/user/a.pcap" -v -o "${work}/file.csv"
        cmp "${work}/rights.txt" "${work}/out" || die "without the rights of root: the file of -w gives another output"
        cmp "${work}/user/a.csv" "${work}/file.csv" || die "without the rights of root: the file of -o is different"
        [[ $(stat -c %u:%g "${work}/user/a.pcap" "${work}/user/a.csv" | sort -u) == "${sudo_user}:${sudo_group}" ]] || die "sudo: the files belong to $(stat -c %u:%g "${work}/user/a.pcap" "${work}/user/a.csv")"
        SUDO_UID="${sudo_user}" SUDO_GID="${sudo_group}" ASAN_OPTIONS=detect_leaks=0 \
            refuse 1 "${work}/keep: Permission denied" -i lo -o "${work}/keep"

        SUDO_UID=4294967294 SUDO_GID=2147483648 ASAN_OPTIONS=detect_leaks=0 start -v >"${work}/out"
        grep -q "^Uid:[[:space:]]4294967294[[:space:]]" "/proc/${pid}/status" || die "large number: $(grep Uid "/proc/${pid}/status")"
        [[ -z $(groups_of "${pid}") ]] || die "a user without a name: the groups are $(groups_of "${pid}")"
        kill -s INT "${pid}"
        finish 0 "the user has a large number"

        # The file of the program is set-user-ID root: the user who starts it gets the rights of root only for the
        # opening. A variable of sudo that this user writes changes nothing.
        if ! findmnt --noheadings --output OPTIONS --target "${work}" | grep -qw nosuid; then
            cp "${program}" "${work}/downlinkscope"
            chmod 4755 "${work}/downlinkscope"
            SUDO_UID=0 SUDO_GID=0 ASAN_OPTIONS=detect_leaks=0 launch setpriv --reuid="${sudo_user}" --regid="${sudo_group}" \
                --clear-groups "${work}/downlinkscope" -i lo -v >"${work}/out"
            [[ $(grep -c "^[UG]id:\([[:space:]]\(${sudo_user}\|${sudo_group}\)\)\{4\}$" "/proc/${pid}/status") -eq 2 ]] || die "set-user-ID: $(grep "id:" "/proc/${pid}/status")"
            grep -q "^CapEff:[[:space:]]0*$" "/proc/${pid}/status" || die "set-user-ID: $(grep Cap "/proc/${pid}/status")"
            kill -s INT "${pid}"
            finish 0 "set-user-ID"
        fi

        # The right of "setcap" goes away too, when the capture is open.
        ASAN_OPTIONS=detect_leaks=0 launch setpriv --reuid="${sudo_user}" --regid="${sudo_group}" --clear-groups \
            --inh-caps=-all,+net_raw --ambient-caps=-all,+net_raw --bounding-set=-all,+net_raw "${program}" -i lo -v >"${work}/out"
        [[ $(grep -c "^Cap\(Prm\|Eff\|Inh\|Amb\):[[:space:]]0*$" "/proc/${pid}/status") -eq 4 ]] || die "setcap: $(grep Cap "/proc/${pid}/status")"
        replay
        kill -s INT "${pid}"
        finish 0 "without the right to capture"
        [[ $(wc -l <"${work}/out") -eq 66 ]] || die "without the right to capture: $(wc -l <"${work}/out") lines"
    else
        for value in 1234 4294967294; do
            SUDO_UID="${value}" SUDO_GID="${value}" refuse 1 "cannot give up the rights of root: Operation not permitted" -i lo -o "${work}/keep"
        done
        [[ $(cat "${work}/keep") == "old" ]] || die "the file of -o is empty although the program stops"
    fi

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
    send_short 127.0.0.1 2
    kill -s INT "${pid}"
    finish 1 "-w /dev/full, small file"
    last_line_is "2 datagrams, 2 malformed (SHORT 2); 0 packets, 0 malformed; 0 dropped by the kernel"

    # A pipe that nobody reads is full after 64 KiB, and the program waits in
    # write(). Signals at this moment must not lose a line.
    mkfifo "${work}/slow"
    exec 4<>"${work}/slow"
    start -v >"${work}/slow"
    replay 12
    for _ in {1..3}; do
        kill -s INT "${pid}" 2>/dev/null || true # finish() reports a program that ended
        sleep 0.1
    done
    local reader
    read_pipe "${work}/slow" "${work}/out"
    finish 0 "signals with a slow output"
    wait "${reader}"
    lines=$(wc -l <"${work}/out")
    [[ ${lines} -eq 792 ]] || die "signals with a slow output: ${lines} lines, expected 792: $(cat "${work}/err")"
    [[ $(cat "${work}/err") == "downlinkscope: 792 datagrams, 0 malformed; "*"; 0 dropped by the kernel" ]] || die "signals with a slow output: $(cat "${work}/err")"

    # The traffic does not stop, and it is faster than the output: a packet that
    # comes after the signal ends the program. The two helpers end after 12 s.
    mkfifo "${work}/busy"
    python3 - "${work}/busy" <<'END' &
import sys
import time

with open(sys.argv[1], "rb", buffering=0) as pipe:
    while pipe.read(65536):
        time.sleep(0.05)
END
    reader=$!
    start -v >"${work}/busy"
    timeout 12 python3 - <<'END' &
import socket

with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sender:
    while True:
        sender.sendto(b"x", ("127.0.0.1", 1700))
END
    local sender=$!
    sleep 1
    kill -s INT "${pid}"
    finish 0 "continuous traffic" 5
    kill -0 "${sender}" 2>/dev/null || die "continuous traffic: the traffic stopped before the program"
    kill "${sender}"
    wait "${sender}" "${reader}" || true
    [[ $(cat "${work}/err") == "downlinkscope: "[1-9]*" datagrams, "* ]] || die "continuous traffic: $(cat "${work}/err")"

    # The same traffic, and the file of -w: it has the packets of the output, and not one more (T14).
    start -v -w "${work}/going.pcap" >"${work}/out"
    timeout 12 python3 - <<'END' &
import socket

with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sender:
    while True:
        sender.sendto(b"x", ("127.0.0.1", 1700))
END
    sender=$!
    for _ in {1..200}; do # on a slow computer, the traffic starts late
        [[ ! -s ${work}/out ]] || break
        sleep 0.05
    done
    kill -s INT "${pid}"
    finish 0 "traffic after the stop"
    kill -0 "${sender}" 2>/dev/null || die "traffic after the stop: the traffic stopped before the program"
    kill "${sender}"
    wait "${sender}" || true
    mv "${work}/out" "${work}/going.txt"
    [[ -s ${work}/going.txt ]] || die "traffic after the stop: no line"
    run 0 -r "${work}/going.pcap" -v
    cmp "${work}/going.txt" "${work}/out" || die "traffic after the stop: the file of -w gives another output"
    rm "${work}/going.pcap" "${work}/going.txt"

    # The reader of the output stops: the program stops too, without a signal.
    mkfifo "${work}/closed"
    : <"${work}/closed" &
    start -v >"${work}/closed"
    replay 3
    finish 1 "the reader of the output stops"

    # The standard output is closed at the start. Its number must not go to the
    # packet socket: the text would go out on the network (T13).
    start -v >&-
    [[ $(readlink "/proc/${pid}/fd/1") == "/dev/null" ]] || die "closed output: the descriptor 1 is $(readlink "/proc/${pid}/fd/1")"
    replay
    kill -s INT "${pid}" 2>/dev/null || true
    finish 1 "closed output"

    # The interface goes down: the capture waits, and a stop is normal.
    start -v >"${work}/out"
    replay
    ip link set lo down
    sleep 0.3
    kill -s INT "${pid}" 2>/dev/null || true
    finish 0 "interface down"
    [[ $(wc -l <"${work}/out") -eq 66 ]] || die "interface down: $(wc -l <"${work}/out") lines, expected 66"

    # The interface disappears directly after the last packet: exit code 1, but
    # the packets that the kernel still holds are in the output.
    veth_pair
    ip address add 192.0.2.1/24 dev test0
    ip neighbour replace 192.0.2.2 lladdr 02:00:00:00:00:02 dev test0
    start -i test0 -v >"${work}/out" # the last -i counts
    send_short 192.0.2.2 20
    ip link delete test0
    finish 1 "interface deleted"
    [[ $(wc -l <"${work}/out") -eq 20 ]] || die "interface deleted: $(wc -l <"${work}/out") lines, expected 20: $(cat "${work}/err")"
    [[ $(wc -l <"${work}/err") -eq 2 ]] || die "interface deleted: $(cat "${work}/err")"

    echo "cli: ${count} calls with a live capture: PASS"
}

if [[ ${2:-} == inside ]]; then
    live_tests
    exit 0
fi

# --- Options and files ---------------------------------------------------

# Wrong options.
refuse 2 "one source" -r "${good}" -i lo
refuse 2 "one source" --read "${good}" --interface lo
refuse 2 "-w" -r "${good}" -w "${work}/copy"
refuse 2 "-w" --read "${good}" --write "${work}/copy"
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
mv "${work}/out" "${work}/version"
run 0 --version
cmp "${work}/version" "${work}/out" || die "--version: $(cat "${work}/out")"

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

# A file with nanoseconds (another magic number): 1000 ns are 1 us.
{
    printf '\x4d\x3c\xb2\xa1'
    tail -c +5 "${golden}/link-raw.pcap"
} >"${work}/nano"
run 0 -r "${work}/nano" -v
[[ $(cut -c 1-11 "${work}/out" | tr -d ' \n') == "0.0000000.0000010.0000020.000003" ]] || die "nanoseconds: $(cat "${work}/out")"

# A pcapng file has times of 64 bits. The largest one does not fit in the program.
python3 -B - "${golden}" >"${work}/far" <<'END'
import struct
import sys

sys.path.insert(0, sys.argv[1])
import make_samples as samples


def block(kind, body):
    body += bytes(-len(body) % 4)
    size = struct.pack("<I", len(body) + 12)
    return struct.pack("<I", kind) + size + body + size


frame = samples.ipv4(samples.semtech(samples.PULL_ACK), to_server=False)
data = block(0x0A0D0D0A, struct.pack("<IHHq", 0x1A2B3C4D, 1, 0, -1)) + block(1, struct.pack("<HHI", samples.RAW, 0, 262144))
for time in (1000000, 2**64 - 1):
    data += block(6, struct.pack("<IIIII", 0, time >> 32, time & 0xFFFFFFFF, len(frame), len(frame)) + frame)
sys.stdout.buffer.write(data)
END
run 1 -r "${work}/far" -v
[[ $(wc -l <"${work}/out") -eq 1 ]] || die "impossible time: $(cat "${work}/out")"
grep -q "impossible time" "${work}/err" || die "impossible time: $(cat "${work}/err")"
last_line_is "1 datagrams, 0 malformed; 0 packets, 0 malformed"

# The same file format can count in seconds (option 9 of the interface: 10^0), and 2^63 s is a negative number of 64 bits.
python3 -B - "${golden}" >"${work}/negative" <<'END'
import struct
import sys

sys.path.insert(0, sys.argv[1])
import make_samples as samples


def block(kind, body):
    body += bytes(-len(body) % 4)
    size = struct.pack("<I", len(body) + 12)
    return struct.pack("<I", kind) + size + body + size


frame = samples.ipv4(samples.semtech(samples.PULL_ACK), to_server=False)
unit = struct.pack("<HHBxxxHH", 9, 1, 0, 0, 0)
data = block(0x0A0D0D0A, struct.pack("<IHHq", 0x1A2B3C4D, 1, 0, -1)) + block(1, struct.pack("<HHI", samples.RAW, 0, 262144) + unit)
data += block(6, struct.pack("<IIIII", 0, 2**31, 0, len(frame), len(frame)) + frame)
sys.stdout.buffer.write(data)
END
run 1 -r "${work}/negative" -v
[[ ! -s ${work}/out ]] || die "negative time: $(cat "${work}/out")"
grep -q "impossible time" "${work}/err" || die "negative time: $(cat "${work}/err")"

# The output fails: a full disk, and a pipe that is closed.
for option in -v -s -d --help; do
    arguments=(-r "${good}" "${option}")
    [[ ${option} != --help ]] || arguments=(--help)
    state=0
    "${program}" "${arguments[@]}" >/dev/full 2>"${work}/err" || state=$?
    [[ ${state} -eq 1 ]] || die "${arguments[*]} >/dev/full: exit code ${state}"
    grep -q "output" "${work}/err" || die "${arguments[*]} >/dev/full: no text: $(cat "${work}/err")"
done
mkfifo "${work}/pipe"
: <"${work}/pipe" & # opens the pipe and closes it
state=0
exec 3>"${work}/pipe"
wait
"${program}" -r "${good}" -v >&3 2>"${work}/err" || state=$?
exec 3>&-
[[ ${state} -eq 1 ]] || die "closed pipe: exit code ${state}"

# Wrong values of -R and -m.
for value in "" 0 16 1.5 -1 +1 " 1" 1s 4294967297; do
    refuse 2 "-R" -r "${good}" -R "${value}"
done
for value in "" 1000.001 1001 42.5000 42. .5 -1 +1 " 1" 1e2 0x10 42,5 4294967296; do
    refuse 2 "-m" -r "${good}" -m "${value}"
done

# The CSV file and the indicators of three real captures: the classes, the answers
# and the busy radio are equal to the log of the simulated gateway. Its lead does
# not subtract m, and its clock is not the clock of the capture: 5 ms are permitted.
cat >"${work}/compare_log.py" <<'END'
import csv
import sys

with open(sys.argv[1], newline="") as ours, open(sys.argv[2], newline="") as log:
    ours, log = list(csv.DictReader(ours)), list(csv.DictReader(log))
assert len(ours) == len(log) > 0, "number of uplinks"
for mine, truth in zip(ours, log):
    for name in ("dev_addr", "f_cnt", "tmst"):
        assert mine[name] == truth[name], (name, mine, truth)
    assert (mine["class"], mine["complete"]) == (truth["result"], "1"), (mine, truth)
    assert mine["radio_busy"] == truth["radio_busy"], (mine, truth)
    for window in ("rx1", "rx2"):
        assert mine[f"{window}_answer"] == truth[f"error_{window}"], (window, mine, truth)
        margin, lead = mine[f"{window}_margin_ms"], truth[f"lead_us_{window}"]
        assert (margin == "") == (lead == ""), (window, mine, truth)
        if lead:
            assert abs(float(margin) + 42.5 - int(lead) / 1000) < 5, (window, mine, truth)
END
for name in smoke-d0 smoke-d380 busy; do
    run 0 -r "${golden}/${name}.pcap" -o "${work}/${name}.csv"
    [[ ! -s ${work}/out ]] || die "${name}: -o writes on the standard output"
    python3 "${work}/compare_log.py" "${work}/${name}.csv" "${golden}/${name}.refsim.csv" || die "${name}: the CSV file is not equal to the log"
done
[[ $(cut -d , -f 18 "${work}/busy.csv" | grep -c '^1$') -eq 10 ]] || die "busy: the radio is busy for 10 orders of this capture"
[[ $(sed -n 2p "${work}/smoke-d380.csv") == "5.507461,d15c000000000001,00d15000,0,1,1861599964,868.100000,SF7BW125,21,RX2,1,1101.160,-143.660,TOO_EARLY,1863.535,93.965,NONE,0,42.500,1" ]] || die "first line: $(sed -n 2p "${work}/smoke-d380.csv")"

# The indicators are the example of the specification (section 11).
sed -n '/^    Uplinks: 10/,/^    Not used/{s/^    //;p}' "${golden}/../../docs/spec/SPEC.md" >"${work}/example"
[[ $(wc -l <"${work}/example") -eq 29 ]] || die "the example of the specification has $(wc -l <"${work}/example") lines"
run 0 -r "${golden}/smoke-d380.pcap" --summary
cmp "${work}/example" "${work}/out" || die "-s is not equal to the example of the specification"

# -v, -s and -o together: the lines of -v, then the indicators, and the same CSV file.
run 0 -v -s -o "${work}/all.csv" -r "${golden}/smoke-d380.pcap"
head -n 66 "${golden}/smoke-d380.verbose.txt" | cat - "${work}/example" | cmp - "${work}/out" || die "-v -s: the output is not equal"
cmp "${work}/smoke-d380.csv" "${work}/all.csv" || die "-v changes the CSV file"

# -d: one block for each gateway, after an empty line if there is a text of -s.
run 0 -d -r "${golden}/smoke-d380.pcap"
cat >"${work}/delays" <<'END'
Gateway d15c000000000001: 10 uplinks, 10 with a round trip, 10 with an order
                           min        5 %       50 %       95 %        max
  Round trip in ms     761.008    761.008    762.316    762.472    762.472
  Server in ms         331.227    331.227    339.095    342.526    342.526
  RX1 in time up to a round trip of 618.405 ms, RX2 up to 809.202 ms

END
cmp "${work}/delays" "${work}/out" || die "-d: $(cat "${work}/out")"
run 0 --delays -v -s -o "${work}/all.csv" -r "${golden}/smoke-d380.pcap"
{
    head -n 66 "${golden}/smoke-d380.verbose.txt"
    cat "${work}/example"
    echo
    cat "${work}/delays"
} | cmp - "${work}/out" || die "-v -s -d: the output is not equal"
cmp "${work}/smoke-d380.csv" "${work}/all.csv" || die "-d changes the CSV file"
run 0 -v -d -r "${golden}/smoke-d380.pcap"
head -n 66 "${golden}/smoke-d380.verbose.txt" | cat - "${work}/delays" | cmp - "${work}/out" || die "-v -d: the output is not equal"
run 0 -s -r "${work}/zero"
mv "${work}/out" "${work}/zero.txt"
run 0 -s -d -r "${work}/zero"
cmp "${work}/zero.txt" "${work}/out" || die "-d writes a text without an uplink"

# -a: two frames, then the first one again (an alarm), then the second one (normal). Its order needs
# 184 bits at 5 bits each second: 36.8 s on air, above the limit of 36 s.
python3 -B - "${golden}" >"${work}/alarms" <<'END'
import struct
import sys

sys.path.insert(0, sys.argv[1])
import make_samples as samples


def uplink(counter):
    packet = samples.changed(samples.UPLINK, **samples.payload(f"80 0050d100 00 {counter:02x}00 01 a1b2c3d4"))
    return samples.ipv4(samples.semtech(samples.PUSH_DATA, {"rxpk": [packet]}))


order = samples.ipv4(samples.semtech(samples.PULL_RESP, {"txpk": samples.changed(samples.ORDER, modu="FSK", datr=5)}), to_server=False)
frames = [(0, uplink(4)), (1, uplink(5)), (2, uplink(4)), (3, uplink(5)), (3.1, order), (3.2, samples.ipv4(samples.semtech(samples.TX_ACK)))]
data = struct.pack("<IHHiIII", 0xA1B2C3D4, 2, 4, 0, 0, 262144, samples.RAW)
for time, frame in frames:
    data += struct.pack("<IIII", samples.START + int(time), round(time % 1 * 1e6), len(frame), len(frame)) + frame
sys.stdout.buffer.write(data)
END
cat >"${work}/replay_line" <<'END'
   2.000000 ALARM REPLAY gw=d15c000000000001 addr=00d15000 fcnt=4 first=0.000000 newest=5
END
cat >"${work}/time_line" <<'END'
  40.800000 ALARM TX_TIME gw=d15c000000000001 band=868.0-868.6 used=36.800s limit=36s
END
cat >"${work}/alarm_end" <<'END'

Alarms: REPLAY 1, JOIN_BURST 0, TX_TIME 1
Highest transmit time in one hour
  865.0-868.0 MHz      0.000 s of  36 s
  868.0-868.6 MHz     36.800 s of  36 s
  869.4-869.65 MHz     0.000 s of 360 s
END
run 0 -a -r "${work}/alarms"
cat "${work}/replay_line" "${work}/time_line" | cmp - "${work}/out" || die "-a: $(cat "${work}/out")"
last_line_is "6 datagrams, 0 malformed; 5 packets, 0 malformed"
for option in v s d; do
    run 0 "-${option}" -r "${work}/alarms" -o "${work}/without.csv"
    mv "${work}/out" "${work}/text_${option}"
done
# With -v, the line of the alarm is directly after the one of its packet, and TX_TIME is at the end.
run 0 --alarms -v -r "${work}/alarms"
{
    head -n 3 "${work}/text_v"
    cat "${work}/replay_line"
    tail -n +4 "${work}/text_v"
    cat "${work}/time_line"
} | cmp - "${work}/out" || die "-a -v: $(cat "${work}/out")"
# With -s, the last lines are those of the alarms. The text of -d comes after them.
run 0 -a -s -r "${work}/alarms"
cat "${work}/replay_line" "${work}/time_line" "${work}/text_s" "${work}/alarm_end" | cmp - "${work}/out" || die "-a -s: $(cat "${work}/out")"
run 0 -a -s -d -o "${work}/with.csv" -r "${work}/alarms"
{
    cat "${work}/replay_line" "${work}/time_line" "${work}/text_s" "${work}/alarm_end"
    echo
    cat "${work}/text_d"
} | cmp - "${work}/out" || die "-a -s -d: $(cat "${work}/out")"
cmp "${work}/without.csv" "${work}/with.csv" || die "-a changes the CSV file"
state=0
"${program}" -a -r "${work}/alarms" >/dev/full 2>"${work}/err" || state=$?
[[ ${state} -eq 1 ]] || die "-a >/dev/full: exit code ${state}"
run 0 -a -r "${golden}/smoke-d380.pcap"
[[ ! -s ${work}/out ]] || die "-a writes a line without a sign: $(cat "${work}/out")"

# The limits of -R and -m. Without -o or -s, they have no effect. With R = 15 s, no
# order has an uplink, and the capture ends less than 16 s after the first uplink.
run 0 -r "${good}" -R 15 -m 1000
run 0 -r "${good}" --rx1-delay 15 --lead-time 0.007 --output "${work}/other.csv"
[[ $(sed -n 2p "${work}/other.csv") == *",NO_ORDER,0,,,,,,,0,0.007,15" ]] || die "-R 15 -m 0.007: $(sed -n 2p "${work}/other.csv")"
run 0 -r "${good}" -R 01 -m 1000.000 -s
grep -q "^Confirmed uplinks (R = 1 s, m = 1000.000 ms)$" "${work}/out" || die "-m 1000.000: $(cat "${work}/out")"
run 0 -r "${good}" -m 42.05 -s
grep -q "m = 42.050 ms" "${work}/out" || die "-m 42.05: $(cat "${work}/out")"

# A capture without an uplink: only the names of the columns.
run 0 -r "${work}/zero" -o "${work}/zero.csv"
[[ $(wc -l <"${work}/zero.csv") -eq 1 ]] || die "a file without a packet: $(cat "${work}/zero.csv")"

# Malformed datagrams at 0 s and 3 s, an uplink at 1 s: the first one gives the
# time 0, and the last one shows that the window RX2 is over.
python3 -B - "${golden}" >"${work}/around" <<'END'
import struct
import sys

sys.path.insert(0, sys.argv[1])
import make_samples as samples

short = samples.ipv4(b"x")
uplink = samples.ipv4(samples.semtech(samples.PUSH_DATA, {"rxpk": [samples.UPLINK]}))
data = struct.pack("<IHHiIII", 0xA1B2C3D4, 2, 4, 0, 0, 262144, samples.RAW)
for time, frame in ((0, short), (1, uplink), (3, short)):
    data += struct.pack("<IIII", samples.START + time, 0, len(frame), len(frame)) + frame
sys.stdout.buffer.write(data)
END
run 0 -r "${work}/around" -o "${work}/around.csv"
last_line_is "3 datagrams, 2 malformed (SHORT 2); 1 packets, 0 malformed"
[[ $(sed -n 2p "${work}/around.csv") == "1.000000,d15c000000000001,00d15000,0,1,4294967295,868.100000,SF7BW125,21,NO_ORDER,1,,,,,,,0,42.500,1" ]] || die "malformed datagrams: $(cat "${work}/around.csv")"

# A source that fails: the CSV file and the indicators show the packets before the failure.
run 1 -r "${work}/cut" -o "${work}/cut.csv" -s
[[ $(wc -l <"${work}/cut.csv") -eq 11 ]] || die "a file that is cut: $(wc -l <"${work}/cut.csv") lines of CSV"
grep -q "^Uplinks: 10, " "${work}/out" || die "a file that is cut: $(cat "${work}/out")"

# A stop signal during the reading of a file: the program shows the packets that it has, and says that the
# results are not complete. The output is a pipe that nobody reads, so the program cannot reach the end first.
{
    cat "${good}"
    for _ in {1..40}; do tail -c +25 "${good}"; done
} >"${work}/long"
mkfifo "${work}/stopped"
exec 4<>"${work}/stopped"
launch "${program}" -r "${work}/long" -v -o "${work}/stopped.csv" >"${work}/stopped"
sleep 0.3
kill -s INT "${pid}"
read_pipe "${work}/stopped" "${work}/out"
finish 1 "a stop during the reading of a file"
wait "${reader}"
lines=$(wc -l <"${work}/out")
[[ ${lines} -gt 0 && ${lines} -lt 1804 ]] || die "a stop during the reading of a file: ${lines} lines"
[[ $(head -n 1 "${work}/err") == "downlinkscope: a signal came before the end of the file: the results end here" ]] || die "a stop during the reading of a file: $(cat "${work}/err")"
[[ $(tail -n 1 "${work}/err") == "downlinkscope: ${lines} datagrams, "* ]] || die "a stop during the reading of a file: ${lines} lines: $(cat "${work}/err")"
[[ $(wc -l <"${work}/stopped.csv") -gt 10 ]] || die "a stop during the reading of a file: $(wc -l <"${work}/stopped.csv") lines of CSV"

# A stop signal after the last packet, when the program writes its results: nothing is lost. The file of -o is a
# pipe that nobody reads, and it is full after 64 KiB. The program ignores SIGTERM then (bit 14 of SigIgn).
{
    cat "${work}/long"
    for _ in {1..2}; do tail -c +25 "${work}/long"; done
} >"${work}/longer"
mkfifo "${work}/late"
exec 4<>"${work}/late"
"${program}" -r "${work}/longer" -o "${work}/late" 2>"${work}/err" 4>&- &
pid=$!
for _ in {1..200}; do
    ignored="$(sed -n 's/^SigIgn:[[:space:]]*//p' "/proc/${pid}/status" 2>/dev/null || true)"
    ((0x${ignored:-0} & 0x4000)) && break
    sleep 0.05
done
((0x${ignored:-0} & 0x4000)) || die "a stop during the writing: the program does not write its results"
sleep 0.3
kill -s TERM "${pid}"
kill -s INT "${pid}"
read_pipe "${work}/late" "${work}/late.csv"
finish 0 "a stop during the writing"
wait "${reader}"
[[ $(wc -l <"${work}/late.csv") -eq 1231 ]] || die "a stop during the writing: $(wc -l <"${work}/late.csv") lines of CSV, expected 1231"

# A list is full: one text, and the results end there. The program of this test has lists of 256 elements. -v and
# the alarms go on: who sends many messages must not stop them. 300 uplinks, then the frame 290 again.
short="$(dirname "${program}")/tests/downlinkscope"
readonly short
[[ -x ${short} ]] || die "${short} is missing: start this test with 'make test'"
python3 -B - "${golden}" >"${work}/many" <<'END'
import struct
import sys

sys.path.insert(0, sys.argv[1])
import make_samples as samples

data = struct.pack("<IHHiIII", 0xA1B2C3D4, 2, 4, 0, 0, 262144, samples.RAW)
for second, counter in enumerate([*range(300), 290]):
    packet = samples.changed(samples.UPLINK, **samples.payload(f"80 0050d100 00 {counter % 256:02x}{counter // 256:02x} 01 a1b2c3d4"))
    frame = samples.ipv4(samples.semtech(samples.PUSH_DATA, {"rxpk": [packet]}))
    data += struct.pack("<IIII", samples.START + second, 0, len(frame), len(frame)) + frame
sys.stdout.buffer.write(data)
END
run 0 -r "${work}/many" -v -a -o "${work}/all.csv"
mv "${work}/out" "${work}/many.txt"
grep -q "^ 300.000000 ALARM REPLAY " "${work}/many.txt" || die "many uplinks: $(tail -n 2 "${work}/many.txt")"
full() { # DATAGRAMS ARGUMENTS
    local state=0 datagrams="$1"
    shift
    "${short}" -r "${work}/many" "$@" -o "${work}/full.csv" >"${work}/out" 2>"${work}/err" || state=$?
    [[ ${state} -eq 1 ]] || die "a full list, $*: exit code ${state}"
    [[ $(cat "${work}/err") == "downlinkscope: 256 uplinks, orders, PUSH_DATA or reports are the maximum: the results end here
downlinkscope: ${datagrams} datagrams, 0 malformed; ${datagrams} packets, 0 malformed" ]] || die "a full list, $*: $(cat "${work}/err")"
    head -n 257 "${work}/all.csv" | cut -d , -f 1-9 | cmp - <(cut -d , -f 1-9 "${work}/full.csv") || die "a full list, $*: the CSV file does not have the first 256 uplinks"
    count=$((count + 1))
}
full 257 -s
grep -q "^Uplinks: 256, " "${work}/out" || die "a full list: $(head -n 1 "${work}/out")"
full 301 -v -a
cmp "${work}/many.txt" "${work}/out" || die "a full list stops the output of -v or -a"

# Each of the lists can be full alone: 257 orders without an uplink, or two PUSH_DATA with 510 uplinks.
python3 -B - "${golden}" "${work}" <<'END'
import pathlib
import struct
import sys

sys.path.insert(0, sys.argv[1])
import make_samples as samples

order = samples.ipv4(samples.semtech(samples.PULL_RESP, {"txpk": samples.ORDER}), to_server=False)
uplinks = samples.ipv4(samples.semtech(samples.PUSH_DATA, {"rxpk": [samples.UPLINK] * 255}))
for name, frame, number in ("orders", order, 257), ("uplinks", uplinks, 2):
    data = struct.pack("<IHHiIII", 0xA1B2C3D4, 2, 4, 0, 0, 262144, samples.RAW)
    for second in range(number):
        data += struct.pack("<IIII", samples.START + second, 0, len(frame), len(frame)) + frame
    pathlib.Path(sys.argv[2], f"{name}.pcap").write_bytes(data)
END
for name in orders uplinks; do
    state=0
    "${short}" -r "${work}/${name}.pcap" -s >"${work}/out" 2>"${work}/err" || state=$?
    [[ ${state} -eq 1 ]] || die "257 ${name}: exit code ${state}"
    [[ $(head -n 1 "${work}/err") == "downlinkscope: 256 uplinks, orders, PUSH_DATA or reports are the maximum: the results end here" ]] || die "257 ${name}: $(cat "${work}/err")"
    run 0 -r "${work}/${name}.pcap" -s
    count=$((count + 1))
done

# The file of -o cannot be written: at the start, or at the end.
refuse 1 "${work}/absent/file: No such file" -r "${good}" -v -o "${work}/absent/file"
run 1 -r "${good}" -o /dev/full
[[ $(head -n 1 "${work}/err") == "downlinkscope: cannot write /dev/full" ]] || die "-o /dev/full: $(cat "${work}/err")"
last_line_is "44 datagrams, 0 malformed; 20 packets, 0 malformed"

# A wrong source does not empty the file of -o, and -o does not empty its own source.
echo "old" >"${work}/keep"
refuse 1 "${work}/absent: No such file" -r "${work}/absent" -o "${work}/keep"
[[ $(cat "${work}/keep") == "old" ]] || die "a wrong source empties the file of -o"
cp "${good}" "${work}/source"
ln -s source "${work}/link"
refuse 1 "same file" -r "${work}/source" -o "${work}/link"
cmp "${good}" "${work}/source" || die "-o empties the file of -r"

# The file of -o is also the standard output: two texts from the same position. The same device is correct.
state=0
# shellcheck disable=SC2094  # the same file two times is the test
"${program}" -r "${good}" -s -o "${work}/twice" >"${work}/twice" 2>"${work}/err" || state=$?
[[ ${state} -eq 1 && ! -s ${work}/twice ]] || die "-o is the standard output: exit code ${state}"
[[ $(cat "${work}/err") == "downlinkscope: ${work}/twice is also the standard output" ]] || die "-o is the standard output: $(cat "${work}/err")"
"${program}" -r "${good}" -s -o /dev/null >/dev/null 2>"${work}/err" || die "-o /dev/null >/dev/null: $(cat "${work}/err")"

# An older file of -o that is longer: nothing of it stays.
head -c 100000 /dev/zero >"${work}/older"
run 0 -r "${good}" -o "${work}/older"
run 0 -r "${good}" -o "${work}/newer"
cmp "${work}/older" "${work}/newer" || die "the older content of the file of -o is still there"

# A wrong value of -R: one line says it. The option -v alone does not link, so it cannot know it.
run 0 -r "${good}" -s -R 5
[[ $(head -n 1 "${work}/err") == "downlinkscope: 10 orders come 1 s after an uplink of their device, and R is 5 s: check -R" ]] || die "-R 5: $(cat "${work}/err")"
last_line_is "44 datagrams, 0 malformed; 20 packets, 0 malformed"

# R is one second too short: each order for RX1 comes 2 s after its uplink, so all of them are for RX2.
run 0 -r "${golden}/orders-r5.pcap" -s -R 4
[[ $(head -n 1 "${work}/err") =~ ^"downlinkscope: "[1-9][0-9]*" orders come 5 s after an uplink of their device, and R is 4 s: check -R, or the server uses only RX2"$ ]] || die "-R 4: $(cat "${work}/err")"
for options in "-s -R 1" "-v -R 5"; do
    read -r -a arguments <<<"${options}"
    run 0 -r "${good}" "${arguments[@]}"
    [[ $(wc -l <"${work}/err") -eq 1 ]] || die "${options}: $(cat "${work}/err")"
done

# Without the right to capture: the text says how to give it. If the user did this, the program has the right: a copy
# of its file does not have it.
if [[ $(id -u) -ne 0 ]]; then
    state=0
    cp "${program}" "${work}/plain"
    timeout 60 "${work}/plain" -i lo >"${work}/out" 2>"${work}/err" || state=$?
    [[ ${state} -eq 1 ]] || die "no right: exit code ${state}: $(cat "${work}/err")"
    grep -q "setcap cap_net_raw" "${work}/err" || die "no right: $(cat "${work}/err")"
    count=$((count + 1))
fi

echo "cli: ${count} calls: PASS"

if unshare --map-root-user --net true 2>/dev/null; then
    unshare --map-root-user --net bash "$0" "${program}" inside
    echo "tests/cli.sh: the rights with sudo, with setcap and with a set-user-ID file (this part needs sudo)" >>"${DLS_NOT_TESTED:-/dev/null}"
elif sudo -n unshare --net true 2>/dev/null; then
    sudo -n unshare --net bash "$0" "${program}" inside
else
    echo "cli: SKIPPED: this computer permits no private network namespace"
    echo "tests/cli.sh: the live capture (it needs a private network namespace)" >>"${DLS_NOT_TESTED:-/dev/null}"
fi
