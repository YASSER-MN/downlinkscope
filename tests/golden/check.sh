#!/usr/bin/env bash
#
# check.sh - compare the program with the reference files of this folder.
#
# Usage: tests/golden/check.sh PROGRAM [COUNT [RUNS]]
# Default: 2000 random datagrams for the display, 10 random captures for the linking.
# A file NAME.options has the options -R and -m of the capture NAME.pcap.

set -euo pipefail

readonly program="${1:?usage: check.sh PROGRAM [COUNT [RUNS]]}"
here="$(dirname "${BASH_SOURCE[0]}")"
readonly here
work="$(mktemp -d)"
trap 'rm -rf "${work:?}"' EXIT

fail() {
    echo "golden: FAIL: $*" >&2
    exit 1
}

same() { # reference text, output of the program, name
    cmp -s "$1" "$2" && return
    diff "$1" "$2" | head -n 6 >&2 || true
    fail "$3 is different ('<' is the reference)"
}

# 1. The files of the folder agree with each other.
python3 "${here}/make_samples.py" "${work}"
for sample in "${work}"/*.pcap; do
    cmp "${sample}" "${here}/$(basename "${sample}")" || fail "make_samples.py does not build the same file"
done
count=0
for capture in "${here}"/*.pcap; do
    name="${capture%.pcap}"
    read -r -a options < <(cat "${name}.options" 2>/dev/null || echo "-R 1 -m 42.5")
    python3 "${here}/reader.py" "${capture}" | cmp - "${name}.verbose.txt" || fail "reader.py does not give ${name}.verbose.txt"
    python3 "${here}/linker.py" csv "${capture}" "${options[@]}" | cmp - "${name}.expected.csv" || fail "linker.py: ${name}.expected.csv"
    python3 "${here}/linker.py" summary "${capture}" "${options[@]}" | cmp - "${name}.summary.txt" || fail "linker.py: ${name}.summary.txt"

    # 2. The program gives the same texts.
    "${program}" -r "${capture}" -v >"${work}/verbose.txt" 2>&1 || fail "${capture}: exit code $?"
    same "${name}.verbose.txt" "${work}/verbose.txt" "${capture}: the output of -v"
    "${program}" -r "${capture}" -o "${work}/table.csv" -s "${options[@]}" >"${work}/summary.txt" 2>"${work}/last.txt" ||
        fail "${capture}: exit code $?"
    same "${name}.expected.csv" "${work}/table.csv" "${capture}: the CSV file"
    same "${name}.summary.txt" "${work}/summary.txt" "${capture}: the output of -s"
    count=$((count + 1))
done
echo "golden: ${count} reference captures, 3 texts for each one: PASS"

# 3. Random captures.
python3 "${here}/compare.py" "${program}" "${2:-2000}"
python3 "${here}/compare_links.py" "${program}" "${3:-10}"
