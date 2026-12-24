#!/usr/bin/env bash
#
# check.sh - compare the program with the reference files of this folder.
#
# Usage: tests/golden/check.sh PROGRAM [COUNT]      (default: 2000 random datagrams)

set -euo pipefail

readonly program="${1:?usage: check.sh PROGRAM [COUNT]}"
here="$(dirname "${BASH_SOURCE[0]}")"
readonly here
work="$(mktemp -d)"
trap 'rm -rf "${work:?}"' EXIT

fail() {
    echo "golden: FAIL: $*" >&2
    exit 1
}

# 1. The files of the folder agree with each other.
python3 "${here}/make_samples.py" "${work}"
for sample in "${work}"/*.pcap; do
    cmp "${sample}" "${here}/$(basename "${sample}")" || fail "make_samples.py does not build the same file"
done
count=0
for capture in "${here}"/*.pcap; do
    text="${capture%.pcap}.verbose.txt"
    python3 "${here}/reader.py" "${capture}" | cmp - "${text}" || fail "the reader does not give ${text}"
    # 2. The program gives the same text, last line included.
    state=0
    "${program}" -r "${capture}" -v >"${work}/ours.txt" 2>&1 || state=$?
    if ! cmp -s "${work}/ours.txt" "${text}"; then
        diff "${text}" "${work}/ours.txt" | head -n 6 >&2 || true
        fail "${capture}: the output is different ('<' is the reference)"
    fi
    [[ ${state} -eq 0 ]] || fail "${capture}: exit code ${state}"
    count=$((count + 1))
done
echo "golden: ${count} reference captures: PASS"

# 3. Random captures.
python3 "${here}/compare.py" "${program}" "${2:-2000}"
