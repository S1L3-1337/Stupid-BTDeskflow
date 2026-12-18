#!/usr/bin/env bash
# pan-test.sh — bring up a direct Bluetooth PAN link between two Linux machines
# so stock Deskflow can run over Bluetooth instead of Wi-Fi.
#
# One machine is the "server" (Bluetooth group-network owner), the other is
# the "client". Needs: bluez-tools (bt-network), iproute2, bluez.
#
#   sudo ./pan-test.sh server            # on the machine that will run Deskflow server
#   sudo ./pan-test.sh client <BT-MAC>   # on the other machine, MAC of the server
#   ./pan-test.sh status
#   sudo ./pan-test.sh down
#
# Then: Deskflow server on this machine (listens on 24800), Deskflow client
# configured with 10.55.0.1 as the server address.
set -euo pipefail

BRIDGE="br-btkvm"
SERVER_IP="10.55.0.1"
CLIENT_IP="10.55.0.2"
PREFIX="24"
DESKFLOW_PORT="24800"
LOG_DIR="${XDG_RUNTIME_DIR:-/tmp}"
SERVER_LOG="$LOG_DIR/btkvm-pan-server.log"
CLIENT_LOG="$LOG_DIR/btkvm-pan-client.log"

die() { echo "pan-test: $*" >&2; exit 1; }

require_root() {
    if [ "$(id -u)" -ne 0 ]; then
        exec sudo --preserve-env=XDG_RUNTIME_DIR "$0" "$@"
    fi
}

need_tools() {
    command -v bt-network >/dev/null 2>&1 || \
        die "bt-network not found. Install bluez-tools (Fedora: sudo dnf install bluez-tools)"
    modprobe bnep 2>/dev/null || true
    bluetoothctl power on >/dev/null 2>&1 || true
}

open_firewall() {
    if command -v firewall-cmd >/dev/null 2>&1 && firewall-cmd --state >/dev/null 2>&1; then
        firewall-cmd -q --add-port="${DESKFLOW_PORT}/tcp" 2>/dev/null || true
        [ -n "${1:-}" ] && firewall-cmd -q --zone=trusted --add-interface="$1" 2>/dev/null || true
    fi
}

cmd_server() {
    need_tools
    if ! ip link show "$BRIDGE" >/dev/null 2>&1; then
        ip link add "$BRIDGE" type bridge
    fi
    ip addr replace "${SERVER_IP}/${PREFIX}" dev "$BRIDGE"
    ip link set "$BRIDGE" up
    open_firewall "$BRIDGE"

    pkill -f "bt-network -s gn ${BRIDGE}" 2>/dev/null || true
    sleep 0.3
    nohup bt-network -s gn "$BRIDGE" >"$SERVER_LOG" 2>&1 &
    sleep 1

    local mac
    mac="$(bluetoothctl list 2>/dev/null | awk 'NR==1{print $2}')"
    echo "PAN server up on ${BRIDGE} (${SERVER_IP}).  log: ${SERVER_LOG}"
    echo "This machine's Bluetooth MAC: ${mac:-unknown}"
    echo
    echo "On the other machine run:"
    echo "    sudo ./pan-test.sh client ${mac:-<server-bt-mac>}"
    echo
    echo "Then start Deskflow server on this machine and set the client's"
    echo "server address to ${SERVER_IP}."
    echo "Stop with: sudo ./pan-test.sh down"
}

cmd_client() {
    local mac="${1:-}"
    [ -n "$mac" ] || die "usage: sudo $0 client <server-bt-mac>"
    need_tools

    pkill -f "bt-network -c ${mac} gn" 2>/dev/null || true
    sleep 0.3
    nohup bt-network -c "$mac" gn >"$CLIENT_LOG" 2>&1 &

    echo "connecting PAN client to ${mac} ..."
    local i
    for i in $(seq 1 40); do
        ip link show bnep0 >/dev/null 2>&1 && break
        sleep 0.5
    done
    if ! ip link show bnep0 >/dev/null 2>&1; then
        echo "pan-test: bnep0 did not appear. log:" >&2
        cat "$CLIENT_LOG" >&2 || true
        exit 1
    fi

    ip addr replace "${CLIENT_IP}/${PREFIX}" dev bnep0
    ip link set bnep0 up
    open_firewall

    echo "PAN client up on bnep0 (${CLIENT_IP}). Testing link to ${SERVER_IP}:"
    if ping -c 3 -W 2 "$SERVER_IP"; then
        echo
        echo "Link OK. Start Deskflow client and use ${SERVER_IP} as the server address."
    else
        echo "pan-test: ping to ${SERVER_IP} failed (server not running yet? firewall?)" >&2
        exit 1
    fi
}

cmd_status() {
    echo "--- ${BRIDGE}"; ip -br addr show "$BRIDGE" 2>/dev/null || echo "  (absent)"
    echo "--- bnep0";      ip -br addr show bnep0      2>/dev/null || echo "  (absent)"
    echo "--- bt-network"; pgrep -af bt-network || echo "  not running"
    echo "--- ping ${SERVER_IP}"
    if ping -c 1 -W 2 "$SERVER_IP" >/dev/null 2>&1; then
        echo "  reachable"
    else
        echo "  unreachable"
    fi
}

cmd_down() {
    pkill -f "bt-network -s gn ${BRIDGE}" 2>/dev/null || true
    pkill -f "bt-network -c .* gn" 2>/dev/null || true
    ip link del "$BRIDGE" 2>/dev/null || true
    echo "stopped bt-network and removed ${BRIDGE} (bnep0 disappears with it)"
}

usage() {
    cat <<EOF
usage: sudo $0 {server | client <server-bt-mac> | down}
       $0 status
EOF
}

require_root "$@"
case "${1:-}" in
    server)  cmd_server ;;
    client)  shift; cmd_client "$@" ;;
    status)  cmd_status ;;
    down)    cmd_down ;;
    *)       usage; exit 2 ;;
esac
