#!/usr/bin/env bash
#
# engine.sh - private Docker Engine for the bench on a WSL 2 computer.
#
# Use it only where the command 'docker' belongs to Docker Desktop. Docker
# Desktop cannot publish a port on the address of the bench network, and a
# normal Docker Engine in the same WSL distribution conflicts with it. This
# engine stays separate: files in /opt/dls-docker, data in
# /var/lib/dls-docker, socket /run/dls-docker.sock. It does not start by
# itself. bench.sh uses it when the socket exists.
#
# Usage: sudo bench/engine.sh <command>
#   install   download the signed packages of the Docker repository, unpack
#             them in /opt/dls-docker, write the service file
#   start     start the engine and wait for its answer
#   stop      stop the engine and keep the data
#   status    show the state and the exact versions
#   remove    stop the engine and DELETE its files and its data

set -euo pipefail
export LC_ALL=C

readonly ROOT_DIR="/opt/dls-docker"
readonly DATA_DIR="/var/lib/dls-docker"
readonly SOCKET="/run/dls-docker.sock"
readonly UNIT="dls-docker.service"
readonly UNIT_FILE="/etc/systemd/system/${UNIT}"
readonly REPOSITORY="https://download.docker.com/linux/debian"
# The same engine version as the other bench machine.
readonly PACKAGES=(
    "docker-ce=5:29.9.2-1~debian.13~trixie"
    "docker-ce-cli=5:29.9.2-1~debian.13~trixie"
    "containerd.io=2.4.2-3~debian.13~trixie"
    "docker-compose-plugin=5.8.1-1~debian.13~trixie"
)

die() {
    echo "engine.sh: error: $*" >&2
    exit 1
}

usage() {
    sed -n '3,20p' "$0" | sed 's/^# \{0,1\}//'
}

docker_private() {
    DOCKER_HOST="unix://${SOCKET}" DOCKER_CONFIG="${ROOT_DIR}/config" "${ROOT_DIR}/root/usr/bin/docker" "$@"
}

# The packages come from the official repository. apt checks their signature.
# A private apt configuration is used, so the system configuration and the
# list of installed packages do not change.
download_packages() {
    local work="$1" package
    install -d -m 0755 "${work}/lists/partial" "${work}/cache/archives/partial" "${work}/debs"
    curl -fsSL "${REPOSITORY}/gpg" -o "${work}/docker.asc"
    echo "deb [arch=amd64 signed-by=${work}/docker.asc] ${REPOSITORY} trixie stable" >"${work}/docker.list"
    local apt=(apt-get -qq -o "Dir::Etc::sourcelist=${work}/docker.list" -o "Dir::Etc::sourceparts=/dev/null"
        -o "Dir::State::lists=${work}/lists" -o "Dir::Cache=${work}/cache" -o "APT::Sandbox::User=root")
    "${apt[@]}" update
    (cd "${work}/debs" && "${apt[@]}" download "${PACKAGES[@]}")
    for package in "${work}"/debs/*.deb; do
        dpkg-deb -x "${package}" "${ROOT_DIR}/root"
    done
}

write_configuration() {
    local group="$1"
    install -d -m 0755 "${ROOT_DIR}/config/cli-plugins"
    ln -sfn "${ROOT_DIR}/root/usr/libexec/docker/cli-plugins/docker-compose" "${ROOT_DIR}/config/cli-plugins/docker-compose"
    echo '{}' >"${ROOT_DIR}/config/config.json"
    cat >"${ROOT_DIR}/daemon.json" <<JSON
{
  "hosts": ["unix://${SOCKET}"],
  "group": "${group}",
  "data-root": "${DATA_DIR}",
  "exec-root": "/run/dls-docker",
  "pidfile": "/run/dls-docker.pid"
}
JSON
    cat >"${UNIT_FILE}" <<UNIT
[Unit]
Description=Private Docker Engine of the DownlinkScope bench
After=network-online.target

[Service]
Type=notify
Environment=PATH=${ROOT_DIR}/root/usr/bin:/usr/sbin:/usr/bin:/sbin:/bin
ExecStart=${ROOT_DIR}/root/usr/bin/dockerd --config-file ${ROOT_DIR}/daemon.json
Delegate=yes
KillMode=process
LimitNOFILE=1048576
TasksMax=infinity
UNIT
    systemctl daemon-reload
}

cmd_install() {
    [[ -n ${SUDO_GID:-} && ${SUDO_GID} != "0" ]] || die "start this command with sudo from your normal account"
    [[ "$(uname -m)" == "x86_64" ]] || die "only x86_64 is supported"
    grep -q '^VERSION_CODENAME=trixie$' /etc/os-release || die "only Debian 13 (trixie) is supported"
    [[ -d /run/systemd/system ]] || die "systemd does not run. Set 'systemd=true' in /etc/wsl.conf."
    command -v curl >/dev/null || apt-get install -y -qq curl ca-certificates
    # Docker Engine needs the command iptables to publish ports.
    command -v iptables >/dev/null || apt-get install -y -qq iptables
    systemctl stop "${UNIT}" 2>/dev/null || true
    rm -rf "${ROOT_DIR}"
    install -d -m 0755 "${ROOT_DIR}/root"
    local work
    work="$(mktemp -d /tmp/dls-engine.XXXXXX)"
    download_packages "${work}"
    rm -rf "${work}"
    write_configuration "$(getent group "${SUDO_GID}" | cut -d: -f1)"
    echo "engine installed in ${ROOT_DIR}. Nothing changed for Docker Desktop."
}

cmd_start() {
    [[ -f ${UNIT_FILE} ]] || die "the engine is not installed. Run 'sudo bench/engine.sh install'."
    systemctl start "${UNIT}" || {
        journalctl -u "${UNIT}" -n 20 --no-pager >&2
        die "the engine did not start. Its last log lines are above."
    }
    echo "engine ready: Docker $(docker_private version --format '{{.Server.Version}}')"
}

cmd_stop() {
    systemctl stop "${UNIT}"
    echo "engine stopped, data kept"
}

cmd_status() {
    [[ -f ${UNIT_FILE} ]] || {
        echo "engine: not installed"
        return 0
    }
    echo "engine: $(systemctl is-active "${UNIT}" || true)"
    [[ -S ${SOCKET} ]] || return 0
    docker_private version --format 'Docker {{.Server.Version}}{{range .Server.Components}}, {{.Name}} {{.Version}}{{end}}'
    docker_private compose version
}

cmd_remove() {
    systemctl stop "${UNIT}" 2>/dev/null || true
    rm -f "${UNIT_FILE}" "${SOCKET}"
    systemctl daemon-reload
    rm -rf "${ROOT_DIR}" "${DATA_DIR}" /run/dls-docker
    echo "engine removed. Run 'wsl --shutdown' in PowerShell to remove its last network rules."
}

main() {
    [[ $# -eq 1 ]] || {
        usage
        exit 2
    }
    [[ ${EUID} -eq 0 ]] || die "this command needs root rights (use sudo)"
    case "$1" in
    install) cmd_install ;;
    start) cmd_start ;;
    stop) cmd_stop ;;
    status) cmd_status ;;
    remove) cmd_remove ;;
    *) die "unknown command: $1 (see the head of this file)" ;;
    esac
}

main "$@"
