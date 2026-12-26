#!/usr/bin/env bash
#
# elora.sh - the emulator ELoRa and the second server of the bench (experiment E18).
#
# Usage: bench/elora.sh <command>
#   build     get ns-3 and ELoRa, each one at a fixed commit, and compile the example for
#             The Things Stack (first time: some minutes, 250 MB in bench/elora/.build)
#   pilot4    one run of 2 minutes for each delay: a trial, not a result
#   e18       the twelve runs of the experiment, about 65 minutes. Result: data/e18
#   versions  print the two commits
#
# Needs: g++, cmake, git, python3 and the headers of libcurl. The server must run (tts.sh up). No root
# rights: link.py starts the emulator in a private network namespace.

set -euo pipefail
export LC_ALL=C

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
readonly ROOT
readonly BUILD="${ROOT}/bench/elora/.build"
readonly NS3="${BUILD}/ns-3" ELORA="${BUILD}/ns-3/contrib/elora"
readonly NS3_URL="https://github.com/nsnam/ns-3-dev-git.git"
readonly NS3_COMMIT="418210e8914e9f6bcb5cddbcc94a2cecb7853b68" # tag ns-3.49
readonly ELORA_URL="https://github.com/Orange-OpenSource/elora.git"
readonly ELORA_COMMIT="f4c19837c83f41e4f3506440014b9f310042c9ab" # version 0.3.0 for ns-3.49, 10 December 2026
readonly JOBS=4 # one compiler needs up to 1 GB

die() {
    echo "elora.sh: error: $*" >&2
    exit 1
}

# Ubuntu 24.04 and later do not permit it to a normal user. Without this check, each run fails without a clear reason.
need_namespace() {
    unshare --map-root-user --net true 2>/dev/null ||
        die "this computer permits no private network namespace to a normal user, and the emulator needs one. On Ubuntu, this command permits it until the next restart: sudo sysctl kernel.apparmor_restrict_unprivileged_userns=0"
}

# fetch URL COMMIT FOLDER: one commit without its history and without its documentation. The commit is also the
# checksum of all the files.
fetch() {
    [[ "$(git -C "$3" rev-parse HEAD 2>/dev/null)" == "$2" ]] && return
    git init --quiet "$3"
    git -C "$3" sparse-checkout set --no-cone '/*' '!/doc/' '!/*.md'
    git -C "$3" fetch --quiet --depth 1 "$1" "$2"
    git -C "$3" checkout --quiet --detach "$2"
}

cmd_build() {
    local tool
    need_namespace
    for tool in g++ cmake git python3; do
        command -v "${tool}" >/dev/null || die "${tool} is not installed"
    done
    echo '#include <curl/curl.h>' | g++ -E -x c++ - >/dev/null 2>&1 || die "the headers of libcurl are not installed (libcurl4-openssl-dev)"
    [[ -r /dev/net/tun && -w /dev/net/tun ]] || die "this user cannot open /dev/net/tun"
    mkdir -p "${NS3}"
    fetch "${NS3_URL}" "${NS3_COMMIT}" "${NS3}"
    mkdir -p "${ELORA}"
    fetch "${ELORA_URL}" "${ELORA_COMMIT}" "${ELORA}"
    cd "${NS3}"
    ./ns3 configure --build-profile=optimized --enable-examples --disable-werror --enable-modules='elora;tap-bridge' >"${BUILD}/configure.log" 2>&1 ||
        die "configure failed: ${BUILD}/configure.log"
    ./ns3 build -j "${JOBS}" elora-tts-example tap-creator >"${BUILD}/build.log" 2>&1 || die "the compilation failed: ${BUILD}/build.log"
    cmd_versions
}

# is_original NAME FOLDER COMMIT: the folder has exactly the files of this commit. After an interrupted 'build', git
# answers with the commit of the folder above, so this is a check and not only a text.
is_original() {
    [[ "$(git -C "$2" rev-parse HEAD 2>/dev/null)" == "$3" ]] || die "$1 is not at its commit. Run 'bench/elora.sh build' again."
    [[ -z "$(git -C "$2" status --porcelain --untracked-files=no)" ]] || die "the files of $1 are modified"
    echo "$1 $(cat "$2/VERSION") $3"
}

cmd_versions() {
    [[ -d ${ELORA} ]] || die "no emulator. Run 'bench/elora.sh build' first."
    is_original ns-3 "${NS3}" "${NS3_COMMIT}"
    is_original ELoRa "${ELORA}" "${ELORA_COMMIT}"
    [[ -z "$(git -C "${ELORA}" status --porcelain)" ]] || die "ELoRa has new files"
}

cmd_run() {
    need_namespace
    make -q -C "${ROOT}" all >/dev/null 2>&1 || die "the build of downlinkscope is old or missing. Run 'make' first."
    cmd_versions
    exec python3 "${ROOT}/bench/elora/experiment.py" "$1"
}

main() {
    case "${1:-}" in
    build) cmd_build ;;
    pilot4 | e18) cmd_run "$1" ;;
    versions) cmd_versions ;;
    *)
        sed -n '3,14p' "$0" | sed 's/^# \{0,1\}//'
        exit 2
        ;;
    esac
}

main "$@"
