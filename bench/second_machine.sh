#!/usr/bin/env bash
#
# second_machine.sh - repeat the work on another computer (docs/spec/SPEC.md: experiment E6, section 18).
#
# Usage: bash bench/second_machine.sh check
#          without Docker and without root rights, about 5 minutes: build, tests, then the predictions,
#          the tables and the figures again from data/. Each file of data/ must stay the same, byte for byte
#        bash bench/second_machine.sh measure [MAX_RUNS]
#          the test bench, one short measurement, then E6: 84 runs, about 3 hours. It needs Docker, and sudo
#          for the network. MAX_RUNS stops it after this number of runs, for a trial. The same command
#          continues after a stop. Start it in tmux: the connection to the computer can then end
#
# The output of each step goes to results/second-machine/. The script stops at the first step that fails.

set -euo pipefail
export LC_ALL=C

cd "$(dirname "${BASH_SOURCE[0]}")/.."

readonly OUT="results/second-machine"
readonly PYTHON="bench/.venv/bin/python"
readonly NETNS_COPY="/usr/local/sbin/dls-netns"
KEEP_SUDO=""
CAMPAIGN=""
IS_BENCH_USED=false
# tc is there, and the PATH of a normal user of Debian does not have this folder.
export PATH="${PATH}:/usr/sbin:/sbin"

die() {
    echo "second_machine.sh: error: $*" >&2
    exit 1
}

# step NAME COMMAND...: the output goes to a file. After a failure, its last lines are on the screen. The command is not
# the condition of an 'if': there, bash ignores 'set -e', and a function continues after a command that failed.
step() {
    local name="$1" log from="${SECONDS}" code
    log="${OUT}/$(tr -c 'a-z0-9\n' '-' <<<"${name}").log"
    shift
    printf '%-58s' "${name}"
    set +e
    (
        set -e
        "$@"
    ) >"${log}" 2>&1
    code=$?
    set -e
    if ((code == 0)); then
        echo "ok, $((SECONDS - from)) s"
    else
        echo "FAILED"
        tail -n 15 "${log}" >&2
        die "step '${name}'. Its complete output is in ${log}"
    fi
}

