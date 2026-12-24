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

# Wrong options.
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

echo "cli: ${count} calls: PASS"