# need PROGRAM...
need() {
    local program missing=()
    for program in "$@"; do
        command -v "${program}" >/dev/null || missing+=("${program}")
    done
    ((${#missing[@]} == 0)) || die "these programs are missing: ${missing[*]} (README.md and bench/README.md have the packages)"
}

machine() {
    uname -srm
    sed -n 's/^PRETTY_NAME=//p' /etc/os-release
    awk -F ': *' '/^model name/ { print $2; exit }' /proc/cpuinfo
    cc --version | sed -n 1p
    python3 --version
    git log -1 --format='commit %H' 2>/dev/null || echo "no commit: this is an archive"
    date -u +'%FT%TZ'
}

python_libraries() {
    "${PYTHON}" -c 'import chirpstack_api, grpc, matplotlib' 2>/dev/null && return 0
    python3 -m venv bench/.venv
    "${PYTHON}" -m pip install -r bench/requirements.lock
}

check() {
    need cc make pkg-config python3 jq git # git: the tests of the scripts use it
    step "computer" machine
    step "build" make all bench-lib
    step "python libraries" python_libraries # before the tests: they use this environment if it exists
    step "tests" make test
    step "predictions, tables and figures again from data" make reproduce
    step "each file of data is the same" make check-data
    echo "check: PASS. The computer and the version are in ${OUT}/computer.log"
}

# tcpdump makes its file as root. On a network share (NFS), root often has no right to write, also with sudo.
folder_for_root() {
    local file="${OUT}/.root"
    sudo touch "${file}" || die "root cannot write in this folder: it is probably on a network share (NFS). Make the clone on a disk of this computer"
    rm -f "${file}"
}

# The routes of the bench would hide a part of a larger network, for example of a VPN with 10.10.0.0/16.
free_addresses() {
    local network routes
    for network in 10.10.1.0/24 10.10.2.0/24; do
        routes="$(ip -4 route show match "${network}")"
        routes="$(sed '/^default /d' <<<"${routes}")"
        [[ -z ${routes} ]] || die "this computer already uses the addresses ${network} of the bench. Disconnect the VPN or this network: ${routes}"
    done
}

network() {
    if [[ -e ${NETNS_COPY} ]] && ! cmp -s bench/netns.sh "${NETNS_COPY}"; then
        sudo install -o root -g root -m 0755 bench/netns.sh "${NETNS_COPY}"
    fi
    if [[ $(sudo bench/netns.sh status) != *"topology: up"* ]]; then
        free_addresses
        sudo bench/netns.sh up --delay 100
    fi
    sudo bench/netns.sh set --delay 100
    sudo bench/netns.sh verify
    sudo bench/netns.sh set --delay 0
}

# After a failed start, the old containers can have no network: 'down' removes them and keeps the data.
server() {
    bench/bench.sh up || { bench/bench.sh down && bench/bench.sh up; }
    [[ -s bench/.api_key ]] || bench/bench.sh apikey
    "${PYTHON}" bench/provision.py --devices 8
    bench/bench.sh versions
}

# Ten answers in RX1 at 0 ms, and ten in RX2 at 380 ms
smoke() {
    local output
    output="$(bench/run.sh smoke 2>&1)" || {
        echo "${output}"
        return 1
    }
    echo "${output}"
    [[ ${output} == *"'RX1': 10, 'RX2': 0"* && ${output} == *"'RX1': 0, 'RX2': 10"* ]]
}

keep_sudo() {
    sudo -v || die "the network of the bench needs root rights"
    while sleep 50; do sudo -n -v || exit 0; done >/dev/null 2>&1 & # else its sleep keeps the output open after the end
    KEEP_SUDO=$!
}

# At the end of measure, also after an error or a signal. campaign.py puts the delay back to 0 before it ends.
leave() {
    if [[ -n ${CAMPAIGN} ]]; then
        kill "${CAMPAIGN}" 2>/dev/null || true
        wait "${CAMPAIGN}" 2>/dev/null || true
    fi
    kill "${KEEP_SUDO}" 2>/dev/null || true
    ! ${IS_BENCH_USED} || echo "The network and the server of the bench stay on this computer. To stop them: bench/bench.sh down, then sudo bench/netns.sh down"
}

measure() {
    local runs=0 planned changes
    need cc make pkg-config python3 git docker jq tcpdump ip tc ping sudo openssl curl
    docker info >/dev/null 2>&1 || die "Docker does not answer. Is this user in the group 'docker'?"
    docker compose version >/dev/null 2>&1 || die "Docker has no Compose plugin"
    changes="$(git status --porcelain -- bench src include third_party Makefile)" || die "this folder is not a clone of git: the runs keep the commit"
    [[ -z ${changes} ]] || die "the code has changes that are not committed"
    keep_sudo
    trap leave EXIT
    step "computer" machine
    step "root can write in this folder" folder_for_root
    step "build" make all bench-lib
    step "python libraries" python_libraries
    IS_BENCH_USED=true
    step "network of the bench, round trip of 200 ms" network
    step "server, key and devices" server
    step "short measurement at 0 and 380 ms" smoke
    planned="$(($(wc -l <bench/campaigns/e6.csv) - 1))"
    echo "campaign e6: ${planned} runs of 2 minutes. The lines below come from bench/campaign.py"
    bench/run.sh campaign e6 "$@" & # with its number, leave can stop it
    CAMPAIGN=$!
    wait "${CAMPAIGN}"
    CAMPAIGN=""
    [[ ! -s results/e6/runs.csv ]] || runs="$(($(wc -l <results/e6/runs.csv) - 1))"
    if ((runs < planned)); then
        echo "measure: ${runs} of ${planned} runs. The same command continues"
        return 0
    fi
    step "copy to data" bench/run.sh store results/e6
    python3 bench/second_machine.py
    tar -czf "${OUT}/e6.tar.gz" data/e6 "${OUT}"/*.log
    echo "measure: done. Copy ${OUT}/e6.tar.gz to the first computer"
}

[[ ${EUID} -ne 0 ]] || die "start it as a normal user"
mkdir -p "${OUT}"
case "${1:-}" in
check) check ;;
measure) measure "${@:2}" ;;
*)
    sed -n '5,13p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
    exit 2
    ;;
esac
